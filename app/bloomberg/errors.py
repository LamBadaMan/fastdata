"""Errors raised by the Bloomberg layer.

They subclass the matching built-in exceptions, so callers can catch either.
"""


class BloombergError(ValueError):
    """Bloomberg rejected or failed the request (bad arguments, unknown request, ...)."""


class BloombergConnectionError(ConnectionError):
    """No session: the Terminal is not running or logged in, or the connection was lost."""


class BloombergTimeoutError(TimeoutError):
    """Bloomberg sent nothing for longer than the configured timeout."""


def describe_error(info: dict | None) -> str:
    """Turn a Bloomberg errorInfo / reason element into one readable line."""
    if not info:
        return "unknown error"
    message = info.get("message") or info.get("description") or "unknown error"
    category = info.get("category")
    subcategory = info.get("subcategory")
    tags = ", ".join(str(t) for t in (category, subcategory) if t)
    return f"{message} ({tags})" if tags else str(message)
