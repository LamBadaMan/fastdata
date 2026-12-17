"""A tiny stand-in for the parts of blpapi that session.py uses.

Scripted per test: set Session.script to a list of events (each a (event type, [messages]) pair)
that the next sendRequest puts on the request's queue.
"""

import types

TIMEOUT, SESSION_STATUS, REQUEST_STATUS, PARTIAL_RESPONSE, RESPONSE = range(5)


class Name(str):
    pass


class NotFoundException(Exception):
    pass


class Element:
    """Request side: records what session._fill writes."""

    missing: set[str] = set()  # element names this fake request schema does not have

    def __init__(self):
        self.children: dict[str, Element] = {}
        self.values: list = []
        self.items: list[Element] = []
        self.value = None

    def getElement(self, name):
        if name in Element.missing:
            raise NotFoundException(name)
        return self.children.setdefault(name, Element())

    def appendValue(self, value):
        self.values.append(value)

    def appendElement(self):
        self.items.append(Element())
        return self.items[-1]

    def setElement(self, name, value):
        self.getElement(name).value = value

    def to_plain(self):
        if self.value is not None:
            return self.value
        if self.items:
            return [i.to_plain() for i in self.items]
        if self.values:
            return list(self.values)
        return {k: v.to_plain() for k, v in self.children.items()}


class DataElement:
    """Response side: wraps plain data, like a blpapi Element with toPy()."""

    def __init__(self, data):
        self.data = data

    def toPy(self):
        return self.data


class Message:
    def __init__(self, kind, data=None):
        self.kind, self.data = kind, data or {}

    def messageType(self):
        return Name(self.kind)

    def asElement(self):
        return DataElement(self.data)

    def hasElement(self, name):
        return name in self.data

    def getElement(self, name):
        return DataElement(self.data[name])


class Event:
    def __init__(self, kind, messages=()):
        self.kind, self.messages = kind, list(messages)

    def eventType(self):
        return self.kind

    def __iter__(self):
        return iter(self.messages)


class EventQueue:
    def __init__(self):
        self.events: list[Event] = []
        self.timeouts: list[int] = []

    def nextEvent(self, timeout=0):
        self.timeouts.append(timeout)
        return self.events.pop(0) if self.events else Event(TIMEOUT)


class Request:
    def __init__(self, operation):
        self.operation, self.element = operation, Element()

    def asElement(self):
        return self.element


class Service:
    def createRequest(self, operation):
        return Request(operation)


class SessionOptions:
    def setServerHost(self, host):
        self.host = host

    def setServerPort(self, port):
        self.port = port

    def setAutoRestartOnDisconnection(self, flag):
        pass

    def setNumStartAttempts(self, n):
        pass


class Session:
    created: list["Session"] = []
    start_ok = True
    script: list[tuple[int, list[Message]]] = []
    drop_on_send = False  # connection goes down while the request is in flight

    def __init__(self, options, eventHandler=None):
        self.options, self.handler = options, eventHandler
        self.sent: list[Request] = []
        self.cancelled: list = []
        self.stopped = False
        Session.created.append(self)

    def status(self, kind):
        """Deliver a SESSION_STATUS event to the handler, as blpapi's thread would."""
        self.handler(Event(SESSION_STATUS, [Message(kind)]), self)

    def start(self):
        self.status("SessionStarted" if Session.start_ok else "SessionStartupFailure")
        return Session.start_ok

    def stop(self):
        self.stopped = True
        self.status("SessionTerminated")

    def openService(self, name):
        return True

    def getService(self, name):
        return Service()

    def sendRequest(self, request, eventQueue=None):
        self.sent.append(request)
        if Session.drop_on_send:
            self.status("SessionConnectionDown")
        eventQueue.events.extend(Event(kind, msgs) for kind, msgs in Session.script)
        return f"cid-{len(self.sent)}"

    def cancel(self, cid):
        self.cancelled.append(cid)


def module():
    m = types.ModuleType("blpapi")
    for name in (
        "Session",
        "SessionOptions",
        "EventQueue",
        "Service",
        "Message",
        "Element",
        "NotFoundException",
    ):
        setattr(m, name, globals()[name])
    m.Event = types.SimpleNamespace(
        TIMEOUT=TIMEOUT,
        SESSION_STATUS=SESSION_STATUS,
        REQUEST_STATUS=REQUEST_STATUS,
        PARTIAL_RESPONSE=PARTIAL_RESPONSE,
        RESPONSE=RESPONSE,
    )
    m.DataType = types.SimpleNamespace(CHOICE=16)
    Session.created, Session.start_ok, Session.script = [], True, []
    Session.drop_on_send = False
    Element.missing = set()
    return m
