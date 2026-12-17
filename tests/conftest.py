from typing import Any

import pytest

from app.bloomberg import BQuery, RequestSpec


class FakeTransport:
    """Stands in for BloombergSession: records the requests, returns canned messages."""

    def __init__(self, messages: list[dict[str, Any]] | None = None):
        self.messages = messages or []
        self.requests: list[RequestSpec] = []

    def send(self, spec: RequestSpec) -> list[dict[str, Any]]:
        self.requests.append(spec)
        return self.messages


@pytest.fixture
def fake():
    return FakeTransport()


@pytest.fixture
def bq(fake):
    return BQuery(fake)


def error_info(message: str, category: str = "BAD_SEC", subcategory: str = "INVALID_SECURITY"):
    return {
        "source": "test",
        "code": 1,
        "category": category,
        "message": message,
        "subcategory": subcategory,
    }
