"""BQuery: the polars-bloomberg style interface (bdp, bdh, bdib, bsrch, bql, plus bds, bfld).

BQuery validates input, describes each request as plain data (RequestSpec), hands it to a
transport and parses the answer. The real transport is BloombergSession (session.py);
tests use a fake one, so this module never touches blpapi.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol

import polars as pl

from . import parsers
from .bql import BqlResult, parse_bql
from .params import (
    Overrides,
    as_list,
    check_field_names,
    normalize_overrides,
    one_string,
    overrides_payload,
    to_bbg_date,
    to_utc_datetime,
)

REFDATA = "//blp/refdata"
EXRSVC = "//blp/exrsvc"
BQLSVC = "//blp/bqlsvc"
APIFLDS = "//blp/apiflds"

BAR_EVENT_TYPES = ("TRADE", "BID", "ASK", "BID_BEST", "ASK_BEST", "BEST_BID", "BEST_ASK")


@dataclass(frozen=True)
class RequestSpec:
    """One Bloomberg request: service, request type and its contents as plain data."""

    service: str
    operation: str
    payload: dict[str, Any] = field(default_factory=dict)
    # Set only if this Bloomberg version's request has these elements; skipped otherwise.
    optional: dict[str, Any] = field(default_factory=dict)


class Transport(Protocol):
    def send(self, spec: RequestSpec) -> list[dict[str, Any]]:
        """Send the request and return every response message as {"type": ..., "data": ...}."""
        ...


def _with_options(payload: dict[str, Any], options: dict | None) -> dict[str, Any]:
    """Add extra request options; they may not replace the elements we set ourselves."""
    options = dict(options or {})
    clashes = sorted(set(options) & set(payload))
    if clashes:
        raise ValueError(f"options may not set {clashes}; use the dedicated arguments instead.")
    return payload | options


class BQuery:
    def __init__(self, transport: Transport, *, bql_app_name: str | None = None):
        """bql_app_name: application name sent with BQL requests (clientContext.appName).

        polars-bloomberg sends "EXCEL": Bloomberg then accepts BQL through the API for accounts
        that have BQL in Excel. None or "" sends no name.
        """
        self._transport = transport
        self._bql_app_name = bql_app_name or None

    def bdp(
        self,
        securities: str | Sequence[str],
        fields: str | Sequence[str],
        overrides: Overrides = None,
        options: dict | None = None,
    ) -> pl.DataFrame:
        """Current values: one row per security, one column per field."""
        secs = as_list(securities, "securities")
        flds = as_list(fields, "fields")
        check_field_names(flds, ("security",))
        payload = {"securities": secs, "fields": flds}
        if ov := overrides_payload(overrides):
            payload["overrides"] = ov
        spec = RequestSpec(REFDATA, "ReferenceDataRequest", _with_options(payload, options))
        return parsers.parse_bdp(self._transport.send(spec), secs, flds)

    def bdh(
        self,
        securities: str | Sequence[str],
        fields: str | Sequence[str],
        start_date: date | str,
        end_date: date | str,
        overrides: Overrides = None,
        options: dict | None = None,
    ) -> pl.DataFrame:
        """Time series: one row per security and date, one column per field."""
        secs = as_list(securities, "securities")
        flds = as_list(fields, "fields")
        check_field_names(flds, ("security", "date"))
        start, end = to_bbg_date(start_date, "start_date"), to_bbg_date(end_date, "end_date")
        if start > end:
            raise ValueError(f"start_date {start} is after end_date {end}.")
        payload = {"securities": secs, "fields": flds, "startDate": start, "endDate": end}
        if ov := overrides_payload(overrides):
            payload["overrides"] = ov
        spec = RequestSpec(REFDATA, "HistoricalDataRequest", _with_options(payload, options))
        return parsers.parse_bdh(self._transport.send(spec), secs, flds)

    def bds(
        self,
        securities: str | Sequence[str],
        fields: str | Sequence[str],
        overrides: Overrides = None,
        options: dict | None = None,
    ) -> pl.DataFrame:
        """Bulk data: one row per bulk row, as security, field, <bulk columns...>."""
        secs = as_list(securities, "securities")
        flds = as_list(fields, "fields")
        check_field_names(flds, ("security", "field"))
        payload = {"securities": secs, "fields": flds}
        if ov := overrides_payload(overrides):
            payload["overrides"] = ov
        spec = RequestSpec(REFDATA, "ReferenceDataRequest", _with_options(payload, options))
        return parsers.parse_bds(self._transport.send(spec), secs, flds)

    def bdib(
        self,
        security: str,
        event_type: str,
        interval: int,
        start_datetime: datetime | date | str,
        end_datetime: datetime | date | str,
        options: dict | None = None,
    ) -> pl.DataFrame:
        """Intraday bars of `interval` minutes (1-1440). Naive datetimes are taken as UTC."""
        sec = one_string(security, "security")
        kind = str(event_type).strip().upper()
        if kind not in BAR_EVENT_TYPES:
            raise ValueError(
                f"event_type must be one of {list(BAR_EVENT_TYPES)}, got {event_type!r}."
            )
        if isinstance(interval, bool) or not isinstance(interval, int) or not 1 <= interval <= 1440:
            raise ValueError(
                f"interval must be a whole number of minutes from 1 to 1440, got {interval!r}."
            )
        start = to_utc_datetime(start_datetime, "start_datetime")
        end = to_utc_datetime(end_datetime, "end_datetime")
        if start >= end:
            raise ValueError(f"start_datetime {start} must be before end_datetime {end}.")
        payload = {
            "security": sec,
            "eventType": kind,
            "interval": interval,
            "startDateTime": start,
            "endDateTime": end,
        }
        spec = RequestSpec(REFDATA, "IntradayBarRequest", _with_options(payload, options))
        return parsers.parse_bdib(self._transport.send(spec), sec)

    def bsrch(
        self,
        domain: str,
        overrides: Overrides = None,
        options: dict | None = None,
    ) -> pl.DataFrame:
        """Run a saved or Bloomberg search (SRCH), e.g. "FI:SRCHEX.@COCO"."""
        dom = one_string(domain, "domain")
        pairs = normalize_overrides(overrides)
        payload: dict[str, Any] = {"Domain": dom}
        if pairs:
            payload["Overrides"] = [{"name": n, "value": v} for n, v in pairs]
        limit_set = any(n.upper() == "LIMIT" for n, _ in pairs)
        spec = RequestSpec(EXRSVC, "ExcelGetGridRequest", _with_options(payload, options))
        return parsers.parse_bsrch(self._transport.send(spec), warn_reach_max=not limit_set)

    def bfld(
        self,
        search: str | None = None,
        *,
        fields: str | Sequence[str] | None = None,
        documentation: bool = False,
        options: dict | None = None,
    ) -> pl.DataFrame:
        """Find fields: by free text (search="last price") or by mnemonic (fields=["PX_LAST"])."""
        if (search is None) == (fields is None):
            raise ValueError("Give either search or fields, not both.")
        if search is not None:
            payload: dict[str, Any] = {"searchSpec": one_string(search, "search")}
            operation = "FieldSearchRequest"
        else:
            payload = {"id": as_list(fields, "fields")}
            operation = "FieldInfoRequest"
        payload["returnFieldDocumentation"] = bool(documentation)
        spec = RequestSpec(APIFLDS, operation, _with_options(payload, options))
        return parsers.parse_bfld(self._transport.send(spec), documentation=documentation)

    def bql(self, expression: str) -> BqlResult:
        """Run a BQL query. Failed queries return an empty result with the messages in .errors."""
        if not isinstance(expression, str) or not expression.strip():
            raise ValueError("expression must be a non-empty BQL string.")
        optional = {"clientContext": {"appName": self._bql_app_name}} if self._bql_app_name else {}
        spec = RequestSpec(BQLSVC, "sendQuery", {"expression": expression.strip()}, optional)
        return parse_bql(self._transport.send(spec))
