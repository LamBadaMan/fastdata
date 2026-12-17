"""bdp and bdh against hand-written responses in the shape blpapi delivers.

Replace with recordings from the VM (record mode) once available.
"""

import logging
from datetime import date

import polars as pl
import pytest

from app.bloomberg import BloombergError

from .conftest import error_info


def refdata(*securities):
    return [{"type": "ReferenceDataResponse", "data": {"securityData": list(securities)}}]


def sec(name, field_data=None, exceptions=(), error=None, seq=0):
    item = {
        "security": name,
        "eidData": [],
        "sequenceNumber": seq,
        "fieldExceptions": list(exceptions),
        "fieldData": field_data or {},
    }
    if error:
        item["securityError"] = error
    return item


# -- bdp ------------------------------------------------------------------------------


def test_bdp_request(bq, fake):
    fake.messages = refdata(sec("IBM US Equity", {"PX_LAST": 1.0}))
    bq.bdp(
        "IBM US Equity",
        "PX_LAST",
        overrides={"EQY_FUND_CRNCY": "SEK"},
        options={"returnEids": True},
    )
    (spec,) = fake.requests
    assert (spec.service, spec.operation) == ("//blp/refdata", "ReferenceDataRequest")
    assert spec.payload == {
        "securities": ["IBM US Equity"],
        "fields": ["PX_LAST"],
        "overrides": [{"fieldId": "EQY_FUND_CRNCY", "value": "SEK"}],
        "returnEids": True,
    }


def test_bdp_wide_frame_in_request_order_with_inferred_types(bq, fake):
    fake.messages = refdata(
        sec("MSFT US Equity", {"PX_LAST": 410.5, "NAME": "MICROSOFT CORP", "NXT_CALL_DT": None}),
        sec(
            "AAPL US Equity", {"PX_LAST": 190, "NAME": "APPLE INC", "NXT_CALL_DT": date(2030, 1, 1)}
        ),
    )
    df = bq.bdp(["AAPL US Equity", "MSFT US Equity"], ["PX_LAST", "NAME", "NXT_CALL_DT"])
    assert df.columns == ["security", "PX_LAST", "NAME", "NXT_CALL_DT"]
    assert df["security"].to_list() == ["AAPL US Equity", "MSFT US Equity"]
    assert df.schema == pl.Schema(
        {"security": pl.String, "PX_LAST": pl.Float64, "NAME": pl.String, "NXT_CALL_DT": pl.Date}
    )
    assert df["PX_LAST"].to_list() == [190.0, 410.5]


def test_bdp_field_case_follows_request(bq, fake):
    fake.messages = refdata(sec("IBM US Equity", {"PX_LAST": 1.0}))
    assert bq.bdp("IBM US Equity", "px_last").columns == ["security", "px_last"]


def test_bdp_bad_security_and_field_give_nulls_and_one_warning(bq, fake, caplog):
    fake.messages = refdata(
        sec(
            "IBM US Equity",
            {"PX_LAST": 1.0},
            exceptions=[
                {"fieldId": "NOT_A_FIELD", "errorInfo": error_info("Field not valid", "BAD_FLD")}
            ],
        ),
        sec("XXX Equity", error=error_info("Unknown/Invalid security")),
    )
    with caplog.at_level(logging.WARNING, logger="fastdata.bloomberg"):
        df = bq.bdp(["IBM US Equity", "XXX Equity"], ["PX_LAST", "NOT_A_FIELD"])
    assert df.rows() == [("IBM US Equity", 1.0, None), ("XXX Equity", None, None)]
    assert df.schema["NOT_A_FIELD"] == pl.Null
    (record,) = caplog.records
    assert "2 problem(s)" in record.message and "Unknown/Invalid security" in record.message


def test_bdp_merges_partial_responses(bq, fake):
    fake.messages = refdata(sec("A Equity", {"PX_LAST": 1.0})) + refdata(
        sec("B Equity", {"PX_LAST": 2.0})
    )
    assert bq.bdp(["A Equity", "B Equity"], "PX_LAST")["PX_LAST"].to_list() == [1.0, 2.0]


def test_bdp_bulk_field_becomes_list_of_structs(bq, fake):
    holders = [{"Holder Name": "X", "Position": 10.0}, {"Holder Name": "Y", "Position": 5.0}]
    fake.messages = refdata(sec("IBM US Equity", {"TOP_20_HOLDERS_PUBLIC_FILINGS": holders}))
    df = bq.bdp("IBM US Equity", "TOP_20_HOLDERS_PUBLIC_FILINGS")
    assert isinstance(df.schema["TOP_20_HOLDERS_PUBLIC_FILINGS"], pl.List)


def test_response_error_raises(bq, fake):
    fake.messages = [
        {
            "type": "ReferenceDataResponse",
            "data": {"responseError": error_info("Bad args", "BAD_ARGS", "")},
        }
    ]
    with pytest.raises(BloombergError, match=r"Response error: Bad args \(BAD_ARGS\)"):
        bq.bdp("IBM US Equity", "PX_LAST")


def test_bdp_rejects_bad_input_before_sending(bq, fake):
    with pytest.raises(ValueError):
        bq.bdp([], "PX_LAST")
    with pytest.raises(ValueError, match="clash"):
        bq.bdp("IBM US Equity", "security")
    with pytest.raises(ValueError, match="options may not set"):
        bq.bdp("IBM US Equity", "PX_LAST", options={"fields": ["X"]})
    assert fake.requests == []


def test_bdp_empty_answer_keeps_columns(bq, fake):
    fake.messages = refdata()
    df = bq.bdp("IBM US Equity", ["PX_LAST", "NAME"])
    assert df.columns == ["security", "PX_LAST", "NAME"] and df.height == 0


# -- bdh ------------------------------------------------------------------------------


def histdata(name, points, error=None, exceptions=()):
    data = {
        "security": name,
        "eidData": [],
        "sequenceNumber": 0,
        "fieldExceptions": list(exceptions),
        "fieldData": points,
    }
    if error:
        data["securityError"] = error
    return {"type": "HistoricalDataResponse", "data": {"securityData": data}}


def test_bdh_request(bq, fake):
    fake.messages = []
    bq.bdh(
        ["TLT US Equity"],
        ["PX_LAST"],
        start_date=date(2019, 1, 1),
        end_date="2019-01-07",
        options={"periodicitySelection": "MONTHLY"},
    )
    (spec,) = fake.requests
    assert spec.operation == "HistoricalDataRequest"
    assert spec.payload == {
        "securities": ["TLT US Equity"],
        "fields": ["PX_LAST"],
        "startDate": "20190101",
        "endDate": "20190107",
        "periodicitySelection": "MONTHLY",
    }


def test_bdh_long_by_date_wide_by_field(bq, fake):
    fake.messages = [
        histdata("MSFT US Equity", [{"date": date(2024, 1, 2), "PX_LAST": 370.0}]),
        histdata(
            "AAPL US Equity",
            [
                {"date": date(2024, 1, 2), "PX_LAST": 185.6, "PX_VOLUME": 82488700},
                {"date": date(2024, 1, 3), "PX_LAST": 184.3},
            ],
        ),
    ]
    df = bq.bdh(
        ["AAPL US Equity", "MSFT US Equity"], ["PX_LAST", "PX_VOLUME"], "20240101", "20240105"
    )
    assert df.schema == pl.Schema(
        {"security": pl.String, "date": pl.Date, "PX_LAST": pl.Float64, "PX_VOLUME": pl.Int64}
    )
    assert df.rows() == [
        ("AAPL US Equity", date(2024, 1, 2), 185.6, 82488700),
        ("AAPL US Equity", date(2024, 1, 3), 184.3, None),
        ("MSFT US Equity", date(2024, 1, 2), 370.0, None),
    ]


def test_bdh_invalid_security_gives_no_rows(bq, fake, caplog):
    fake.messages = [histdata("XXX Equity", [], error=error_info("Unknown/Invalid security"))]
    with caplog.at_level(logging.WARNING, logger="fastdata.bloomberg"):
        df = bq.bdh("XXX Equity", "PX_LAST", "20240101", "20240105")
    assert df.height == 0 and df.columns == ["security", "date", "PX_LAST"]
    assert "Unknown/Invalid security" in caplog.text


def test_bdh_rejects_reversed_dates(bq):
    with pytest.raises(ValueError, match="after"):
        bq.bdh("IBM US Equity", "PX_LAST", "20240105", "20240101")


def test_bdp_warns_when_a_security_gets_no_data_at_all(bq, fake, caplog):
    # As recorded live: an unknown ticker comes back with empty fieldData and no securityError.
    fake.messages = refdata(
        sec(
            "XXXX Equity",
            {},
            exceptions=[
                {
                    "fieldId": "NOT_A_FIELD",
                    "errorInfo": error_info("Field not valid", "BAD_FLD", "INVALID_FIELD"),
                }
            ],
        ),
        sec("IBM US Equity", {"PX_LAST": 267.77}),  # NXT_CALL_DT missing: normal, no warning
    )
    with caplog.at_level(logging.WARNING, logger="fastdata.bloomberg"):
        bq.bdp(["XXXX Equity", "IBM US Equity"], ["PX_LAST", "NXT_CALL_DT", "NOT_A_FIELD"])
    assert "XXXX Equity: no data for PX_LAST, NXT_CALL_DT (unknown security?)" in caplog.text
    assert "IBM US Equity: no data" not in caplog.text
