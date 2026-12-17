"""BloombergSession against a fake blpapi: request filling, event loop, errors, reconnects."""

import importlib
import sys

import pytest

from app.bloomberg import (
    BloombergConnectionError,
    BloombergError,
    BloombergTimeoutError,
    RequestSpec,
    recording,
)

from . import fake_blpapi
from .fake_blpapi import PARTIAL_RESPONSE, REQUEST_STATUS, RESPONSE, Message, Session

SPEC = RequestSpec(
    "//blp/refdata",
    "ReferenceDataRequest",
    {
        "securities": ["A Equity", "B Equity"],
        "fields": ["PX_LAST"],
        "overrides": [{"fieldId": "X", "value": "1"}],
        "returnEids": True,
    },
)


@pytest.fixture
def session_module(monkeypatch):
    monkeypatch.setitem(sys.modules, "blpapi", fake_blpapi.module())
    module = importlib.import_module("app.bloomberg.session")
    yield importlib.reload(module)
    sys.modules.pop("app.bloomberg.session", None)


@pytest.fixture
def session(session_module):
    return session_module.BloombergSession(timeout_ms=500)


def answer(*events):
    Session.script = list(events)


def test_request_is_filled_and_messages_collected(session):
    answer(
        (PARTIAL_RESPONSE, [Message("ReferenceDataResponse", {"securityData": [1]})]),
        (RESPONSE, [Message("ReferenceDataResponse", {"securityData": [2]})]),
    )
    messages = session.send(SPEC)
    assert messages == [
        {"type": "ReferenceDataResponse", "data": {"securityData": [1]}},
        {"type": "ReferenceDataResponse", "data": {"securityData": [2]}},
    ]
    (request,) = Session.created[0].sent
    assert request.operation == "ReferenceDataRequest"
    assert request.element.to_plain() == SPEC.payload


def test_timeout_cancels_the_request(session):
    answer((PARTIAL_RESPONSE, [Message("ReferenceDataResponse", {})]))  # then silence
    with pytest.raises(BloombergTimeoutError, match="0.5s"):
        session.send(SPEC)
    assert Session.created[0].cancelled == ["cid-1"]


def test_request_failure_raises_bloomberg_error(session):
    reason = {"message": "Unknown request", "category": "BAD_ARGS"}
    answer((REQUEST_STATUS, [Message("RequestFailure", {"reason": reason})]))
    with pytest.raises(BloombergError, match=r"Unknown request \(BAD_ARGS\)"):
        session.send(SPEC)


def test_request_failure_after_connection_loss_is_a_connection_error(session):
    Session.drop_on_send = True
    answer((REQUEST_STATUS, [Message("RequestFailure", {"reason": {"message": "gone"}})]))
    with pytest.raises(BloombergConnectionError, match="session lost: gone"):
        session.send(SPEC)
    assert not session.connected


def test_lost_session_is_replaced_on_next_request(session):
    answer((RESPONSE, []))
    session.send(SPEC)
    first = Session.created[0]
    first.status("SessionTerminated")
    assert not session.connected

    session.send(SPEC)
    assert len(Session.created) == 2 and first.stopped
    # The old session's late "terminated" event must not mark the new one as dead.
    first.status("SessionTerminated")
    assert session.connected


def test_start_failure_is_a_connection_error(session):
    Session.start_ok = False
    with pytest.raises(BloombergConnectionError, match="Terminal running"):
        session.send(SPEC)


def test_record_mode_saves_request_answer_and_error(session_module, tmp_path):
    session = session_module.BloombergSession(timeout_ms=500, record_dir=tmp_path)
    answer((RESPONSE, [Message("ReferenceDataResponse", {"securityData": []})]))
    session.send(SPEC)
    answer()
    with pytest.raises(BloombergTimeoutError):
        session.send(SPEC)

    ok, failed = (recording.load(p) for p in sorted(tmp_path.glob("*.json")))
    assert ok["request"]["payload"] == SPEC.payload and ok["error"] is None
    assert ok["messages"] == [{"type": "ReferenceDataResponse", "data": {"securityData": []}}]
    assert failed["error"].startswith("BloombergTimeoutError")


def test_message_wrapped_in_its_type_name_is_unwrapped(session_module):
    message = Message("ReferenceDataResponse", {"ReferenceDataResponse": {"securityData": []}})
    assert session_module.message_to_py(message) == {"securityData": []}


BQL_SPEC = RequestSpec(
    "//blp/bqlsvc",
    "sendQuery",
    {"expression": "get(px_last) for(['IBM US Equity'])"},
    {"clientContext": {"appName": "EXCEL"}},
)


def test_optional_elements_are_set(session):
    answer((RESPONSE, []))
    session.send(BQL_SPEC)
    (request,) = Session.created[0].sent
    assert request.element.to_plain() == BQL_SPEC.payload | BQL_SPEC.optional


def test_optional_elements_the_request_lacks_are_skipped(session):
    fake_blpapi.Element.missing = {"clientContext"}
    answer((RESPONSE, []))
    session.send(BQL_SPEC)  # no error
    (request,) = Session.created[0].sent
    assert request.element.to_plain() == BQL_SPEC.payload
