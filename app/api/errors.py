"""Exceptions -> HTTP status codes, always as {"error": <exception name>, "detail": <message>}.

BloombergError            400  Bloomberg rejected the request
invalid input             422  (ValueError / TypeError from the input checks)
BloombergConnectionError  503  no session: Terminal not running or logged in, or blpapi missing
BloombergTimeoutError     504  Bloomberg went silent
GieError                  502  the GIE platform failed or refused the request
GieUnavailable            503  GIE not set up on this server (no GIE_KEY)
anything else             500
"""

import logging
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.bloomberg import BloombergConnectionError, BloombergError, BloombergTimeoutError
from app.gie.service import GieError, GieUnavailable

logger = logging.getLogger("fastdata.api")


class InvalidInput(Exception):
    """The request's content is wrong (bad dates, empty lists, unknown event type, ...)."""


def call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run a BQuery method; input errors become InvalidInput, Bloomberg errors pass through."""
    try:
        return fn(*args, **kwargs)
    except (BloombergError, BloombergConnectionError, BloombergTimeoutError):
        raise
    except (ValueError, TypeError) as exc:
        raise InvalidInput(str(exc)) from exc


_STATUS: dict[type[Exception], int] = {
    BloombergError: 400,
    InvalidInput: 422,
    BloombergConnectionError: 503,
    BloombergTimeoutError: 504,
    GieError: 502,
    GieUnavailable: 503,
}


def _body(exc: Exception) -> dict[str, str]:
    return {"error": type(exc).__name__, "detail": str(exc)}


def install(app: FastAPI) -> None:
    for exc_type, status in _STATUS.items():

        async def handler(_request: Request, exc: Exception, status: int = status) -> JSONResponse:
            return JSONResponse(_body(exc), status_code=status)

        app.add_exception_handler(exc_type, handler)

    async def unexpected(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unexpected error", exc_info=exc)
        return JSONResponse(_body(exc), status_code=500)

    app.add_exception_handler(Exception, unexpected)
