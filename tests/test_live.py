"""Live tests: the client against a running fastdata server with a logged-in Terminal.

Not part of the normal test run. Start the server in the VM, then on the Mac:
    uv run pytest -m live
The server address comes from FASTDATA_URL (environment or .env), e.g.
    FASTDATA_URL=http://win-tgqdbtcv0op:8000
Checks are about structure, types and behaviour, not about today's prices.
"""

import warnings
from datetime import UTC, date, datetime, timedelta

import polars as pl
import pytest

fastdata_client = pytest.importorskip("fastdata_client")

from fastdata_client import (  # noqa: E402
    BloombergError,
    FastData,
    FastDataWarning,
    InvalidInput,
    ServerUnreachable,
)

pytestmark = pytest.mark.live

TODAY = date.today()


@pytest.fixture(scope="module")
def fd():
    with FastData(timeout=120) as client:
        try:
            health = client.health()
        except ServerUnreachable as exc:
            pytest.exit(f"Live tests need the server running: {exc}", returncode=1)
        if not health["bloomberg"]["connected"]:
            pytest.exit(f"Server reachable, but Bloomberg is not connected: {health}", returncode=1)
        yield client


def no_warnings(fn):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = fn()
    return result, [str(w.message) for w in caught if issubclass(w.category, FastDataWarning)]


# -- server -----------------------------------------------------------------------------


def test_health(fd):
    health = fd.health()
    assert health["bloomberg"] == {"available": True, "connected": True, "detail": None}
    assert health["gie"]["configured"], "GIE_KEY missing in the server's .env"


# -- Bloomberg ----------------------------------------------------------------------------


def test_bdp(fd):
    df, warned = no_warnings(
        lambda: fd.bdp(["AAPL US Equity", "MSFT US Equity"], ["PX_LAST", "NAME"])
    )
    assert df.schema == pl.Schema({"security": pl.String, "PX_LAST": pl.Float64, "NAME": pl.String})
    assert df["security"].to_list() == ["AAPL US Equity", "MSFT US Equity"]
    assert (df["PX_LAST"] > 0).all() and df["NAME"].null_count() == 0
    assert warned == []


def test_bdp_override_changes_the_value(fd):
    usd = fd.bdp("IBM US Equity", "CRNCY_ADJ_PX_LAST")["CRNCY_ADJ_PX_LAST"][0]
    eur = fd.bdp("IBM US Equity", "CRNCY_ADJ_PX_LAST", overrides={"EQY_FUND_CRNCY": "EUR"})
    assert eur["CRNCY_ADJ_PX_LAST"][0] != usd


def test_bdp_unknown_ticker_and_field_warn(fd):
    df, warned = no_warnings(
        lambda: fd.bdp(["XXXX Equity", "IBM US Equity"], ["PX_LAST", "NOT_A_FIELD"])
    )
    assert df["PX_LAST"][0] is None and df["PX_LAST"][1] > 0
    assert df.schema["NOT_A_FIELD"] == pl.Null
    text = " ".join(warned)
    assert "NOT_A_FIELD" in text and "XXXX Equity: no data" in text


def test_bdh(fd):
    df = fd.bdh(["AAPL US Equity", "MSFT US Equity"], "PX_LAST", TODAY - timedelta(days=14), TODAY)
    assert df.schema == pl.Schema({"security": pl.String, "date": pl.Date, "PX_LAST": pl.Float64})
    assert set(df["security"]) == {"AAPL US Equity", "MSFT US Equity"}
    for _, group in df.group_by("security"):
        assert group["date"].is_sorted() and group.height >= 5


def test_bdh_monthly(fd):
    df = fd.bdh(
        "SPX Index",
        "PX_LAST",
        TODAY - timedelta(days=200),
        TODAY,
        options={"periodicitySelection": "MONTHLY"},
    )
    assert 5 <= df.height <= 8


def test_bds(fd):
    df = fd.bds("IBM US Equity", "DVD_HIST_ALL")
    assert df.columns[:2] == ["security", "field"] and df.height > 10
    assert pl.Date in df.schema.values() and pl.Float64 in df.schema.values()


def test_bdib(fd):
    end = datetime.now(UTC).replace(tzinfo=None, minute=0, second=0, microsecond=0)
    df = fd.bdib("AAPL US Equity", "TRADE", 60, end - timedelta(days=7), end)
    assert df.schema["time"] == pl.Datetime("us") and df.height > 0
    assert df["time"].is_sorted() and (df["volume"] >= 0).all()


def test_bdib_bad_input(fd):
    with pytest.raises(InvalidInput):
        fd.bdib("AAPL US Equity", "TRADES", 60, TODAY - timedelta(days=1), TODAY)
    with pytest.raises(BloombergError):
        fd.bdib("XXXX Equity", "TRADE", 60, TODAY - timedelta(days=1), TODAY)


def test_bsrch(fd):
    df = fd.bsrch("FI:SRCHEX.@COCO", {"LIMIT": 3})
    assert df.columns == ["id"] and 0 < df.height <= 3


def test_bfld(fd):
    found = fd.bfld("last price")
    assert "PX_LAST" in found["mnemonic"].to_list()
    df, warned = no_warnings(lambda: fd.bfld(fields=["PX_LAST", "NOT_A_FIELD"]))
    assert df["mnemonic"].to_list() == ["PX_LAST"] and any("NOT_A_FIELD" in w for w in warned)


def test_bql_and_combine(fd):
    result = fd.bql("get(px_last, name) for(['IBM US Equity', 'MSFT US Equity'])")
    assert result.errors == [], "BQL refused; check BQL_APP_NAME in the server's .env"
    assert result.names == ["px_last", "name"]
    combined = result.combine()
    assert {"ID", "px_last", "name"} <= set(combined.columns) and combined.height == 2


def test_bql_syntax_error_is_reported_not_raised(fd):
    result, warned = no_warnings(lambda: fd.bql("get(px_last for(['IBM US Equity'])"))
    assert len(result) == 0 and "parse" in result.errors[0].lower() and len(warned) == 1


# -- GIE ------------------------------------------------------------------------------


def test_gie(fd):
    df = fd.gas_country("DE", TODAY - timedelta(days=20), TODAY)
    assert df.schema["gasDayStart"] == pl.Date and df.height > 5
    assert df["gasDayStart"].is_sorted() and df.schema["gasInStorage"] == pl.Float64


def test_gie_targets(fd):
    assert "zeebrugge" in fd.gie_targets("lng_terminal")["target"].to_list()
