"""The HTTP layer: routing, JSON and Arrow responses, warnings header, error codes, health."""

import base64
import json
import sys
from datetime import date

import polars as pl
import pytest
from fastapi.testclient import TestClient

from app.api.responses import ARROW
from app.api.routers.bloomberg import get_bquery
from app.api.warnings import HEADER
from app.bloomberg import (
    BloombergConnectionError,
    BloombergError,
    BloombergTimeoutError,
    BQuery,
)
from app.main import app

from .conftest import error_info
from .test_bdp_bdh import histdata, refdata, sec


@pytest.fixture
def no_blpapi(monkeypatch):
    """Behave like the Mac: blpapi cannot be imported."""
    monkeypatch.setitem(sys.modules, "blpapi", None)
    monkeypatch.delitem(sys.modules, "app.bloomberg.session", raising=False)


@pytest.fixture
def client(fake, no_blpapi):
    with TestClient(app, raise_server_exceptions=False) as c:
        app.dependency_overrides[get_bquery] = lambda: BQuery(fake)
        yield c
    app.dependency_overrides.clear()


class Failing:
    def __init__(self, exc):
        self.exc = exc

    def send(self, spec):
        raise self.exc


# -- responses ------------------------------------------------------------------------


def test_bdp_json_records(client, fake):
    fake.messages = refdata(
        sec("IBM US Equity", {"PX_LAST": float("nan"), "NXT_CALL_DT": date(2030, 1, 1)})
    )
    r = client.post(
        "/bloomberg/bdp", json={"securities": "IBM US Equity", "fields": ["PX_LAST", "NXT_CALL_DT"]}
    )
    assert r.status_code == 200 and r.headers["content-type"] == "application/json"
    assert r.json() == [{"security": "IBM US Equity", "PX_LAST": None, "NXT_CALL_DT": "2030-01-01"}]
    assert HEADER not in r.headers


def test_bdh_arrow_keeps_types(client, fake):
    fake.messages = [histdata("AAPL US Equity", [{"date": date(2024, 1, 2), "PX_LAST": 185.6}])]
    r = client.post(
        "/bloomberg/bdh",
        headers={"Accept": ARROW},
        json={
            "securities": ["AAPL US Equity"],
            "fields": ["PX_LAST"],
            "start_date": "2024-01-01",
            "end_date": "20240105",
            "options": {"periodicitySelection": "DAILY"},
        },
    )
    assert r.status_code == 200 and r.headers["content-type"] == ARROW
    df = pl.read_ipc_stream(r.content)
    assert df.schema == pl.Schema({"security": pl.String, "date": pl.Date, "PX_LAST": pl.Float64})
    (spec,) = fake.requests
    assert (
        spec.payload["startDate"] == "20240101" and spec.payload["periodicitySelection"] == "DAILY"
    )


def test_warnings_reach_the_caller(client, fake):
    fake.messages = refdata(sec("XXX Equity", error=error_info("Unknown/Invalid security")))
    r = client.post("/bloomberg/bdp", json={"securities": "XXX Equity", "fields": "PX_LAST"})
    assert r.status_code == 200
    (message,) = json.loads(r.headers[HEADER])
    assert "Unknown/Invalid security" in message


@pytest.mark.parametrize(
    ("path", "body", "operation"),
    [
        (
            "/bloomberg/bds",
            {"securities": "IBM US Equity", "fields": "DVD_HIST_ALL"},
            "ReferenceDataRequest",
        ),
        (
            "/bloomberg/bdib",
            {
                "security": "IBM US Equity",
                "interval": 5,
                "start_datetime": "2024-01-02T14:30:00",
                "end_datetime": "2024-01-02T15:00:00Z",
            },
            "IntradayBarRequest",
        ),
        (
            "/bloomberg/bsrch",
            {"domain": "FI:SRCHEX.@COCO", "overrides": [["LIMIT", 2]]},
            "ExcelGetGridRequest",
        ),
        ("/bloomberg/bfld", {"search": "last price"}, "FieldSearchRequest"),
        ("/bloomberg/bfld", {"fields": ["PX_LAST"], "documentation": True}, "FieldInfoRequest"),
    ],
)
def test_other_endpoints_reach_bquery(client, fake, path, body, operation):
    r = client.post(path, json=body)
    assert r.status_code == 200, r.text
    assert isinstance(r.json(), list)
    assert fake.requests[0].operation == operation


def bql_doc():
    item = {
        "idColumn": {"name": "ID", "type": "STRING", "values": ["IBM US Equity"]},
        "valuesColumn": {"name": "VALUE", "type": "DOUBLE", "values": [170.5]},
        "secondaryColumns": [{"name": "DATE", "type": "DATE", "values": ["2024-01-02T00:00:00Z"]}],
    }
    return [{"type": "result", "data": {"results": {"px_last": item}, "responseExceptions": []}}]


def test_bql_json_envelope(client, fake):
    fake.messages = bql_doc()
    r = client.post("/bloomberg/bql", json={"expression": "get(px_last) for(['IBM US Equity'])"})
    assert r.json() == {
        "names": ["px_last"],
        "errors": [],
        "format": "json",
        "frames": [[{"ID": "IBM US Equity", "px_last": 170.5, "DATE": "2024-01-02"}]],
    }


def test_bql_arrow_envelope(client, fake):
    fake.messages = bql_doc()
    r = client.post(
        "/bloomberg/bql", headers={"Accept": ARROW}, json={"expression": "get(px_last) for(['X'])"}
    )
    body = r.json()
    assert body["format"] == "arrow"
    df = pl.read_ipc_stream(base64.b64decode(body["frames"][0]))
    assert df.schema["DATE"] == pl.Date


# -- errors ---------------------------------------------------------------------------


def test_invalid_content_is_422_with_error_body(client, fake):
    r = client.post(
        "/bloomberg/bdh",
        json={
            "securities": "X",
            "fields": "PX_LAST",
            "start_date": "20240105",
            "end_date": "20240101",
        },
    )
    assert r.status_code == 422
    assert r.json()["error"] == "InvalidInput" and "after" in r.json()["detail"]
    assert fake.requests == []


@pytest.mark.parametrize(
    "body",
    [
        {"fields": "PX_LAST"},  # missing securities
        {"securities": "X", "fields": "PX_LAST", "unknown": 1},  # extra key
        {"securities": 5, "fields": "PX_LAST"},  # wrong type
    ],
)
def test_wrong_json_shape_is_422(client, body):
    assert client.post("/bloomberg/bdp", json=body).status_code == 422


@pytest.mark.parametrize(
    ("exc", "status"),
    [
        (BloombergError("Response error: Bad args (BAD_ARGS)"), 400),
        (BloombergConnectionError("Terminal not logged in"), 503),
        (BloombergTimeoutError("No answer for 32s"), 504),
        (RuntimeError("bug"), 500),
    ],
)
def test_error_mapping(client, exc, status):
    app.dependency_overrides[get_bquery] = lambda: BQuery(Failing(exc))
    r = client.post("/bloomberg/bdp", json={"securities": "X", "fields": "PX_LAST"})
    assert r.status_code == status
    assert r.json() == {"error": type(exc).__name__, "detail": str(exc)}


def test_without_blpapi_bloomberg_is_503(no_blpapi):
    with TestClient(app) as c:
        r = c.post("/bloomberg/bdp", json={"securities": "X", "fields": "PX_LAST"})
    assert r.status_code == 503 and "blpapi is not installed" in r.json()["detail"]


# -- health ---------------------------------------------------------------------------


def test_health_without_blpapi(no_blpapi):
    with TestClient(app) as c:
        body = c.get("/health").json()
    assert body["status"] == "degraded"
    assert body["bloomberg"]["available"] is False
    assert "blpapi" in body["bloomberg"]["detail"]


class FakeSession:
    def __init__(self, fail=False):
        self.fail, self.connected = fail, False

    def start(self):
        if self.fail:
            raise BloombergConnectionError("Is the Terminal running and logged in?")
        self.connected = True

    def stop(self):
        pass


@pytest.mark.parametrize(("fail", "connected"), [(False, True), (True, False)])
def test_health_reports_and_retries_the_session(no_blpapi, fail, connected):
    with TestClient(app) as c:
        app.state.session = FakeSession(fail)
        app.state.gie = object()  # any service counts as configured
        body = c.get("/health").json()
    assert body["bloomberg"]["connected"] is connected
    assert body["status"] == ("ok" if connected else "degraded")
    if fail:
        assert "Terminal" in body["bloomberg"]["detail"]


def test_startup_warnings_reach_the_console(no_blpapi):
    import logging

    with TestClient(app):
        handlers = logging.getLogger("fastdata").handlers
    assert any(type(h) is logging.StreamHandler for h in handlers)
