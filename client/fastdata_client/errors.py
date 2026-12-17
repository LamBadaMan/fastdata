"""Errors raised by the client.

The server reports errors as {"error": <name>, "detail": <message>}; the client raises the class
of the same name. All of them derive from FastDataError and from the matching built-in
exception, so `except ValueError` / `except ConnectionError` / `except TimeoutError` also work.
"""

from __future__ import annotations

from typing import Any


class FastDataError(Exception):
    """Base class of every error raised by fastdata_client."""


class BloombergError(FastDataError, ValueError):
    """Bloomberg rejected or failed the request (HTTP 400)."""


class InvalidInput(FastDataError, ValueError):
    """The request's content is wrong: dates, names, ranges, ... (HTTP 422)."""


class BloombergConnectionError(FastDataError, ConnectionError):
    """The server has no Bloomberg session: Terminal not running or logged in (HTTP 503)."""


class BloombergTimeoutError(FastDataError, TimeoutError):
    """Bloomberg went silent while answering (HTTP 504)."""


class GieError(FastDataError):
    """The GIE platform failed or refused the request (HTTP 502)."""


class GieUnavailable(FastDataError, ConnectionError):
    """GIE is not set up on the server: no GIE_KEY (HTTP 503)."""


class ServerUnreachable(FastDataError, ConnectionError):
    """The fastdata server could not be reached at all."""


class ServerTimeout(FastDataError, TimeoutError):
    """The server did not answer within the client's timeout."""


class ServerError(FastDataError):
    """Any other server failure (HTTP 500 or an unexpected answer)."""


_BY_NAME: dict[str, type[FastDataError]] = {
    cls.__name__: cls
    for cls in (
        BloombergError,
        InvalidInput,
        BloombergConnectionError,
        BloombergTimeoutError,
        GieError,
        GieUnavailable,
    )
}


def from_response(response: Any) -> FastDataError:
    """Turn an error response into the matching exception."""
    try:
        body = response.json()
    except ValueError:
        body = None

    if isinstance(body, dict):
        name, detail = body.get("error"), body.get("detail")
        if name in _BY_NAME:
            return _BY_NAME[name](detail)
        if response.status_code == 422 and isinstance(detail, list):
            # FastAPI's own validation errors: the JSON shape was wrong
            parts = []
            for item in detail:
                where = ".".join(str(p) for p in item.get("loc", []) if p != "body")
                parts.append(f"{where}: {item.get('msg')}" if where else str(item.get("msg")))
            return InvalidInput("; ".join(parts))
        if detail is not None:
            return ServerError(f"HTTP {response.status_code}: {detail}")
    return ServerError(f"HTTP {response.status_code}: {response.text[:500]}")
