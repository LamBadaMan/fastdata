"""GIE: record cleaning, the service around gie-py's raw client, and the /gie endpoints.

gie-py's real client is used with its network call (_fetch) replaced, so target lookups and
gie-py's own errors are exercised for real.
"""

import logging
import sys
from datetime import date, datetime

import polars as pl
import pytest
import requests
from fastapi.testclient import TestClient
from gie import GieRawClient
from gie.exceptions import NoMatchingDataError

from app.api.responses import ARROW
from app.api.routers.gie import get_gie
from app.gie.service import GieError, GieService, parse_records, targets
from app.main import app

AGSI = [  # newest first, as GIE sends them
    {
        "name": "Germany",
        "code": "DE",
        "url": "DE",
        "gasDayStart": "2024-01-03",
        "gasDayEnd": "2024-01-04",
        "gasInStorage": "-",
        "consumption": "",
        "injection": "0.5",
        "full": "80.12",
        "status": "N",
        "info": [],
        "updatedAt": "2024-01-04 18:00:00",
    },
    {
        "name": "Germany",
        "code": "DE",
        "url": "DE",
        "gasDayStart": "2024-01-02",
        "gasDayEnd": "2024-01-03",
        "gasInStorage": "200.5",
        "consumption": "",
        "injection": "-",
        "full": "79.9",
        "status": "E",
        "info": [],
        "updatedAt": "2024-01-03 18:00:00",
    },
    {
        "name": "Germany",
        "code": "DE",
        "url": "DE",
        "gasDayStart": "2024-01-01",
        "gasInStorage": "201.25",
        "consumption": "",
        "injection": "1",
        "full": "80.0",
        "status": "C",
        "info": [],
        "updatedAt": "2024-01-02 18:00:00",
    },
]

ALSI = [
    {
        "name": "Zeebrugge",
        "gasDayStart": "2024-01-01",
        "inventory": {"gwh": "1200.5", "lng": "190.1"},
        "dtmi": {"gwh": "2000", "lng": "300"},
        "sendOut": "55.5",
        "status": "C",
        "updatedAt": "2024-01-02 18:00:00",
    }
]


# -- cleaning -------------------------------------------------------------------------


def test_agsi_records_become_a_typed_daily_series():
    df = parse_records(AGSI)
    assert df.columns == [
        "gasDayStart",
        "gasDayEnd",
        "gasInStorage",
        "consumption",
        "injection",
        "full",
        "status",
        "updatedAt",
    ]
    assert df.schema["gasDayStart"] == pl.Date
    assert df.schema["gasDayEnd"] == pl.Date
    assert df.schema["gasInStorage"] == pl.Float64
    assert df.schema["updatedAt"] == pl.Datetime("us")
    assert df["gasDayStart"].to_list() == [date(2024, 1, 1), date(2024, 1, 2)]  # "N" dropped
    assert df["injection"].to_list() == [1.0, None]  # "-" is missing, not 0
    assert df["consumption"].to_list() == [None, None]
    assert df["updatedAt"][0] == datetime(2024, 1, 2, 18)


def test_alsi_nested_values_keep_the_lng_figure():
    df = parse_records(ALSI)
    assert df.row(0, named=True) | {"updatedAt": None} == {
        "gasDayStart": date(2024, 1, 1),
        "inventory": 190.1,
        "dtmi": 300.0,
        "sendOut": 55.5,
        "status": "C",
        "updatedAt": None,
    }


def test_no_records_give_an_empty_frame_with_the_date_column():
    assert parse_records([]).schema == pl.Schema({"gasDayStart": pl.Date})


@pytest.mark.parametrize(
    ("dataset", "first"),
    [("gas_country", ("EU", "EU", "European Union")), ("lng_lso", None)],
)
def test_targets(dataset, first):
    df = targets(dataset)
    assert df.columns[:2] == ["target", "code"] and df.height > 10
    if first:
        assert df.row(0) == first


# -- service --------------------------------------------------------------------------


@pytest.fixture
def raw(monkeypatch):
    """gie-py's raw client with the HTTP call replaced; set raw.result to records or an error."""
    client = GieRawClient(api_key="test")
    client.calls = []
    client.result = AGSI

    def fetch(obj, t, start, end):
        client.calls.append((obj, t, start, end))
        if isinstance(client.result, Exception):
            raise client.result
        return client.result

    monkeypatch.setattr(client, "_fetch", fetch)
    return client


@pytest.fixture
def gie(raw):
    return GieService(raw)


def test_query_passes_target_and_iso_dates(gie, raw):
    df = gie.query("gas_country", "DE", "20240101", date(2024, 1, 3))
    ((obj, _, start, end),) = raw.calls
    assert (obj.name, start, end) == ("DE", "2024-01-01", "2024-01-03")
    assert df.height == 2


def test_unknown_target_points_to_the_target_list(gie):
    with pytest.raises(ValueError, match="GET /gie/gas_storage/targets"):
        gie.query("gas_storage", "nowhere", "2024-01-01", "2024-01-02")


@pytest.mark.parametrize(
    ("start", "end"), [("2024-01-05", "2024-01-01"), ("01.01.2024", "2024-01-02")]
)
def test_bad_dates(gie, start, end):
    with pytest.raises(ValueError):
        gie.query("gas_country", "DE", start, end)


def test_no_data_is_an_empty_frame_and_a_warning(gie, raw, caplog):
    raw.result = NoMatchingDataError()
    with caplog.at_level(logging.WARNING, logger="fastdata.gie"):
        df = gie.query("gas_country", "DE", "2024-01-01", "2024-01-02")
    assert df.height == 0 and "no data" in caplog.text


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (requests.HTTPError(response=type("R", (), {"status_code": 401})()), "HTTP 401"),
        (requests.ConnectionError("no route"), "Could not reach GIE"),
    ],
)
def test_platform_errors_become_gie_errors(gie, raw, error, message):
    raw.result = error
    with pytest.raises(GieError, match=message):
        gie.query("gas_country", "DE", "2024-01-01", "2024-01-02")


# -- endpoints ------------------------------------------------------------------------


@pytest.fixture
def client(gie, monkeypatch):
    monkeypatch.setitem(sys.modules, "blpapi", None)
    monkeypatch.delitem(sys.modules, "app.bloomberg.session", raising=False)
    with TestClient(app, raise_server_exceptions=False) as c:
        app.dependency_overrides[get_gie] = lambda: gie
        yield c
    app.dependency_overrides.clear()


BODY = {"target": "DE", "start_date": "2024-01-01", "end_date": "2024-01-03"}


def test_gie_endpoint_json_and_arrow(client):
    r = client.post("/gie/gas_country", json=BODY)
    assert r.status_code == 200
    assert r.json()[0]["gasDayStart"] == "2024-01-01" and r.json()[1]["injection"] is None
    r = client.post("/gie/gas_country", json=BODY, headers={"Accept": ARROW})
    assert pl.read_ipc_stream(r.content).schema["gasDayStart"] == pl.Date


def test_gie_errors(client, raw):
    r = client.post("/gie/gas_storage", json=BODY | {"target": "nowhere"})
    assert r.status_code == 422 and "targets" in r.json()["detail"]
    raw.result = requests.ConnectionError("down")
    r = client.post("/gie/gas_country", json=BODY)
    assert r.status_code == 502 and r.json()["error"] == "GieError"


def test_no_data_warning_reaches_the_caller(client, raw):
    raw.result = NoMatchingDataError()
    r = client.post("/gie/lng_country", json=BODY | {"target": "BE"})
    assert r.status_code == 200 and r.json() == []
    assert "no data" in r.headers["X-Fastdata-Warnings"]


def test_targets_endpoint(client):
    r = client.get("/gie/gas_country/targets")
    assert {"target": "DE", "code": "DE", "full_name": "Germany"} in r.json()
    assert client.get("/gie/nothing/targets").status_code == 422


def test_without_key_gie_is_503(monkeypatch):
    monkeypatch.setitem(sys.modules, "blpapi", None)
    monkeypatch.delitem(sys.modules, "app.bloomberg.session", raising=False)
    import app.main as main_module
    from app.settings import Settings

    # Ignore any GIE_KEY in the environment or in a .env file.
    monkeypatch.setattr(main_module, "get_settings", lambda: Settings(gie_key=None, _env_file=None))
    with TestClient(app) as c:
        r = c.post("/gie/gas_country", json=BODY)
        health = c.get("/health").json()
    assert r.status_code == 503 and "GIE_KEY" in r.json()["detail"]
    assert health["gie"] == {"configured": False}
