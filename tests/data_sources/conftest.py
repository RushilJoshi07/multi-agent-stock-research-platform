from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import requests
from sqlalchemy.orm import Session, sessionmaker

from data_sources import client as client_module
from data_sources.client import SourceClient
from data_sources.formats import Source


class FakeWeb:
    """Answers `requests.request`. Give it replies in order; the last one repeats."""

    def __init__(self) -> None:
        self.replies: list[Any] = []
        self.calls: list[dict[str, Any]] = []

    def reply(self, *replies: Any) -> None:
        """Each reply is JSON data, a (status, data) pair, a full Response, or an exception."""
        self.replies = list(replies)

    def request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        self.calls.append({"method": method, "url": url, **kwargs})
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, requests.Response) else response(reply)


def response(reply: Any, headers: dict[str, str] | None = None) -> requests.Response:
    status, data = reply if isinstance(reply, tuple) else (200, reply)
    made = requests.Response()
    made.status_code = status
    made._content = data if isinstance(data, bytes) else requests.compat.json.dumps(data).encode()
    made.headers.update(headers or {})
    return made


@pytest.fixture
def web(monkeypatch: pytest.MonkeyPatch) -> FakeWeb:
    fake = FakeWeb()
    monkeypatch.setattr(requests, "request", fake.request)
    return fake


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Every wait, recorded instead of slept."""
    recorded: list[float] = []
    monkeypatch.setattr("time.sleep", recorded.append)
    return recorded


@pytest.fixture
def make_client(
    session_factory: sessionmaker[Session], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable:
    for source in Source:
        monkeypatch.setitem(client_module.PACERS, source, client_module.Pacer(1_000_000))

    def make(**changes: Any) -> SourceClient:
        arguments = {
            "source": Source.FINNHUB,
            "base_url": "https://source.example/api",
            "headers": {"X-Key": "SECRET-KEY"},
            "session_factory": session_factory,
            "cache_dir": tmp_path,
            **changes,
        }
        return client_module.SourceClient(**arguments)

    return make
