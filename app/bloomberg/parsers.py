"""Bloomberg responses (as plain dicts) -> polars DataFrames.

Each message is {"type": <message type>, "data": <message contents as dicts, lists and scalars>},
the shape produced by session.py and stored by record mode. Nothing here imports blpapi.
BQL lives in bql.py.
"""

import logging
import math
from collections.abc import Iterable
from datetime import UTC, date, datetime
from typing import Any

import polars as pl

from .errors import BloombergError, describe_error

logger = logging.getLogger("fastdata.bloomberg")

Message = dict[str, Any]


# -- helpers --------------------------------------------------------------------------


def _as_list(value: Any) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _raise_response_error(data: dict) -> None:
    if "responseError" in data:
        raise BloombergError(f"Response error: {describe_error(data['responseError'])}")


def _field_lookup(fields: Iterable[str]) -> dict[str, str]:
    """Bloomberg may return field ids in a different case than requested."""
    return {f.upper(): f for f in fields}


def _ordered(found: Iterable[str], requested: list[str]) -> list[str]:
    """Requested securities first, in request order, then anything else Bloomberg returned."""
    found = list(dict.fromkeys(found))
    known = [s for s in requested if s in found]
    return known + [s for s in found if s not in known]


def _sort_like(frame: pl.DataFrame, orders: dict[str, list[str]], *then: str) -> pl.DataFrame:
    """Sort rows by the request order of the given columns, then by `then`; stable otherwise."""
    ranks = [
        pl.col(col).replace_strict({v: i for i, v in enumerate(order)}, default=len(order))
        for col, order in orders.items()
    ]
    names = [f"_rank{i}" for i in range(len(ranks))]
    return (
        frame.with_columns(r.alias(n) for r, n in zip(ranks, names, strict=True))
        .sort(*names, *then, maintain_order=True)
        .drop(names)
    )


def _warn(what: str, problems: list[str]) -> None:
    if problems:
        logger.warning("%s: %d problem(s): %s", what, len(problems), "; ".join(problems))


def _security_problems(sec: dict, name: str, problems: list[str]) -> bool:
    """Collect securityError and fieldExceptions. Returns False if the security has no data."""
    if "securityError" in sec:
        problems.append(f"{name}: {describe_error(sec['securityError'])}")
        return False
    for exc in _as_list(sec.get("fieldExceptions")):
        problems.append(f"{name} {exc.get('fieldId')}: {describe_error(exc.get('errorInfo'))}")
    return True


def _to_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    return value


def _utc_naive(value: Any) -> Any:
    """Aware datetimes -> naive UTC; anything else unchanged."""
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _frame(columns: dict[str, list], dtypes: dict[str, pl.DataType] | None = None) -> pl.DataFrame:
    """Build a frame column by column, inferring each column's type from all of its values."""
    dtypes = dtypes or {}
    return pl.DataFrame(
        [
            pl.Series(name, values, dtype=dtypes.get(name), strict=False)
            for name, values in columns.items()
        ]
    )


def dedupe(names: list[str], what: str) -> list[str]:
    """Repeated column names get a suffix: Name, Name_1, Name_2."""
    seen: dict[str, int] = {}
    result = []
    for name in names:
        if name in seen:
            seen[name] += 1
            new = f"{name}_{seen[name]}"
            while new in seen:
                seen[name] += 1
                new = f"{name}_{seen[name]}"
            logger.warning("%s: repeated column %r renamed to %r", what, name, new)
            seen[new] = 0
            result.append(new)
        else:
            seen[name] = 0
            result.append(name)
    return result


# -- bdp, bdh, bds (//blp/refdata) ----------------------------------------------------------


def parse_bdp(messages: list[Message], securities: list[str], fields: list[str]) -> pl.DataFrame:
    """ReferenceDataResponse -> one row per security: security, <fields...>."""
    lookup = _field_lookup(fields)
    rows: dict[str, dict[str, Any]] = {}
    explained: dict[str, set[str]] = {}  # fields Bloomberg gave a reason for, per security
    problems: list[str] = []

    for message in messages:
        data = message["data"]
        _raise_response_error(data)
        for sec in _as_list(data.get("securityData")):
            name = sec.get("security")
            values = rows.setdefault(name, {})
            reasons = explained.setdefault(name, set())
            if not _security_problems(sec, name, problems):
                reasons.update(f.upper() for f in fields)
                continue
            reasons.update(
                str(e.get("fieldId", "")).upper() for e in _as_list(sec.get("fieldExceptions"))
            )
            for key, value in (sec.get("fieldData") or {}).items():
                field = lookup.get(key.upper())
                if field is not None:
                    values[field] = value

    # Bloomberg answers an unknown ticker with empty fieldData and no securityError. Fields
    # without a value are normal (they may not apply), but no value at all usually is a typo.
    for name, values in rows.items():
        unexplained = [f for f in fields if f.upper() not in explained[name]]
        if unexplained and all(values.get(f) is None for f in unexplained):
            problems.append(f"{name}: no data for {', '.join(unexplained)} (unknown security?)")

    _warn("bdp", problems)
    order = _ordered(rows, securities)
    columns = {"security": order} | {f: [rows[s].get(f) for s in order] for f in fields}
    return _frame(columns, {"security": pl.String})


def parse_bdh(messages: list[Message], securities: list[str], fields: list[str]) -> pl.DataFrame:
    """HistoricalDataResponse -> one row per security and date: security, date, <fields...>."""
    lookup = _field_lookup(fields)
    columns: dict[str, list] = {"security": [], "date": []} | {f: [] for f in fields}
    problems: list[str] = []

    for message in messages:
        data = message["data"]
        _raise_response_error(data)
        for sec in _as_list(data.get("securityData")):
            name = sec.get("security")
            if not _security_problems(sec, name, problems):
                continue
            for point in _as_list(sec.get("fieldData")):
                by_field = {lookup[k.upper()]: v for k, v in point.items() if k.upper() in lookup}
                columns["security"].append(name)
                columns["date"].append(_to_date(point.get("date")))
                for f in fields:
                    columns[f].append(by_field.get(f))

    _warn("bdh", problems)
    frame = _frame(columns, {"security": pl.String, "date": pl.Date})
    return _sort_like(frame, {"security": securities}, "date")


_BDS_KEYS = ("security", "field")


def parse_bds(messages: list[Message], securities: list[str], fields: list[str]) -> pl.DataFrame:
    """Bulk fields -> one row per bulk row: security, field, <bulk columns...>.

    Columns are the union over all requested fields; a field that is not bulk gives one row
    with its value in a 'value' column.
    """
    lookup = _field_lookup(fields)
    rows: list[dict[str, Any]] = []
    problems: list[str] = []

    for message in messages:
        data = message["data"]
        _raise_response_error(data)
        for sec in _as_list(data.get("securityData")):
            name = sec.get("security")
            if not _security_problems(sec, name, problems):
                continue
            for key, value in (sec.get("fieldData") or {}).items():
                field = lookup.get(key.upper())
                if field is None:
                    continue
                for item in value if isinstance(value, list) else [{"value": value}]:
                    item = item if isinstance(item, dict) else {"value": item}
                    row = {"security": name, "field": field}
                    for column, cell in item.items():
                        row[f"{column}_" if column in _BDS_KEYS else column] = cell
                    rows.append(row)

    _warn("bds", problems)
    names = list(dict.fromkeys(["security", "field", *(k for row in rows for k in row)]))
    columns = {n: [row.get(n) for row in rows] for n in names}
    frame = _frame(columns, {"security": pl.String, "field": pl.String})
    return _sort_like(frame, {"security": securities, "field": fields})


# -- bdib (//blp/refdata IntradayBarRequest) --------------------------------------------------

BAR_SCHEMA: dict[str, pl.DataType] = {
    "security": pl.String,
    "time": pl.Datetime("us"),
    "open": pl.Float64,
    "high": pl.Float64,
    "low": pl.Float64,
    "close": pl.Float64,
    "volume": pl.Int64,
    "numEvents": pl.Int64,
    "value": pl.Float64,
}


def parse_bdib(messages: list[Message], security: str) -> pl.DataFrame:
    """IntradayBarResponse -> one row per bar, fixed columns, time as naive UTC."""
    columns: dict[str, list] = {name: [] for name in BAR_SCHEMA}
    for message in messages:
        data = message["data"]
        _raise_response_error(data)
        bars = data.get("barData") or {}
        for tick in _as_list(bars.get("barTickData")):
            columns["security"].append(security)
            columns["time"].append(_utc_naive(tick.get("time")))
            for name in list(BAR_SCHEMA)[2:]:
                columns[name].append(tick.get(name))
    return _frame(columns, BAR_SCHEMA).sort("time", maintain_order=True)


# -- bsrch (//blp/exrsvc ExcelGetGridRequest) -------------------------------------------------


def _grid_value(cell: Any) -> Any:
    """A DataFields entry is a choice like {"StringValue": "x"} or {"DoubleValue": 1.5}."""
    if isinstance(cell, dict):
        if not cell:
            return None
        cell = next(iter(cell.values()))
    if isinstance(cell, float) and math.isnan(cell):
        return None
    return cell


def parse_bsrch(messages: list[Message], warn_reach_max: bool = True) -> pl.DataFrame:
    """GridResponse -> one column per grid column (titles from Bloomberg).

    A search without column titles (e.g. FI:SRCHEX) returns ids: the first column is 'id'.
    """
    titles: list[str] = []
    records: list[list[Any]] = []
    reach_max = False

    for message in messages:
        data = message["data"]
        _raise_response_error(data)
        if data.get("Error"):
            raise BloombergError(f"bsrch failed: {data['Error']}")
        titles = [str(t) for t in _as_list(data.get("ColumnTitles"))] or titles
        reach_max = reach_max or bool(data.get("ReachMax"))
        for record in _as_list(data.get("DataRecords")):
            records.append([_grid_value(c) for c in _as_list(record.get("DataFields"))])

    if reach_max and warn_reach_max:
        logger.warning("bsrch: Bloomberg's result limit was reached; set the LIMIT override")

    width = max([len(titles), *(len(r) for r in records)], default=0)
    names = titles + [("id" if i == 0 else f"column_{i}") for i in range(len(titles), width)]
    names = dedupe(names, "bsrch")
    columns = {
        name: [r[i] if i < len(r) else None for r in records] for i, name in enumerate(names)
    }
    return _frame(columns)


# -- bfld (//blp/apiflds) -------------------------------------------------------------------

BFLD_COLUMNS = ("id", "mnemonic", "description", "datatype", "ftype", "category")


def parse_bfld(messages: list[Message], documentation: bool = False) -> pl.DataFrame:
    """FieldSearchRequest / FieldInfoRequest -> one row per field."""
    names = [*BFLD_COLUMNS, "documentation"] if documentation else list(BFLD_COLUMNS)
    columns: dict[str, list] = {n: [] for n in names}
    problems: list[str] = []

    for message in messages:
        data = message["data"]
        _raise_response_error(data)
        if "fieldSearchError" in data:
            raise BloombergError(f"Field search failed: {describe_error(data['fieldSearchError'])}")
        for item in _as_list(data.get("fieldData")):
            if "fieldError" in item:
                problems.append(f"{item.get('id')}: {describe_error(item['fieldError'])}")
                continue
            info = item.get("fieldInfo") or {}
            category = "; ".join(str(c) for c in _as_list(info.get("categoryName"))) or None
            row = {
                "id": item.get("id"),
                "mnemonic": info.get("mnemonic"),
                "description": info.get("description"),
                "datatype": info.get("datatype"),
                "ftype": info.get("ftype"),
                "category": category,
                "documentation": info.get("documentation"),
            }
            for n in names:
                value = row[n]
                columns[n].append(None if value is None else str(value))

    _warn("bfld", problems)
    return _frame(columns, dict.fromkeys(names, pl.String))
