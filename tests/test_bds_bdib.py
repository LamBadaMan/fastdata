"""bds and bdib against hand-written responses in the shape blpapi delivers."""

import logging
from datetime import UTC, date, datetime, timedelta, timezone

import polars as pl
import pytest

from app.bloomberg import BloombergError
from app.bloomberg.parsers import BAR_SCHEMA

from .conftest import error_info
from .test_bdp_bdh import refdata, sec

# -- bds ------------------------------------------------------------------------------

HOLDERS = [
    {"Holder Name": "Vanguard", "Position": 100.0, "Filing Date": date(2024, 3, 31)},
    {"Holder Name": "BlackRock", "Position": 90.0, "Filing Date": date(2024, 3, 31)},
]


def test_bds_request(bq, fake):
    fake.messages = refdata()
    bq.bds("IBM US Equity", "DVD_HIST_ALL", overrides={"DVD_START_DT": "20200101"})
    (spec,) = fake.requests
    assert spec.operation == "ReferenceDataRequest"
    assert spec.payload == {
        "securities": ["IBM US Equity"],
        "fields": ["DVD_HIST_ALL"],
        "overrides": [{"fieldId": "DVD_START_DT", "value": "20200101"}],
    }


def test_bds_long_frame_with_union_of_columns_in_request_order(bq, fake):
    fake.messages = refdata(
        sec("MSFT US Equity", {"TOP_HOLDERS": HOLDERS[:1], "ISSUER": "MICROSOFT"}),
        sec("AAPL US Equity", {"TOP_HOLDERS": HOLDERS}),
    )
    df = bq.bds(["AAPL US Equity", "MSFT US Equity"], ["TOP_HOLDERS", "ISSUER"])
    assert df.columns == ["security", "field", "Holder Name", "Position", "Filing Date", "value"]
    assert df.schema["Position"] == pl.Float64 and df.schema["Filing Date"] == pl.Date
    assert df.select("security", "field", "Holder Name", "value").rows() == [
        ("AAPL US Equity", "TOP_HOLDERS", "Vanguard", None),
        ("AAPL US Equity", "TOP_HOLDERS", "BlackRock", None),
        ("MSFT US Equity", "TOP_HOLDERS", "Vanguard", None),
        ("MSFT US Equity", "ISSUER", None, "MICROSOFT"),
    ]


def test_bds_bulk_column_named_like_a_key_column_is_renamed(bq, fake):
    fake.messages = refdata(sec("X Index", {"INDX_MEMBERS": [{"security": "A Equity"}]}))
    df = bq.bds("X Index", "INDX_MEMBERS")
    assert df.columns == ["security", "field", "security_"]
    assert df.row(0) == ("X Index", "INDX_MEMBERS", "A Equity")


def test_bds_problems_are_warnings_and_empty_keeps_key_columns(bq, fake, caplog):
    fake.messages = refdata(sec("XXX Equity", error=error_info("Unknown/Invalid security")))
    with caplog.at_level(logging.WARNING, logger="fastdata.bloomberg"):
        df = bq.bds("XXX Equity", "DVD_HIST_ALL")
    assert df.columns == ["security", "field"] and df.height == 0
    assert "Unknown/Invalid security" in caplog.text


# -- bdib -----------------------------------------------------------------------------


def bars(*ticks, error=None):
    data = {"responseError": error} if error else {"barData": {"barTickData": list(ticks)}}
    return [{"type": "IntradayBarResponse", "data": data}]


def tick(time, close, volume=100):
    return {
        "time": time,
        "open": close - 1,
        "high": close + 1,
        "low": close - 2,
        "close": close,
        "volume": volume,
        "numEvents": 3,
        "value": close * volume,
    }


def test_bdib_request_converts_times_to_utc(bq, fake):
    fake.messages = bars()
    cet = timezone(timedelta(hours=1))
    bq.bdib("OMX Index", "trade", 60, datetime(2026, 11, 13, 9, tzinfo=cet), "2026-11-13T12:00")
    (spec,) = fake.requests
    assert spec.operation == "IntradayBarRequest"
    assert spec.payload == {
        "security": "OMX Index",
        "eventType": "TRADE",
        "interval": 60,
        "startDateTime": datetime(2026, 11, 13, 8),
        "endDateTime": datetime(2026, 11, 13, 12),
    }


def test_bdib_fixed_schema_sorted_by_naive_utc_time(bq, fake):
    fake.messages = bars(
        tick(datetime(2026, 11, 13, 10, tzinfo=UTC), 101.0),
        tick(datetime(2026, 11, 13, 9), 100),
    )
    df = bq.bdib("OMX Index", "TRADE", 60, date(2026, 11, 13), datetime(2026, 11, 13, 12))
    assert df.schema == pl.Schema(BAR_SCHEMA)
    assert df["time"].to_list() == [datetime(2026, 11, 13, 9), datetime(2026, 11, 13, 10)]
    assert df["close"].to_list() == [100.0, 101.0]
    assert df["security"].unique().to_list() == ["OMX Index"]


def test_bdib_empty_window_keeps_schema(bq, fake):
    fake.messages = bars()
    df = bq.bdib("OMX Index", "TRADE", 5, "2026-11-14", "2026-11-15")
    assert df.height == 0 and df.schema == pl.Schema(BAR_SCHEMA)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"event_type": "TRADES"},
        {"interval": 0},
        {"interval": 1441},
        {"interval": True},
        {"interval": 1.5},
        {"start_datetime": "2026-11-15"},
        {"security": ["A", "B"]},
    ],
)
def test_bdib_rejects_bad_input(bq, fake, kwargs):
    args = {
        "security": "OMX Index",
        "event_type": "TRADE",
        "interval": 5,
        "start_datetime": "2026-11-14",
        "end_datetime": "2026-11-15",
    } | kwargs
    with pytest.raises(ValueError):
        bq.bdib(**args)
    assert fake.requests == []


def test_bdib_bad_security_raises(bq, fake):
    fake.messages = bars(error=error_info("Unknown/Invalid security", "BAD_SEC"))
    with pytest.raises(BloombergError, match="Unknown/Invalid security"):
        bq.bdib("XXX Equity", "TRADE", 5, "2026-11-14", "2026-11-15")
