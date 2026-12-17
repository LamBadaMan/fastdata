"""End to end: fastdata_client.FastData -> server app -> fake Bloomberg / fake GIE.

The client talks to the real FastAPI app through Starlette's test client, so the whole path
(JSON body, Arrow answer, warnings header, error bodies) is exercised.
"""

import sys
from datetime import date, datetime, timedelta, timezone

import polars as pl
import pytest
from fastapi.testclient import TestClient

fastdata_client = pytest.importorskip("fastdata_client")

from fastdata_client import (  # noqa: E402
    BloombergConnectionError,
    BloombergError,
    BloombergTimeoutError,
    BqlResult,
    FastData,
    FastDataWarning,
    GieError,
    InvalidInput,
    ServerError,
    ServerUnreachable,
)

from app.api.routers.bloomberg import get_bquery  # noqa: E402
from app.api.routers.gie import get_gie  # noqa: E402
from app.bloomberg import BloombergConnectionError as ServerConnectionError  # noqa: E402
from app.bloomberg import BloombergError as ServerBloombergError  # noqa: E402
from app.bloomberg import BloombergTimeoutError as ServerTimeoutError  # noqa: E402
from app.bloomberg import BqlResult as ServerBqlResult  # noqa: E402
from app.bloomberg import BQuery  # noqa: E402
from app.main import app  # noqa: E402

from .conftest import error_info  # noqa: E402
from .test_bdp_bdh import histdata, refdata, sec  # noqa: E402
from .test_bds_bdib import bars, tick  # noqa: E402
from .test_bql import bql_message, item  # noqa: E402
from .test_gie import AGSI  # noqa: E402


class Failing:
    def __init__(self, exc):
        self.exc = exc

    def send(self, spec):
        raise self.exc


@pytest.fixture
def server(monkeypatch, fake):
    monkeypatch.setitem(sys.modules, "blpapi", None)
    monkeypatch.delitem(sys.modules, "app.bloomberg.session", raising=False)
    with TestClient(app, raise_server_exceptions=False) as http:
        app.dependency_overrides[get_bquery] = lambda: BQuery(fake)
        yield http
    app.dependency_overrides.clear()


@pytest.fixture
def fd(server):
    return FastData(http=server)


def fail_with(exc):
    app.dependency_overrides[get_bquery] = lambda: BQuery(Failing(exc))


# -- Bloomberg ------------------------------------------------------------------------


def test_bdp_types_survive_the_trip(fd, fake):
    fake.messages = refdata(
        sec("IBM US Equity", {"PX_LAST": 170.5, "NXT_CALL_DT": date(2030, 1, 1), "N": None})
    )
    df = fd.bdp("IBM US Equity", ["PX_LAST", "NXT_CALL_DT", "N"])
    assert df.schema == pl.Schema(
        {"security": pl.String, "PX_LAST": pl.Float64, "NXT_CALL_DT": pl.Date, "N": pl.Null}
    )


def test_override_dates_are_sent_as_yyyymmdd(fd, fake):
    fake.messages = refdata(sec("IBM US Equity", {"PX_LAST": 1.0}))
    fd.bdp("IBM US Equity", "PX_LAST", overrides={"REFERENCE_DATE": date(2020, 7, 15)})
    fd.bdp("IBM US Equity", "PX_LAST", overrides=[("EQY_FUND_CRNCY", "SEK")])
    first, second = (spec.payload["overrides"] for spec in fake.requests)
    assert first == [{"fieldId": "REFERENCE_DATE", "value": "20200715"}]
    assert second == [{"fieldId": "EQY_FUND_CRNCY", "value": "SEK"}]


def test_bdh_with_date_objects_and_options(fd, fake):
    fake.messages = [histdata("TLT US Equity", [{"date": date(2019, 1, 2), "PX_LAST": 1.0}])]
    df = fd.bdh(
        ["TLT US Equity"],
        ["PX_LAST"],
        start_date=date(2019, 1, 1),
        end_date=date(2019, 1, 7),
        options={"periodicitySelection": "DAILY"},
    )
    (spec,) = fake.requests
    assert (spec.payload["startDate"], spec.payload["endDate"]) == ("20190101", "20190107")
    assert df.schema["date"] == pl.Date and df.height == 1


def test_bdib_sends_aware_datetimes_as_utc(fd, fake):
    fake.messages = bars(tick(datetime(2026, 11, 13, 9), 100.0))
    cet = timezone(timedelta(hours=1))
    df = fd.bdib(
        "OMX Index", "TRADE", 60, datetime(2026, 11, 13, 9, tzinfo=cet), datetime(2026, 11, 13, 12)
    )
    (spec,) = fake.requests
    assert spec.payload["startDateTime"] == datetime(2026, 11, 13, 8)
    assert df.schema["time"] == pl.Datetime("us")


def test_bds_bsrch_bfld(fd, fake):
    fake.messages = refdata(sec("IBM US Equity", {"DVD_HIST_ALL": [{"Amount": 1.5}]}))
    assert fd.bds("IBM US Equity", "DVD_HIST_ALL").columns == ["security", "field", "Amount"]
    fake.messages = [{"type": "GridResponse", "data": {"DataRecords": []}}]
    assert fd.bsrch("FI:SRCHEX.@COCO", {"LIMIT": 1}).height == 0
    fake.messages = [{"type": "fieldResponse", "data": {"fieldData": []}}]
    assert fd.bfld("last price").columns[:2] == ["id", "mnemonic"]
    assert [s.operation for s in fake.requests] == [
        "ReferenceDataRequest",
        "ExcelGetGridRequest",
        "FieldSearchRequest",
    ]


def test_server_warnings_become_python_warnings(fd, fake):
    fake.messages = refdata(sec("XXX Equity", error=error_info("Unknown/Invalid security")))
    with pytest.warns(FastDataWarning, match="Unknown/Invalid security"):
        fd.bdp("XXX Equity", "PX_LAST")


def test_warnings_can_be_switched_off(server, fake, recwarn):
    fake.messages = refdata(sec("XXX Equity", error=error_info("Unknown/Invalid security")))
    FastData(http=server, warn=False).bdp("XXX Equity", "PX_LAST")
    assert not [w for w in recwarn if issubclass(w.category, FastDataWarning)]


def test_bql_result_with_typed_frames(fd, fake):
    fake.messages = bql_message(
        {"px_last": item([1.5, 2.5], dates=["2024-01-02T00:00:00Z"] * 2, currency=["USD"] * 2)}
    )
    result = fd.bql("get(px_last) for(['IBM US Equity', 'MSFT US Equity'])")
    assert isinstance(result, BqlResult) and result.names == ["px_last"]
    assert result[0].schema["DATE"] == pl.Date
    assert result.combine().height == 2


def test_failed_bql_is_empty_with_errors_and_a_warning(fd, fake):
    fake.messages = bql_message(exceptions=[{"message": "Unable to parse"}])
    with pytest.warns(FastDataWarning, match="Unable to parse") as caught:
        result = fd.bql("get(")
    assert len(result) == 0 and result.errors == ["Unable to parse"]
    assert len([w for w in caught if issubclass(w.category, FastDataWarning)]) == 1  # not twice


# -- errors ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("server_error", "client_error"),
    [
        (ServerBloombergError("Response error: Bad args (BAD_ARGS)"), BloombergError),
        (ServerConnectionError("Is the Terminal running and logged in?"), BloombergConnectionError),
        (ServerTimeoutError("No answer from Bloomberg for 32s"), BloombergTimeoutError),
        (RuntimeError("bug"), ServerError),
    ],
)
def test_server_errors_become_client_errors(fd, server_error, client_error):
    fail_with(server_error)
    with pytest.raises(client_error, match=str(server_error)[:10]):
        fd.bdp("IBM US Equity", "PX_LAST")


def test_bad_input_is_invalid_input(fd, fake):
    with pytest.raises(InvalidInput, match="after"):
        fd.bdh("X", "PX_LAST", "20240105", "20240101")
    with pytest.raises(InvalidInput, match="securities"):
        fd.bdp(5, "PX_LAST")  # wrong JSON shape: FastAPI's own validation
    assert issubclass(InvalidInput, ValueError)


def test_unreachable_server_names_the_url():
    with FastData("http://127.0.0.1:9", timeout=2) as fd:
        with pytest.raises(ServerUnreachable, match=r"127\.0\.0\.1:9.*Tailscale"):
            fd.health()


def test_url_from_environment(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # no .env here
    monkeypatch.delenv("API_BASE_URL", raising=False)
    monkeypatch.setenv("FASTDATA_URL", "http://win-tgqdbtcv0op:8000")
    with FastData() as fd:
        assert fd.url == "http://win-tgqdbtcv0op:8000"
    monkeypatch.delenv("FASTDATA_URL")
    with pytest.raises(ValueError, match="FASTDATA_URL"):
        FastData()
    (tmp_path / ".env").write_text("FASTDATA_URL=http://from-dotenv:8000\n")
    with FastData() as fd:
        assert fd.url == "http://from-dotenv:8000"
    monkeypatch.delenv("FASTDATA_URL")  # load_dotenv put it into the environment


# -- GIE and health ---------------------------------------------------------------------


class FakeGie:
    def __init__(self):
        self.calls = []

    def query(self, dataset, target, start_date, end_date):
        from app.gie.service import parse_records

        self.calls.append((dataset, target, start_date, end_date))
        if target == "down":
            from app.gie.service import GieError as ServerGieError

            raise ServerGieError("GIE answered HTTP 503")
        return parse_records(AGSI)


def test_gie(fd):
    gie = FakeGie()
    app.dependency_overrides[get_gie] = lambda: gie
    df = fd.gas_country("DE", date(2024, 1, 1), "2024-01-03")
    assert df.schema["gasDayStart"] == pl.Date and df.height == 2
    assert gie.calls == [("gas_country", "DE", "2024-01-01", "2024-01-03")]
    assert "DE" in fd.gie_targets("gas_country")["target"].to_list()
    with pytest.raises(GieError, match="503"):
        fd.lng_country("down", "2024-01-01", "2024-01-02")
    with pytest.raises(InvalidInput):
        fd.gie("oil", "DE", "2024-01-01", "2024-01-02")


def test_health(fd):
    body = fd.health()
    assert body["bloomberg"]["available"] is False and body["status"] == "degraded"


# -- BqlResult parity -------------------------------------------------------------------


@pytest.mark.parametrize("kwargs", [{}, {"on": "ID"}, {"on": "ID", "how": "inner"}])
def test_client_and_server_bql_results_combine_the_same(kwargs):
    frames = [
        pl.DataFrame({"ID": ["A", "B"], "px": [1.0, 2.0], "DATE": [date(2024, 1, 2)] * 2}),
        pl.DataFrame({"ID": ["B", "C"], "ret": [0.1, 0.2], "DATE": [date(2024, 1, 2)] * 2}),
    ]
    names = ["px", "ret"]
    client = BqlResult(frames, names).combine(**kwargs).sort("ID")
    server = ServerBqlResult(frames, names).combine(**kwargs).sort("ID")
    assert client.equals(server)
