"""bsrch and bfld against hand-written responses in the shape blpapi delivers."""

import logging

import polars as pl
import pytest

from app.bloomberg import BloombergError

from .conftest import error_info

# -- bsrch ----------------------------------------------------------------------------


def grid(records, titles=(), reach_max=False, error=""):
    data = {
        "NumOfFields": len(titles),
        "NumOfRecords": len(records),
        "ColumnTitles": list(titles),
        "DataRecords": [{"DataFields": list(r)} for r in records],
        "ReachMax": reach_max,
        "Error": error,
        "SequenceNumber": 0,
    }
    return [{"type": "GridResponse", "data": data}]


def s(value):
    return {"StringValue": value}


def d(value):
    return {"DoubleValue": value}


def test_bsrch_request(bq, fake):
    fake.messages = grid([])
    bq.bsrch("FI:SRCHEX.@COCO", {"LIMIT": 2})
    (spec,) = fake.requests
    assert (spec.service, spec.operation) == ("//blp/exrsvc", "ExcelGetGridRequest")
    assert spec.payload == {
        "Domain": "FI:SRCHEX.@COCO",
        "Overrides": [{"name": "LIMIT", "value": "2"}],
    }


def test_bsrch_without_titles_returns_ids(bq, fake):
    fake.messages = grid([[s("BX123 Corp")], [s("BY456 Corp")]])
    df = bq.bsrch("FI:SRCHEX.@COCO", {"LIMIT": 2})
    assert df.columns == ["id"]
    assert df["id"].to_list() == ["BX123 Corp", "BY456 Corp"]


def test_bsrch_with_titles_types_blanks_and_repeated_titles(bq, fake, caplog):
    fake.messages = grid(
        [[s("A"), d(1.5), s("x")], [s("B"), d(float("nan")), s("y")]],
        titles=["Name", "Score", "Name"],
    )
    with caplog.at_level(logging.WARNING, logger="fastdata.bloomberg"):
        df = bq.bsrch("BI:TPD", {"LIMIT": 100})
    assert df.columns == ["Name", "Score", "Name_1"]
    assert df.schema["Score"] == pl.Float64
    assert df["Score"].to_list() == [1.5, None]
    assert "renamed" in caplog.text


def test_bsrch_warns_when_limit_reached_unless_limit_given(bq, fake, caplog):
    fake.messages = grid([[s("A")]], reach_max=True)
    with caplog.at_level(logging.WARNING, logger="fastdata.bloomberg"):
        bq.bsrch("FI:SRCHEX.@COCO")
        assert "LIMIT" in caplog.text
        caplog.clear()
        bq.bsrch("FI:SRCHEX.@COCO", [("limit", 5)])
        assert caplog.text == ""


def test_bsrch_error_raises(bq, fake):
    fake.messages = grid([], error="Invalid search domain")
    with pytest.raises(BloombergError, match="Invalid search domain"):
        bq.bsrch("NOPE:X")


def test_bsrch_empty_result_keeps_titles(bq, fake):
    fake.messages = grid([], titles=["Ticker", "Coupon"])
    df = bq.bsrch("FI:SRCHEX.@COCO")
    assert df.columns == ["Ticker", "Coupon"] and df.height == 0


# -- bfld -----------------------------------------------------------------------------


def fields_response(*items, error=None):
    data = {"fieldSearchError": error} if error else {"fieldData": list(items)}
    return [{"type": "fieldResponse", "data": data}]


def field_item(fid, mnemonic, description, datatype="Double", doc="Some text"):
    return {
        "id": fid,
        "fieldInfo": {
            "mnemonic": mnemonic,
            "description": description,
            "datatype": datatype,
            "categoryName": ["Market", "Pricing"],
            "documentation": doc,
            "ftype": "Price",
            "property": [],
        },
    }


def test_bfld_search_request_and_rows(bq, fake):
    fake.messages = fields_response(field_item("PR005", "PX_LAST", "Last Price"))
    df = bq.bfld("last price")
    (spec,) = fake.requests
    assert (spec.service, spec.operation) == ("//blp/apiflds", "FieldSearchRequest")
    assert spec.payload == {"searchSpec": "last price", "returnFieldDocumentation": False}
    assert df.columns == ["id", "mnemonic", "description", "datatype", "ftype", "category"]
    assert df.row(0) == ("PR005", "PX_LAST", "Last Price", "Double", "Price", "Market; Pricing")


def test_bfld_by_mnemonic_with_documentation_and_unknown_field(bq, fake, caplog):
    fake.messages = fields_response(
        field_item("PR005", "PX_LAST", "Last Price"),
        {"id": "NOT_A_FIELD", "fieldError": error_info("Unknown field", "BAD_FLD", "")},
    )
    with caplog.at_level(logging.WARNING, logger="fastdata.bloomberg"):
        df = bq.bfld(fields=["PX_LAST", "NOT_A_FIELD"], documentation=True)
    (spec,) = fake.requests
    assert spec.operation == "FieldInfoRequest"
    assert spec.payload == {"id": ["PX_LAST", "NOT_A_FIELD"], "returnFieldDocumentation": True}
    assert df.height == 1 and df["documentation"].to_list() == ["Some text"]
    assert "Unknown field" in caplog.text


@pytest.mark.parametrize("kwargs", [{}, {"search": "x", "fields": ["PX_LAST"]}, {"search": ""}])
def test_bfld_needs_exactly_one_of_search_or_fields(bq, kwargs):
    with pytest.raises(ValueError):
        bq.bfld(**kwargs)


def test_bfld_search_error_raises(bq, fake):
    fake.messages = fields_response(error=error_info("Bad search", "BAD_ARGS", ""))
    with pytest.raises(BloombergError, match="Bad search"):
        bq.bfld("x")


def test_bfld_merges_answers_split_over_several_messages(bq, fake):
    # Live, a search for "last price" came back in 10 messages.
    fake.messages = fields_response(field_item("PR005", "PX_LAST", "Last Price")) + fields_response(
        field_item("RQ005", "LAST_PRICE", "Last Trade/Last Price")
    )
    assert bq.bfld("last price")["mnemonic"].to_list() == ["PX_LAST", "LAST_PRICE"]
