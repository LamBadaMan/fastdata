from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from app.bloomberg.params import (
    as_list,
    check_field_names,
    normalize_overrides,
    overrides_payload,
    to_bbg_date,
    to_utc_datetime,
)


def test_as_list_accepts_string_and_sequence():
    assert as_list("AAPL US Equity", "securities") == ["AAPL US Equity"]
    assert as_list((" a ", "b"), "fields") == ["a", "b"]


@pytest.mark.parametrize("bad", [[], [""], ["ok", "  "], [1]])
def test_as_list_rejects_empty_or_non_strings(bad):
    with pytest.raises(ValueError):
        as_list(bad, "fields")


def test_field_names_may_not_clash_with_key_columns():
    with pytest.raises(ValueError, match="Date"):
        check_field_names(["PX_LAST", "Date"], ("security", "date"))


@pytest.mark.parametrize(
    "value", [date(2024, 1, 2), datetime(2024, 1, 2, 15), "20240102", "2024-01-02", " 2024-01-02 "]
)
def test_to_bbg_date(value):
    assert to_bbg_date(value) == "20240102"


@pytest.mark.parametrize("value", ["2024/01/02", "20241302", "", 20240102])
def test_to_bbg_date_rejects(value):
    with pytest.raises(ValueError):
        to_bbg_date(value)


def test_to_utc_datetime():
    assert to_utc_datetime(datetime(2024, 1, 2, 9)) == datetime(2024, 1, 2, 9)
    cet = timezone(timedelta(hours=1))
    assert to_utc_datetime(datetime(2024, 1, 2, 9, tzinfo=cet)) == datetime(2024, 1, 2, 8)
    assert to_utc_datetime(datetime(2024, 1, 2, 9, tzinfo=UTC)).tzinfo is None
    assert to_utc_datetime(date(2024, 1, 2)) == datetime(2024, 1, 2)
    assert to_utc_datetime("2024-01-02T09:30:00+01:00") == datetime(2024, 1, 2, 8, 30)
    with pytest.raises(ValueError):
        to_utc_datetime("yesterday")


def test_overrides_from_mapping_and_pairs():
    expected = [("EQY_FUND_CRNCY", "SEK"), ("REFERENCE_DATE", "20200715"), ("FLAG", "Y")]
    mapping = {"EQY_FUND_CRNCY": "SEK", "REFERENCE_DATE": date(2020, 7, 15), "FLAG": True}
    assert normalize_overrides(mapping) == expected
    assert normalize_overrides(list(mapping.items())) == expected
    assert normalize_overrides(None) == []
    assert overrides_payload({"A": 1.5}) == [{"fieldId": "A", "value": "1.5"}]


@pytest.mark.parametrize("bad", [{"A": None}, [("A",)], ["AB"], "A=1", 5, [(1, "x")]])
def test_overrides_rejects_bad_input(bad):
    with pytest.raises(TypeError):
        normalize_overrides(bad)
