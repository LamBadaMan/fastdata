"""BQL (//blp/bqlsvc sendQuery): response parsing and BqlResult.

Bloomberg answers a BQL query with one JSON document:
    {"results": {<item name>: {"idColumn": {...}, "valuesColumn": {...},
                               "secondaryColumns": [{...}, ...], "responseExceptions": [...]}},
     "responseExceptions": [...]}
Each column is {"name": ..., "type": "STRING" | "DOUBLE" | "INT" | "DATE" | ..., "values": [...]}.

Each item becomes one long DataFrame: ID, <item name>, then the secondary columns (DATE,
CURRENCY, ...). A failed query does not raise: its messages are in BqlResult.errors.
"""

import json
import logging
import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import polars as pl

from .parsers import dedupe

logger = logging.getLogger("fastdata.bloomberg")

_TYPES: dict[str, pl.DataType] = {
    "STRING": pl.String,
    "ENUM": pl.String,
    "DOUBLE": pl.Float64,
    "FLOAT": pl.Float64,
    "INT": pl.Int64,
    "LONG": pl.Int64,
    "BOOLEAN": pl.Boolean,
    "DATE": pl.Date,
    "DATETIME": pl.Datetime("us"),
}


@dataclass
class BqlResult:
    """One DataFrame per BQL item, with the item names and any error messages."""

    dataframes: list[pl.DataFrame] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def __getitem__(self, index: int) -> pl.DataFrame:
        return self.dataframes[index]

    def __len__(self) -> int:
        return len(self.dataframes)

    def __iter__(self) -> Iterator[pl.DataFrame]:
        return iter(self.dataframes)

    def combine(
        self,
        on: str | Sequence[str] | None = None,
        *,
        how: str = "full",
        allow_common_columns: bool = True,
    ) -> pl.DataFrame:
        """Join all items into one DataFrame.

        on=None joins each frame on all columns it shares with the result so far.
        With `on`, frames are joined on those columns with `how`; other columns that appear in
        more than one frame get the item name as suffix (DATE_#ret), unless
        allow_common_columns=False, which raises instead.
        """
        if not self.dataframes:
            if self.errors:
                raise ValueError("BQL query failed: " + "; ".join(self.errors))
            return pl.DataFrame()

        frames = list(self.dataframes)
        if on is None:
            result = frames[0]
            for name, frame in zip(self.names[1:], frames[1:], strict=True):
                common = [c for c in result.columns if c in frame.columns]
                if not common:
                    raise ValueError(f"Item {name!r} shares no column with the others; pass on=.")
                result = result.join(frame, on=common, how="full", coalesce=True)
            return result

        keys = [on] if isinstance(on, str) else list(on)
        for name, frame in zip(self.names, frames, strict=True):
            missing = [k for k in keys if k not in frame.columns]
            if missing:
                raise ValueError(f"Item {name!r} has no column(s) {missing}.")

        counts: dict[str, int] = {}
        for frame in frames:
            for column in frame.columns:
                if column not in keys:
                    counts[column] = counts.get(column, 0) + 1
        shared = {c for c, n in counts.items() if n > 1}
        if shared and not allow_common_columns:
            raise ValueError(f"Columns {sorted(shared)} appear in several items.")

        renamed = [
            frame.rename({c: f"{c}_{name}" for c in frame.columns if c in shared})
            for name, frame in zip(self.names, frames, strict=True)
        ]
        result = renamed[0]
        for frame in renamed[1:]:
            result = result.join(frame, on=keys, how=how, coalesce=True)
        return result


def _payload(data: Any) -> dict:
    """The BQL document may arrive as a dict, as JSON text, or as JSON text inside one element."""
    if isinstance(data, str):
        return json.loads(data)
    if isinstance(data, dict) and "results" not in data and len(data) == 1:
        (inner,) = data.values()
        if isinstance(inner, str | dict):
            return _payload(inner)
    return data if isinstance(data, dict) else {}


def _to_date(value: Any) -> Any:
    if isinstance(value, str):
        return datetime.fromisoformat(value).date()
    return value.date() if isinstance(value, datetime) else value


def _to_datetime(value: Any) -> Any:
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if isinstance(value, datetime) and value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value


def _clean(value: Any) -> Any:
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, str) and value in ("NaN", "nan"):
        return None
    return value


def _series(name: str, column: dict) -> pl.Series:
    kind = str(column.get("type") or "").upper()
    values = [_clean(v) for v in column.get("values") or []]
    if kind == "DATE":
        values = [None if v is None else _to_date(v) for v in values]
    elif kind == "DATETIME":
        values = [None if v is None else _to_datetime(v) for v in values]
    return pl.Series(name, values, dtype=_TYPES.get(kind), strict=False)


def _messages(exceptions: Any) -> list[str]:
    result = []
    for exc in exceptions or []:
        if isinstance(exc, dict):
            result.append(str(exc.get("message") or exc.get("internalMessage") or exc))
        else:
            result.append(str(exc))
    return result


def parse_bql(messages: list[dict[str, Any]]) -> BqlResult:
    result = BqlResult()
    for message in messages:
        document = _payload(message["data"])
        result.errors.extend(_messages(document.get("responseExceptions")))
        for name, item in (document.get("results") or {}).items():
            result.errors.extend(f"{name}: {m}" for m in _messages(item.get("responseExceptions")))
            id_column = item.get("idColumn") or {}
            sources = [
                (str(id_column.get("name") or "ID"), id_column),
                (name, item.get("valuesColumn") or {}),
                *((str(c.get("name")), c) for c in item.get("secondaryColumns") or []),
            ]
            names = dedupe([n for n, _ in sources], f"bql {name}")
            columns = [_series(n, c) for n, (_, c) in zip(names, sources, strict=True)]
            result.dataframes.append(pl.DataFrame(columns))
            result.names.append(name)
    if result.errors:
        logger.warning("bql: %s", "; ".join(result.errors))
    return result
