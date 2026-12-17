"""FastData: talks to the fastdata server and returns polars DataFrames.

    from fastdata_client import FastData

    with FastData() as fd:                      # server address from FASTDATA_URL (.env)
        df = fd.bdp(["AAPL US Equity", "MSFT US Equity"], ["PX_LAST", "NAME"])

Data travels as Arrow, so column types (dates, datetimes, integers, nulls) arrive unchanged.
Warnings from the server (bad securities or fields, no GIE data, ...) are shown as
FastDataWarning; errors are raised as the matching fastdata_client.errors class.
"""

from __future__ import annotations

import base64
import json
import os
import warnings
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any

import httpx
import polars as pl
from dotenv import find_dotenv, load_dotenv

from . import errors
from .bql import BqlResult

ARROW = "application/vnd.apache.arrow.stream"
WARNINGS_HEADER = "X-Fastdata-Warnings"
GIE_DATASETS = (
    "gas_storage",
    "gas_company",
    "gas_country",
    "lng_terminal",
    "lng_lso",
    "lng_country",
)

Overrides = Mapping[str, Any] | Sequence[Sequence[Any]] | None
DateLike = date | str
DateTimeLike = datetime | date | str


class FastDataWarning(UserWarning):
    """A warning reported by the server, e.g. an unknown security or field."""


def _url_from_env() -> str:
    load_dotenv(find_dotenv(usecwd=True))  # search from the working directory, not this file
    url = os.getenv("FASTDATA_URL") or os.getenv("API_BASE_URL")  # API_BASE_URL: old name
    if not url:
        raise ValueError(
            "No server address. Pass FastData(url=...) or set FASTDATA_URL, e.g. "
            "FASTDATA_URL=http://win-tgqdbtcv0op:8000 in .env."
        )
    return url


def _jsonable(value: Any) -> Any:
    """Dates and datetimes as ISO text, tuples as lists, recursively."""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def _override_value(value: Any) -> Any:
    """Bloomberg expects override dates as YYYYMMDD."""
    return value.strftime("%Y%m%d") if isinstance(value, date) else value


def _overrides(overrides: Overrides) -> Any:
    if isinstance(overrides, Mapping):
        return {k: _override_value(v) for k, v in overrides.items()}
    if isinstance(overrides, (list, tuple)):
        return [
            [p[0], _override_value(p[1])] if isinstance(p, (list, tuple)) and len(p) == 2 else p
            for p in overrides
        ]
    return overrides  # None, or something the server will reject with a clear message


class FastData:
    def __init__(
        self,
        url: str | None = None,
        *,
        timeout: float = 120.0,
        warn: bool = True,
        http: Any = None,
    ):
        """Connect to the fastdata server.

        url: server address; defaults to FASTDATA_URL from the environment or a .env file.
        timeout: seconds to wait for an answer (large histories can take a while);
            connecting gives up after at most 10 seconds.
        warn: show the server's warnings as FastDataWarning.
        http: an httpx-compatible client to use instead (e.g. a test client).
        """
        if http is None:
            url = url or _url_from_env()
            # Connecting gives up quickly (VM off, server stopped); answers may take long.
            http = httpx.Client(
                base_url=url, timeout=httpx.Timeout(timeout, connect=min(10.0, timeout))
            )
            self._owns_http = True
        else:
            self._owns_http = False
        self.url = url or str(getattr(http, "base_url", ""))
        self.warn = warn
        self._http = http

    def __repr__(self) -> str:
        return f"FastData({self.url!r})"

    def __enter__(self) -> FastData:
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    # -- transport --------------------------------------------------------------------

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        kwargs: dict[str, Any] = {"headers": {"Accept": ARROW}}
        if body is not None:
            kwargs["json"] = _jsonable({k: v for k, v in body.items() if v is not None})
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.ConnectTimeout as exc:
            raise self._unreachable(exc) from exc
        except httpx.TimeoutException as exc:
            raise errors.ServerTimeout(
                f"fastdata at {self.url} did not answer in time ({path}). "
                "Pass a larger FastData(timeout=...) for big requests."
            ) from exc
        except httpx.TransportError as exc:
            raise self._unreachable(exc) from exc

        self._show_warnings(response)
        if response.status_code >= 400:
            raise errors.from_response(response)
        return response

    def _unreachable(self, exc: Exception) -> errors.ServerUnreachable:
        return errors.ServerUnreachable(
            f"Can't reach fastdata at {self.url} ({exc}). "
            "Is the VM running, Tailscale connected and the server started?"
        )

    def _show_warnings(self, response: Any) -> None:
        raw = response.headers.get(WARNINGS_HEADER)
        if not (self.warn and raw):
            return
        try:
            messages = json.loads(raw)
        except ValueError:
            messages = [raw]
        for message in messages:
            warnings.warn(str(message), FastDataWarning, stacklevel=4)

    @staticmethod
    def _frame(response: Any) -> pl.DataFrame:
        if response.headers.get("content-type", "").startswith(ARROW):
            return pl.read_ipc_stream(response.content)
        return pl.DataFrame(response.json())

    def _post_frame(self, path: str, body: dict[str, Any]) -> pl.DataFrame:
        return self._frame(self._request("POST", path, body))

    # -- server -----------------------------------------------------------------------

    def health(self) -> dict[str, Any]:
        """State of the server: Bloomberg session and GIE."""
        return self._request("GET", "/health").json()

    # -- Bloomberg (same arguments as polars-bloomberg) -------------------------------------

    def bdp(
        self,
        securities: str | Sequence[str],
        fields: str | Sequence[str],
        overrides: Overrides = None,
        options: dict | None = None,
    ) -> pl.DataFrame:
        """Current values: one row per security, one column per field."""
        return self._post_frame(
            "/bloomberg/bdp",
            {
                "securities": securities,
                "fields": fields,
                "overrides": _overrides(overrides),
                "options": options,
            },
        )

    def bdh(
        self,
        securities: str | Sequence[str],
        fields: str | Sequence[str],
        start_date: DateLike,
        end_date: DateLike,
        overrides: Overrides = None,
        options: dict | None = None,
    ) -> pl.DataFrame:
        """Time series: one row per security and date, one column per field."""
        return self._post_frame(
            "/bloomberg/bdh",
            {
                "securities": securities,
                "fields": fields,
                "start_date": start_date,
                "end_date": end_date,
                "overrides": _overrides(overrides),
                "options": options,
            },
        )

    def bds(
        self,
        securities: str | Sequence[str],
        fields: str | Sequence[str],
        overrides: Overrides = None,
        options: dict | None = None,
    ) -> pl.DataFrame:
        """Bulk data: one row per bulk row, as security, field, <bulk columns...>."""
        return self._post_frame(
            "/bloomberg/bds",
            {
                "securities": securities,
                "fields": fields,
                "overrides": _overrides(overrides),
                "options": options,
            },
        )

    def bdib(
        self,
        security: str,
        event_type: str,
        interval: int,
        start_datetime: DateTimeLike,
        end_datetime: DateTimeLike,
        options: dict | None = None,
    ) -> pl.DataFrame:
        """Intraday bars of `interval` minutes (1-1440). Naive datetimes are taken as UTC;
        the `time` column is UTC."""
        return self._post_frame(
            "/bloomberg/bdib",
            {
                "security": security,
                "event_type": event_type,
                "interval": interval,
                "start_datetime": start_datetime,
                "end_datetime": end_datetime,
                "options": options,
            },
        )

    def bsrch(
        self, domain: str, overrides: Overrides = None, options: dict | None = None
    ) -> pl.DataFrame:
        """Run a saved or Bloomberg search (SRCH), e.g. "FI:SRCHEX.@COCO"."""
        return self._post_frame(
            "/bloomberg/bsrch",
            {"domain": domain, "overrides": _overrides(overrides), "options": options},
        )

    def bfld(
        self,
        search: str | None = None,
        *,
        fields: str | Sequence[str] | None = None,
        documentation: bool = False,
        options: dict | None = None,
    ) -> pl.DataFrame:
        """Find fields: by free text (search="last price") or by mnemonic (fields=["PX_LAST"])."""
        return self._post_frame(
            "/bloomberg/bfld",
            {
                "search": search,
                "fields": fields,
                "documentation": documentation,
                "options": options,
            },
        )

    def bql(self, expression: str) -> BqlResult:
        """Run a BQL query. A failed query returns an empty result with messages in .errors."""
        body = self._request("POST", "/bloomberg/bql", {"expression": expression}).json()
        if body.get("format") == "arrow":
            frames = [pl.read_ipc_stream(base64.b64decode(f)) for f in body["frames"]]
        else:
            frames = [pl.DataFrame(f) for f in body["frames"]]
        # Errors are in result.errors; the server's warnings header already reported them.
        return BqlResult(frames, list(body.get("names", [])), list(body.get("errors", [])))

    # -- GIE ------------------------------------------------------------------------

    def gie(
        self, dataset: str, target: str, start_date: DateLike, end_date: DateLike
    ) -> pl.DataFrame:
        """GIE data: dataset is one of GIE_DATASETS, e.g. gie("gas_country", "DE", ...)."""
        if dataset not in GIE_DATASETS:
            raise errors.InvalidInput(f"dataset must be one of {list(GIE_DATASETS)}.")
        return self._post_frame(
            f"/gie/{dataset}",
            {"target": target, "start_date": start_date, "end_date": end_date},
        )

    def gie_targets(self, dataset: str) -> pl.DataFrame:
        """Valid targets for a GIE dataset."""
        if dataset not in GIE_DATASETS:
            raise errors.InvalidInput(f"dataset must be one of {list(GIE_DATASETS)}.")
        return self._frame(self._request("GET", f"/gie/{dataset}/targets"))

    def gas_storage(self, target: str, start_date: DateLike, end_date: DateLike) -> pl.DataFrame:
        """Gas storage facility (AGSI)."""
        return self.gie("gas_storage", target, start_date, end_date)

    def gas_company(self, target: str, start_date: DateLike, end_date: DateLike) -> pl.DataFrame:
        """Gas storage company (AGSI)."""
        return self.gie("gas_company", target, start_date, end_date)

    def gas_country(self, target: str, start_date: DateLike, end_date: DateLike) -> pl.DataFrame:
        """Gas storage by country (AGSI)."""
        return self.gie("gas_country", target, start_date, end_date)

    def lng_terminal(self, target: str, start_date: DateLike, end_date: DateLike) -> pl.DataFrame:
        """LNG terminal (ALSI)."""
        return self.gie("lng_terminal", target, start_date, end_date)

    def lng_lso(self, target: str, start_date: DateLike, end_date: DateLike) -> pl.DataFrame:
        """LNG system operator (ALSI)."""
        return self.gie("lng_lso", target, start_date, end_date)

    def lng_country(self, target: str, start_date: DateLike, end_date: DateLike) -> pl.DataFrame:
        """LNG by country (ALSI)."""
        return self.gie("lng_country", target, start_date, end_date)
