"""BloombergSession: the transport that talks to the Terminal through blpapi.

The only module that imports blpapi. One long-lived session serves every request; each request
gets its own EventQueue and correlation id, so requests from several threads never see each
other's messages. When Bloomberg reports the session as down, the next request starts a new one.
"""

import logging
import threading
from dataclasses import asdict
from pathlib import Path
from typing import Any

import blpapi

from . import recording
from .errors import BloombergConnectionError, BloombergError, BloombergTimeoutError, describe_error
from .query import RequestSpec

logger = logging.getLogger("fastdata.bloomberg")

_DOWN = {"SessionTerminated", "SessionConnectionDown", "SessionStartupFailure"}
_UP = {"SessionStarted", "SessionConnectionUp"}


class BloombergSession:
    def __init__(
        self,
        host: str = "localhost",
        port: int = 8194,
        timeout_ms: int = 32_000,
        record_dir: Path | None = None,
    ):
        self.host = host
        self.port = port
        self.timeout_ms = timeout_ms  # longest wait for the *next* event, not for the whole request
        self.record_dir = Path(record_dir) if record_dir else None
        self._lock = threading.Lock()
        self._session: blpapi.Session | None = None
        self._services: dict[str, blpapi.Service] = {}
        self._alive = False
        self._generation = 0  # events from older, stopped sessions are ignored

    # -- lifecycle ------------------------------------------------------------------

    @property
    def connected(self) -> bool:
        return self._session is not None and self._alive

    def start(self) -> None:
        with self._lock:
            self._ensure_started()

    def stop(self) -> None:
        with self._lock:
            self._stop()

    def _ensure_started(self) -> None:
        if self.connected:
            return
        self._stop()
        options = blpapi.SessionOptions()
        options.setServerHost(self.host)
        options.setServerPort(self.port)
        options.setAutoRestartOnDisconnection(True)
        options.setNumStartAttempts(1)
        self._generation += 1
        generation = self._generation
        session = blpapi.Session(
            options, eventHandler=lambda ev, _s: self._on_event(ev, generation)
        )
        if not session.start():  # blocks until started or failed
            raise BloombergConnectionError(
                f"Could not start a Bloomberg session on {self.host}:{self.port}. "
                "Is the Terminal running and logged in?"
            )
        self._session = session
        self._alive = True
        logger.info("Bloomberg session started on %s:%s", self.host, self.port)

    def _stop(self) -> None:
        session, self._session = self._session, None
        self._services.clear()
        self._alive = False
        if session is not None:
            try:
                session.stop()
            except Exception:  # the session may already be gone
                logger.debug("error while stopping the Bloomberg session", exc_info=True)

    def _on_event(self, event: blpapi.Event, generation: int) -> None:
        """Runs on a blpapi thread. Must not take self._lock: start() waits for these events."""
        if generation != self._generation or event.eventType() != blpapi.Event.SESSION_STATUS:
            return
        for message in event:
            kind = str(message.messageType())
            if kind in _DOWN:
                self._alive = False
                logger.warning("Bloomberg session: %s", kind)
            elif kind in _UP:
                self._alive = True

    def _service(self, name: str) -> tuple[blpapi.Session, blpapi.Service]:
        with self._lock:
            self._ensure_started()
            service = self._services.get(name)
            if service is None:
                if not self._session.openService(name):
                    raise BloombergConnectionError(f"Could not open the Bloomberg service {name}.")
                service = self._services[name] = self._session.getService(name)
            return self._session, service

    # -- requests -------------------------------------------------------------------

    def send(self, spec: RequestSpec) -> list[dict[str, Any]]:
        session, service = self._service(spec.service)
        request = service.createRequest(spec.operation)
        _fill(request.asElement(), spec.payload)
        _fill_optional(request.asElement(), spec.optional)

        queue = blpapi.EventQueue()
        cid = session.sendRequest(request, eventQueue=queue)
        messages: list[dict[str, Any]] = []
        error: BaseException | None = None
        try:
            while True:
                event = queue.nextEvent(self.timeout_ms)
                kind = event.eventType()
                if kind == blpapi.Event.TIMEOUT:
                    raise BloombergTimeoutError(
                        f"No answer from Bloomberg for {self.timeout_ms / 1000:g}s "
                        f"({spec.operation})."
                    )
                for message in event:
                    if kind == blpapi.Event.REQUEST_STATUS:
                        self._raise_request_status(message)
                        continue
                    messages.append(
                        {"type": str(message.messageType()), "data": message_to_py(message)}
                    )
                if kind == blpapi.Event.RESPONSE:
                    return messages
        except BaseException as exc:
            error = exc
            try:
                session.cancel(cid)  # late answers go to this queue, which nobody reads any more
            except Exception:
                pass
            raise
        finally:
            self._record(spec, messages, error)

    def _raise_request_status(self, message: blpapi.Message) -> None:
        if str(message.messageType()) != "RequestFailure":
            return
        reason = (
            element_to_py(message.getElement("reason")) if message.hasElement("reason") else None
        )
        if not self._alive:
            raise BloombergConnectionError(f"Bloomberg session lost: {describe_error(reason)}")
        raise BloombergError(f"Request failed: {describe_error(reason)}")

    def _record(self, spec: RequestSpec, messages: list, error: BaseException | None) -> None:
        if self.record_dir is None:
            return
        try:
            record = {
                "request": asdict(spec),
                "messages": messages,
                "error": None if error is None else f"{type(error).__name__}: {error}",
            }
            path = recording.save(self.record_dir, spec.operation, record)
            logger.info("recorded %s", path)
        except Exception:
            logger.warning("could not record %s", spec.operation, exc_info=True)


# -- blpapi elements <-> plain Python ---------------------------------------------------


def _fill_optional(element: blpapi.Element, data: dict[str, Any]) -> None:
    """Like _fill, per top-level element, but skip elements this request does not have."""
    for key, value in data.items():
        try:
            _fill(element, {key: value})
        except blpapi.NotFoundException:
            logger.debug("request has no %r element; sent without it", key)


def _fill(element: blpapi.Element, data: dict[str, Any]) -> None:
    """Write a nested dict into a request element (lists append, dicts recurse)."""
    for key, value in data.items():
        if isinstance(value, list):
            array = element.getElement(key)
            for item in value:
                if isinstance(item, dict):
                    _fill(array.appendElement(), item)
                else:
                    array.appendValue(item)
        elif isinstance(value, dict):
            _fill(element.getElement(key), value)
        else:
            element.setElement(key, value)


def element_to_py(element: blpapi.Element) -> Any:
    """Element -> dicts, lists and Python scalars."""
    if hasattr(element, "toPy"):
        return element.toPy()
    if element.isArray():
        return [element_to_py(v) if isinstance(v, blpapi.Element) else v for v in element.values()]
    if element.datatype() == blpapi.DataType.CHOICE:
        choice = element.getChoice()
        return {str(choice.name()): element_to_py(choice)}
    if element.isComplexType():
        return {
            str(sub.name()): element_to_py(sub) for sub in element.elements() if not sub.isNull()
        }
    return None if element.isNull() else element.getValue()


def message_to_py(message: blpapi.Message) -> Any:
    data = element_to_py(message.asElement())
    # Some blpapi versions wrap the contents in the message type's name; unwrap it.
    name = str(message.messageType())
    if isinstance(data, dict) and len(data) == 1 and isinstance(data.get(name), dict):
        data = data[name]
    return data
