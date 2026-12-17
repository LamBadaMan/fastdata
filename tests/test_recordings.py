"""Replay real Bloomberg answers (record mode, RECORD_DIR) through the parsers.

The recordings contain Bloomberg data, so they stay out of git (recordings/ is ignored) and
this test only runs where they exist. It checks that every recorded answer parses, with the
key columns and types the API promises.
"""

from pathlib import Path

import polars as pl
import pytest

from app.bloomberg import parsers, recording
from app.bloomberg.bql import parse_bql

RECORDINGS = sorted((Path(__file__).parent.parent / "recordings").glob("*.json"))

pytestmark = pytest.mark.skipif(not RECORDINGS, reason="no recordings/ (made with RECORD_DIR)")


@pytest.mark.parametrize("path", RECORDINGS, ids=lambda p: p.stem)
def test_recorded_answer_parses(path):
    record = recording.load(path)
    if record["error"]:
        pytest.skip(f"recorded a failed request: {record['error']}")
    operation = record["request"]["operation"]
    payload = record["request"]["payload"]
    messages = record["messages"]

    if operation == "ReferenceDataRequest":
        df = parsers.parse_bdp(messages, payload["securities"], payload["fields"])
        assert df.columns == ["security", *payload["fields"]]
        assert df["security"].to_list() == payload["securities"]
        bulk = parsers.parse_bds(messages, payload["securities"], payload["fields"])
        assert bulk.columns[:2] == ["security", "field"]
    elif operation == "HistoricalDataRequest":
        df = parsers.parse_bdh(messages, payload["securities"], payload["fields"])
        assert df.schema["date"] == pl.Date and df.height > 0
    elif operation == "IntradayBarRequest":
        df = parsers.parse_bdib(messages, payload["security"])
        assert df.schema == pl.Schema(parsers.BAR_SCHEMA) and df.height > 0
    elif operation == "ExcelGetGridRequest":
        df = parsers.parse_bsrch(messages, warn_reach_max=False)
        # NumOfRecords is the number of matches; DataRecords holds what LIMIT let through.
        assert df.height == sum(len(m["data"].get("DataRecords", [])) for m in messages)
    elif operation in ("FieldSearchRequest", "FieldInfoRequest"):
        df = parsers.parse_bfld(messages)
        assert df.columns[:2] == ["id", "mnemonic"] and df.height > 0
    elif operation == "sendQuery":
        result = parse_bql(messages)
        assert result.names or result.errors
        for df in result:
            assert df.columns[0] == "ID"
    else:
        pytest.skip(f"no replay check for {operation}")
