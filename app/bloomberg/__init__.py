"""Bloomberg layer: polars-bloomberg style queries on top of blpapi.

BloombergSession (the blpapi transport) is imported from .session explicitly, so the rest of
the package works on machines without blpapi.
"""

from .bql import BqlResult
from .errors import BloombergConnectionError, BloombergError, BloombergTimeoutError
from .query import BQuery, RequestSpec, Transport

__all__ = [
    "BQuery",
    "BqlResult",
    "BloombergConnectionError",
    "BloombergError",
    "BloombergTimeoutError",
    "RequestSpec",
    "Transport",
]
