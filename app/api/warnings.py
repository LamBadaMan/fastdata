"""Collect the Bloomberg layer's warnings (bad securities, bad fields, ...) for one request.

They are logged on the server as before, and also sent to the caller in a response header,
so the client can show them.
"""

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

HEADER = "X-Fastdata-Warnings"
_MAX_HEADER = 4000

_current: ContextVar[list[str] | None] = ContextVar("fastdata_warnings", default=None)


class _Collector(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        collected = _current.get()
        if collected is not None and record.levelno >= logging.WARNING:
            collected.append(record.getMessage())


def install(logger_name: str = "fastdata") -> None:
    logger = logging.getLogger(logger_name)
    if not any(isinstance(h, _Collector) for h in logger.handlers):
        logger.addHandler(_Collector())


@contextmanager
def collect() -> Iterator[list[str]]:
    """Warnings logged inside the block (in this thread) end up in the yielded list."""
    collected: list[str] = []
    token = _current.set(collected)
    try:
        yield collected
    finally:
        _current.reset(token)


def header_value(warnings: list[str]) -> str | None:
    """JSON list, ASCII only (header-safe), shortened to fit in a header."""
    if not warnings:
        return None
    kept: list[str] = []
    for message in warnings:
        if len(json.dumps([*kept, message])) > _MAX_HEADER:
            kept.append(f"... {len(warnings) - len(kept)} more, see the server log")
            break
        kept.append(message)
    return json.dumps(kept)
