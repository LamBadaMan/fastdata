"""Normalise user input into what Bloomberg requests expect.

Same conventions as polars-bloomberg:
- securities and fields may be a single string or a sequence of strings
- overrides may be a mapping or a sequence of (name, value) pairs
- dates may be date objects, "YYYYMMDD" or "YYYY-MM-DD"
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any

Overrides = Mapping[str, Any] | Sequence[tuple[str, Any]] | None


def as_list(value: str | Sequence[str], what: str) -> list[str]:
    """A string or a sequence of strings -> a non-empty list of stripped, non-empty strings."""
    items = [value] if isinstance(value, str) else list(value)
    if not items:
        raise ValueError(f"No {what} given.")
    cleaned = []
    for item in items:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"Each of the {what} must be a non-empty string, got {item!r}.")
        cleaned.append(item.strip())
    return cleaned


def one_string(value: str, what: str) -> str:
    """Exactly one non-empty string (no lists)."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what} must be one non-empty string, got {value!r}.")
    return value.strip()


def check_field_names(fields: list[str], reserved: tuple[str, ...]) -> None:
    """Fields may not share a name with the key columns of the result."""
    clashes = [f for f in fields if f.lower() in reserved]
    if clashes:
        raise ValueError(f"Field name(s) {clashes} clash with the result columns {list(reserved)}.")


def to_bbg_date(value: date | str, what: str = "date") -> str:
    """date, 'YYYYMMDD' or 'YYYY-MM-DD' -> 'YYYYMMDD'."""
    if isinstance(value, datetime):
        return value.strftime("%Y%m%d")
    if isinstance(value, date):
        return value.strftime("%Y%m%d")
    if isinstance(value, str):
        text = value.strip()
        for fmt in ("%Y%m%d", "%Y-%m-%d"):
            try:
                return datetime.strptime(text, fmt).strftime("%Y%m%d")
            except ValueError:
                pass
    raise ValueError(f"{what} must be a date, 'YYYYMMDD' or 'YYYY-MM-DD', got {value!r}.")


def to_utc_datetime(value: datetime | date | str, what: str = "datetime") -> datetime:
    """Naive datetimes are taken as UTC, aware ones are converted, a date means midnight UTC.

    Returns a naive datetime holding UTC, which is what intraday requests expect.
    """
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.strip())
        except ValueError as exc:
            raise ValueError(
                f"{what} must be an ISO 8601 date or datetime, got {value!r}."
            ) from exc
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(UTC).replace(tzinfo=None)
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    raise ValueError(f"{what} must be a datetime, date or ISO 8601 string, got {value!r}.")


def _override_value(name: str, value: Any) -> str:
    if value is None:
        raise TypeError(f"Override {name!r} has no value.")
    if isinstance(value, bool):
        return "Y" if value else "N"
    if isinstance(value, date):  # also datetime
        return value.strftime("%Y%m%d")
    return str(value)


def normalize_overrides(overrides: Overrides) -> list[tuple[str, str]]:
    """Mapping or (name, value) pairs -> list of (name, text value)."""
    if overrides is None:
        return []
    if isinstance(overrides, Mapping):
        pairs = list(overrides.items())
    elif isinstance(overrides, Sequence) and not isinstance(overrides, str):
        pairs = []
        for pair in overrides:
            if not isinstance(pair, Sequence) or isinstance(pair, str) or len(pair) != 2:
                raise TypeError(f"Each override must be a (name, value) pair, got {pair!r}.")
            pairs.append((pair[0], pair[1]))
    else:
        raise TypeError("overrides must be a mapping or a sequence of (name, value) pairs.")

    result = []
    for name, value in pairs:
        if not isinstance(name, str) or not name.strip():
            raise TypeError(f"Override names must be non-empty strings, got {name!r}.")
        result.append((name.strip(), _override_value(name, value)))
    return result


def overrides_payload(overrides: Overrides) -> list[dict[str, str]]:
    """Overrides in the shape of the 'overrides' element of refdata requests."""
    return [{"fieldId": name, "value": value} for name, value in normalize_overrides(overrides)]
