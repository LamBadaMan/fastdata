"""GIE (AGSI gas storage and ALSI LNG transparency platforms) -> polars DataFrames.

Uses gie-py's raw client (plain JSON records) and does the cleaning here, instead of in pandas:
- one row per gas day, sorted by gasDayStart; gasDayStart and gasDayEnd are Dates,
  updatedAt is a Datetime
- rows with status "N" (no data) are dropped
- text, url, code and info columns are dropped; ALSI's inventory and dtmi keep their LNG value
- numbers arrive as text; columns that are numeric become Float64, with "-" and "" as null
"""

import logging
from collections.abc import Callable
from datetime import date, datetime
from enum import Enum, StrEnum
from typing import Any, Protocol

import polars as pl
import requests
from gie import GieRawClient
from gie.agsi_mappings import AGSICompany, AGSICountry, AGSIStorage
from gie.alsi_mappings import ALSILSO, ALSICountry, ALSITerminal
from gie.exceptions import NoMatchingDataError

logger = logging.getLogger("fastdata.gie")


class GieError(Exception):
    """The GIE platform failed or refused the request (bad key, outage, ...)."""


class GieUnavailable(ConnectionError):
    """GIE is not set up on this server (no GIE_KEY)."""


class RawClient(Protocol):
    def query_gas_storage(self, storage: Any, start: str, end: str) -> list[dict]: ...


# dataset -> (gie-py method, enum of valid targets, description)
DATASETS: dict[str, tuple[str, type[Enum], str]] = {
    "gas_storage": ("query_gas_storage", AGSIStorage, "Gas storage facility (AGSI)"),
    "gas_company": ("query_gas_company", AGSICompany, "Gas storage company (AGSI)"),
    "gas_country": ("query_gas_country", AGSICountry, "Gas storage by country (AGSI)"),
    "lng_terminal": ("query_lng_terminal", ALSITerminal, "LNG terminal (ALSI)"),
    "lng_lso": ("query_lng_lso", ALSILSO, "LNG system operator (ALSI)"),
    "lng_country": ("query_lng_country", ALSICountry, "LNG by country (ALSI)"),
}

_DROP = {"name", "code", "url", "info", "type"}
_LNG_NESTED = {"inventory", "dtmi"}
_BLANK = {None, "", "-"}


Dataset = StrEnum("Dataset", {name: name for name in DATASETS})


def parse_date(value: date | str, what: str) -> date:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        for fmt in ("%Y-%m-%d", "%Y%m%d"):
            try:
                return datetime.strptime(value.strip(), fmt).date()
            except ValueError:
                pass
    raise ValueError(f"{what} must be YYYY-MM-DD or YYYYMMDD, got {value!r}.")


def _numeric_or_text(name: str, values: list) -> pl.Series:
    cleaned = [None if v in _BLANK else v for v in values]
    try:
        return pl.Series(name, [None if v is None else float(v) for v in cleaned], dtype=pl.Float64)
    except (TypeError, ValueError):
        return pl.Series(name, cleaned, strict=False)


def parse_records(records: list[dict[str, Any]]) -> pl.DataFrame:
    rows = []
    for record in records:
        if record.get("status") == "N":
            continue
        row = {}
        for key, value in record.items():
            if key in _DROP:
                continue
            if key in _LNG_NESTED and isinstance(value, dict):
                value = value.get("lng")
            row[key] = value
        rows.append(row)

    found = list(dict.fromkeys(k for row in rows for k in row))
    lead = ["gasDayStart"] + (["gasDayEnd"] if "gasDayEnd" in found else [])
    names = list(dict.fromkeys([*lead, *found]))
    columns = []
    for name in names:
        values = [row.get(name) for row in rows]
        if name in ("gasDayStart", "gasDayEnd"):
            series = pl.Series(name, values, dtype=pl.String).str.to_date(strict=False)
        elif name == "updatedAt":
            series = pl.Series(name, values, dtype=pl.String).str.to_datetime(strict=False)
        elif name == "status":
            series = pl.Series(name, values, dtype=pl.String)
        else:
            series = _numeric_or_text(name, values)
        columns.append(series)
    return pl.DataFrame(columns).sort("gasDayStart", maintain_order=True)


def targets(dataset: str) -> pl.DataFrame:
    """Valid targets for a dataset: the name to pass, its EIC code, and gie-py's details
    (full_name for countries, country and company for facilities and operators)."""
    _, enum, _ = DATASETS[dataset]
    members = list(enum)
    data = {"target": [m.name for m in members], "code": [str(m.value) for m in members]}
    for attr in ("full_name", "country", "company"):
        if members and hasattr(members[0], attr):
            data[attr] = [str(getattr(m, attr)) for m in members]
    return pl.DataFrame(data, schema=dict.fromkeys(data, pl.String))


class GieService:
    def __init__(self, client: RawClient):
        self._client = client

    @classmethod
    def from_key(cls, api_key: str) -> "GieService":
        return cls(GieRawClient(api_key=api_key))

    def query(
        self, dataset: str, target: str, start_date: date | str, end_date: date | str
    ) -> pl.DataFrame:
        if dataset not in DATASETS:
            raise ValueError(f"Unknown GIE dataset {dataset!r}.")
        if not isinstance(target, str) or not target.strip():
            raise ValueError("target must be a non-empty string.")
        start, end = parse_date(start_date, "start_date"), parse_date(end_date, "end_date")
        if start > end:
            raise ValueError(f"start_date {start} is after end_date {end}.")

        method: Callable[..., list[dict]] = getattr(self._client, DATASETS[dataset][0])
        try:
            records = method(target.strip(), start=start.isoformat(), end=end.isoformat())
        except ValueError as exc:  # gie-py's lookup: "Invalid storage string" and the like
            raise ValueError(
                f"Unknown {dataset} target {target!r}. "
                f"GET /gie/{dataset}/targets lists the valid ones."
            ) from exc
        except NoMatchingDataError:
            logger.warning("%s %s: no data between %s and %s", dataset, target, start, end)
            records = []
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else "?"
            raise GieError(f"GIE answered HTTP {status} for {dataset} {target}.") from exc
        except requests.RequestException as exc:
            raise GieError(f"Could not reach GIE: {exc}") from exc
        return parse_records(records)
