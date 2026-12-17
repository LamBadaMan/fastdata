"""bql and BqlResult against hand-written BQL documents."""

import json
from datetime import date

import polars as pl
import pytest

from app.bloomberg import BqlResult


def column(name, kind, values):
    return {"name": name, "type": kind, "rank": 0, "values": values}


def item(values, kind="DOUBLE", dates=None, currency=None, ids=("IBM US Equity", "MSFT US Equity")):
    secondary = []
    if dates is not None:
        secondary.append(column("DATE", "DATE", dates))
    if currency is not None:
        secondary.append(column("CURRENCY", "STRING", currency))
    return {
        "idColumn": column("ID", "STRING", list(ids)),
        "valuesColumn": column("VALUE", kind, values),
        "secondaryColumns": secondary,
        "responseExceptions": [],
    }


def bql_message(results=None, exceptions=(), as_text=False):
    document = {"results": results or {}, "responseExceptions": list(exceptions)}
    return [{"type": "result", "data": json.dumps(document) if as_text else document}]


DATES = ["2024-01-02T00:00:00Z", "2024-01-02T00:00:00Z"]


def test_bql_request(bq, fake):
    fake.messages = bql_message()
    bq.bql("  get(px_last) for(['IBM US Equity'])  ")
    (spec,) = fake.requests
    assert (spec.service, spec.operation) == ("//blp/bqlsvc", "sendQuery")
    assert spec.payload == {"expression": "get(px_last) for(['IBM US Equity'])"}


@pytest.mark.parametrize("as_text", [False, True])
def test_bql_one_typed_frame_per_item(bq, fake, as_text):
    fake.messages = bql_message(
        {
            "name": item(["IBM", "MICROSOFT"], kind="STRING"),
            "px_last": item([170.5, float("nan")], dates=DATES, currency=["USD", "USD"]),
        },
        as_text=as_text,
    )
    result = bq.bql("get(name, px_last) for(['IBM US Equity', 'MSFT US Equity'])")
    assert len(result) == 2 and result.names == ["name", "px_last"] and result.errors == []
    px = result[1]
    assert px.columns == ["ID", "px_last", "DATE", "CURRENCY"]
    assert px.schema == pl.Schema(
        {"ID": pl.String, "px_last": pl.Float64, "DATE": pl.Date, "CURRENCY": pl.String}
    )
    assert px.row(0) == ("IBM US Equity", 170.5, date(2024, 1, 2), "USD")
    assert px["px_last"][1] is None


def test_bql_failure_returns_empty_result_with_errors(bq, fake):
    fake.messages = bql_message(exceptions=[{"message": "Error: Unable to parse request at 4"}])
    result = bq.bql("get(")
    assert len(result) == 0
    assert result.errors == ["Error: Unable to parse request at 4"]
    with pytest.raises(ValueError, match="Unable to parse"):
        result.combine()


def test_bql_rejects_empty_expression(bq):
    with pytest.raises(ValueError):
        bq.bql("  ")


# -- combine --------------------------------------------------------------------------


def frames():
    price = pl.DataFrame(
        {
            "ID": ["A", "B"],
            "px": [1.0, 2.0],
            "DATE": [date(2024, 1, 2)] * 2,
            "CURRENCY": ["USD"] * 2,
        }
    )
    ret = pl.DataFrame({"ID": ["B", "C"], "#ret": [0.1, 0.2], "DATE": [date(2024, 1, 3)] * 2})
    return BqlResult([price, ret], ["px", "#ret"])


def test_combine_without_on_joins_on_all_shared_columns():
    names = BqlResult(
        [
            pl.DataFrame({"ID": ["A", "B"], "name": ["a", "b"]}),
            pl.DataFrame({"ID": ["A", "B"], "px": [1.0, 2.0]}),
        ],
        ["name", "px"],
    )
    assert names.combine().sort("ID").rows() == [("A", "a", 1.0), ("B", "b", 2.0)]


def test_combine_on_id_suffixes_shared_columns_with_item_name():
    df = frames().combine(on="ID").sort("ID")
    assert df.columns == ["ID", "px", "DATE_px", "CURRENCY", "#ret", "DATE_#ret"]
    assert df["ID"].to_list() == ["A", "B", "C"]  # full join by default
    inner = frames().combine(on="ID", how="inner")
    assert inner["ID"].to_list() == ["B"]


def test_combine_can_refuse_shared_columns():
    with pytest.raises(ValueError, match="DATE"):
        frames().combine(on="ID", allow_common_columns=False)


def test_combine_needs_the_key_in_every_item():
    with pytest.raises(ValueError, match="no column"):
        frames().combine(on=["ID", "CURRENCY"])


def test_combine_of_nothing_is_empty():
    assert BqlResult().combine().is_empty()


def test_bql_sends_the_app_name_only_when_set(fake):
    from app.bloomberg import BQuery

    fake.messages = bql_message()
    BQuery(fake).bql("get(px_last) for(['IBM US Equity'])")
    BQuery(fake, bql_app_name="EXCEL").bql("get(px_last) for(['IBM US Equity'])")
    BQuery(fake, bql_app_name="").bql("get(px_last) for(['IBM US Equity'])")
    without, excel, empty = fake.requests
    assert without.optional == {} and empty.optional == {}
    assert excel.optional == {"clientContext": {"appName": "EXCEL"}}
    assert excel.payload == {"expression": "get(px_last) for(['IBM US Equity'])"}


def test_server_sends_excel_by_default_and_env_can_turn_it_off(monkeypatch):
    from app.settings import Settings

    monkeypatch.delenv("BQL_APP_NAME", raising=False)
    assert Settings(_env_file=None).bql_app_name == "EXCEL"
    monkeypatch.setenv("BQL_APP_NAME", "")
    assert Settings(_env_file=None).bql_app_name == ""
