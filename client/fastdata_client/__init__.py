"""fastdata client: Bloomberg and GIE data from a fastdata server, as polars DataFrames."""

from .bql import BqlResult
from .client import GIE_DATASETS, FastData, FastDataWarning
from .errors import (
    BloombergConnectionError,
    BloombergError,
    BloombergTimeoutError,
    FastDataError,
    GieError,
    GieUnavailable,
    InvalidInput,
    ServerError,
    ServerTimeout,
    ServerUnreachable,
)

__version__ = "0.2.0"

__all__ = [
    "GIE_DATASETS",
    "BloombergConnectionError",
    "BloombergError",
    "BloombergTimeoutError",
    "BqlResult",
    "FastData",
    "FastDataError",
    "FastDataWarning",
    "GieError",
    "GieUnavailable",
    "InvalidInput",
    "ServerError",
    "ServerTimeout",
    "ServerUnreachable",
]
