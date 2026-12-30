"""The shared helper: pacing, caching, retries, and "unavailable" as its own answer."""

import gzip
import time
import traceback
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest
import requests
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from data_sources import client as client_module
from data_sources.client import NotFound, SourceUnavailable
from data_sources.models import SourceFetch

Sessions = sessionmaker[Session]
HOUR = timedelta(hours=1)


def fetches(session_factory: Sessions) -> list[SourceFetch]:
    with session_factory() as session:
        return list(session.scalars(select(SourceFetch).order_by(SourceFetch.id)))


def with_header(status: int, name: str, value: str) -> requests.Response:
    made = requests.Response()
    made.status_code = status
    made._content = b"{}"
    made.headers[name] = value
    return made


def test_an_answer_is_returned_and_written_down(web, make_client, session_factory) -> None:
    web.reply({"price": 1})
    answer = make_client().get("/quote", {"symbol": "ORCL"})
    [row] = fetches(session_factory)
    assert (answer.data, answer.fetch_id, answer.fetched_at) == (
        {"price": 1},
        row.id,
        row.fetched_at,
    )
    assert (row.source, row.endpoint, row.params) == ("finnhub", "/quote", {"symbol": "ORCL"})
    assert (row.outcome, row.http_status, row.attempts, row.error) == ("ok", 200, 1, None)


def test_nothing_there_and_no_answer_are_different(
    web, make_client, session_factory, sleeps
) -> None:
    web.reply([])
    assert make_client().get("/news").data == []
    web.reply((503, {}))
    with pytest.raises(SourceUnavailable):
        make_client().get("/news")
    assert [row.outcome for row in fetches(session_factory)] == ["empty", "unavailable"]


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(requests.ConnectionError("reset"), id="connection"),
        pytest.param(requests.Timeout("slow"), id="timeout"),
        pytest.param(requests.exceptions.ChunkedEncodingError("half"), id="broke-off-halfway"),
        pytest.param((429, {}), id="too-many-requests"),
        pytest.param((500, {}), id="server-error"),
        pytest.param((200, b"<html>Sorry</html>"), id="an-error-page-with-status-200"),
    ],
)
def test_a_short_failure_is_retried(web, make_client, session_factory, sleeps, failure) -> None:
    web.reply(failure, failure, {"ok": 1})
    assert make_client().get("/x").data == {"ok": 1}
    assert [wait for wait in sleeps if wait > 0.001] == [2, 4]
    [row] = fetches(session_factory)
    assert (row.outcome, row.attempts) == ("ok", 3)


def test_a_lasting_failure_is_unavailable_and_written_down(
    web, make_client, session_factory, sleeps
) -> None:
    web.reply(requests.ConnectionError("reset"))
    with pytest.raises(SourceUnavailable, match="finnhub is unavailable: ConnectionError"):
        make_client().get("/x")
    assert len(web.calls) == client_module.ATTEMPTS
    [row] = fetches(session_factory)
    assert (row.outcome, row.attempts, row.error) == ("unavailable", 4, "ConnectionError")


@pytest.mark.parametrize("status", [301, 400, 401, 403])
def test_a_refusal_is_not_retried(web, make_client, session_factory, status) -> None:
    """A wrong key stays wrong. Asking again only annoys the source."""
    web.reply((status, {}))
    with pytest.raises(SourceUnavailable) as caught:
        make_client().get("/x")
    assert (len(web.calls), caught.value.http_status) == (1, status)
    assert fetches(session_factory)[0].http_status == status


def test_not_found_can_be_told_apart(web, make_client) -> None:
    web.reply((404, {}))
    with pytest.raises(NotFound):
        make_client().get("/x")
    assert len(web.calls) == 1


def test_an_expected_404_says_what_it_means(web, make_client, session_factory, caplog) -> None:
    web.reply((404, {}))
    with pytest.raises(NotFound) as caught:
        make_client().get("/x", not_found="no such order")
    assert str(caught.value) == "no such order (HTTP 404)"
    assert "no such order" in caplog.text and "unavailable" not in caplog.text
    [asked] = fetches(session_factory)
    assert (asked.outcome, asked.http_status) == ("empty", 404)


def test_any_other_failure_stays_unavailable(
    web, make_client, session_factory, caplog, sleeps
) -> None:
    web.reply((503, {}))
    with pytest.raises(SourceUnavailable, match="finnhub is unavailable: HTTP 503") as caught:
        make_client().get("/x", not_found="no such order")
    assert not isinstance(caught.value, NotFound)
    assert "is unavailable" in caplog.text and "no such order" not in caplog.text
    assert fetches(session_factory)[0].outcome == "unavailable"


def test_the_wait_a_source_asks_for_is_respected(web, make_client, sleeps) -> None:
    web.reply(with_header(429, "Retry-After", "30"), {"ok": 1})
    make_client().get("/x")
    assert 30 in sleeps


def test_a_source_that_asks_for_an_hour_is_unavailable_now(web, make_client, sleeps) -> None:
    web.reply(with_header(429, "Retry-After", "3600"))
    with pytest.raises(SourceUnavailable):
        make_client().get("/x")
    assert (len(web.calls), [wait for wait in sleeps if wait > 0.001]) == (1, [])


# Pace


def test_requests_are_spread_out_across_all_clients_of_a_source(
    web, make_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The SEC needs two clients, because its lists and its figures are on two hosts. Together they
    must keep to one limit."""
    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    times = []
    web.reply({"ok": 1})
    monkeypatch.setitem(client_module.PACERS, "finnhub", client_module.Pacer(5))
    clients = [make_client(), make_client(base_url="https://other.example")]
    real = web.request

    def timed(*args, **kwargs):
        times.append(clock[0])
        return real(*args, **kwargs)

    monkeypatch.setattr(requests, "request", timed)
    for number in range(4):
        clients[number % 2].get("/x")
    assert [round(t - times[0], 6) for t in times] == [0, 0.2, 0.4, 0.6]


def test_retries_keep_the_pace_too(web, make_client, monkeypatch: pytest.MonkeyPatch) -> None:
    waits = []
    client = make_client()
    monkeypatch.setattr(client._pacer, "wait", lambda: waits.append(1))
    monkeypatch.setattr(time, "sleep", lambda s: None)
    web.reply((500, {}), (500, {}), {"ok": 1})
    client.get("/x")
    assert len(waits) == 3


# Cache


def test_the_same_question_is_answered_from_the_stored_copy(
    web, make_client, session_factory
) -> None:
    web.reply({"n": 1}, {"n": 2})
    first = make_client().get("/x", {"a": "1"}, cache_for=HOUR)
    # A new client, so the copy is on disk and not in the object.
    second = make_client().get("/x", {"a": "1"}, cache_for=HOUR)
    assert (second.data, second.from_cache, len(web.calls)) == ({"n": 1}, True, 1)
    # The real time it was fetched. Saying "now" would make old data look new.
    assert (second.fetched_at, second.fetch_id) == (first.fetched_at, first.fetch_id)
    assert len(fetches(session_factory)) == 1


def test_an_old_copy_another_question_or_no_cache_asks_again(web, make_client) -> None:
    web.reply({"n": 1})
    client = make_client()
    client.get("/x", cache_for=HOUR)
    client.get("/x", {"a": "2"}, cache_for=HOUR)
    client.get("/x")
    client.get("/x", cache_for=timedelta(microseconds=1))
    assert len(web.calls) == 4


def test_a_failure_is_never_cached(web, make_client) -> None:
    web.reply((403, {}))
    for _ in range(2):
        with pytest.raises(SourceUnavailable):
            make_client().get("/x", cache_for=HOUR)
    web.reply({"ok": 1})
    assert make_client().get("/x", cache_for=HOUR).data == {"ok": 1}


def test_a_damaged_copy_is_asked_for_again(web, make_client, tmp_path: Path) -> None:
    web.reply({"n": 1})
    make_client().get("/x", cache_for=HOUR)
    [file] = tmp_path.rglob("*.gz")
    whole = file.read_bytes()
    for damaged in (whole[:10], whole[:12] + b"\xff" * 9 + whole[21:], b""):
        file.write_bytes(damaged)
        assert make_client().get("/x", cache_for=HOUR).from_cache is False


def test_a_copy_from_a_database_that_was_built_anew_is_not_used(
    web, make_client, session_factory
) -> None:
    """The numbers start at 1 again, so the old fetch_id would point at another question."""
    web.reply({"n": 1}, {"n": 2}, {"n": 3})
    make_client().get("/x", cache_for=HOUR)
    with session_factory.begin() as session:
        session.execute(text("TRUNCATE source_fetches RESTART IDENTITY CASCADE"))
    make_client().get("/other")
    assert make_client().get("/x", cache_for=HOUR).data == {"n": 3}


def test_a_good_answer_survives_a_cache_that_cannot_be_written(
    web, make_client, tmp_path: Path
) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("not a folder")
    web.reply({"n": 1})
    assert make_client(cache_dir=blocked).get("/x", cache_for=HOUR).data == {"n": 1}


# Sending


def test_a_message_is_sent_once_and_written_down(web, make_client, session_factory) -> None:
    web.reply((201, {"id": "a"}))
    answer = make_client().send("/orders", {"client_order_id": "mine"})
    [call], [row] = web.calls, fetches(session_factory)
    assert (call["method"], call["json"]) == ("POST", {"client_order_id": "mine"})
    assert (answer.data, answer.fetch_id) == ({"id": "a"}, row.id)
    assert (row.outcome, row.params) == ("ok", {"client_order_id": "mine"})


@pytest.mark.parametrize("failure", [requests.Timeout("slow"), (500, {}), (429, {})])
def test_a_message_is_never_sent_twice(web, make_client, session_factory, sleeps, failure) -> None:
    """After a timeout nobody knows whether the order arrived."""
    web.reply(failure)
    with pytest.raises(SourceUnavailable):
        make_client().send("/orders", {})
    assert len(web.calls) == 1
    assert fetches(session_factory)[0].outcome == "unavailable"


def test_the_reason_for_a_refused_message_reaches_the_caller(web, make_client) -> None:
    web.reply((422, {"message": "client_order_id must be unique"}))
    with pytest.raises(SourceUnavailable, match="HTTP 422.*must be unique"):
        make_client().send("/orders", {})


# Keys


def test_the_key_is_sent_and_appears_nowhere_else(
    web, make_client, session_factory, tmp_path: Path, caplog: pytest.LogCaptureFixture, sleeps
) -> None:
    web.reply({"ok": 1})
    make_client().get("/x", cache_for=HOUR)
    assert web.calls[0]["headers"] == {"X-Key": "SECRET-KEY"}
    assert web.calls[0]["allow_redirects"] is False
    web.reply(requests.ConnectionError("https://source.example/?token=SECRET-KEY"))
    with pytest.raises(SourceUnavailable) as caught:
        make_client().get("/y")
    rows = [[row.params, row.error, row.endpoint] for row in fetches(session_factory)]
    cached = [gzip.decompress(file.read_bytes()).decode() for file in tmp_path.rglob("*.gz")]
    assert cached and '"ok"' in cached[0], "the search has to see the plain text"
    everywhere = f"{traceback.format_exception(caught.value)} {rows} {caplog.text} {cached}"
    assert "SECRET-KEY" not in everywhere


@pytest.mark.parametrize("key", ["", " SECRET-KEY", "SECRET-KEY\n", "SECRET\r\nKEY"])
def test_a_malformed_key_is_refused_without_showing_it(make_client, key: str) -> None:
    with pytest.raises(ValueError, match="X-Key is empty or malformed") as caught:
        make_client(headers={"X-Key": key})
    assert "SECRET" not in "".join(traceback.format_exception(caught.value))


def test_only_https_is_allowed(make_client: Callable) -> None:
    with pytest.raises(ValueError, match="https"):
        make_client(base_url="http://source.example")


@pytest.mark.parametrize("path", ["@evil.example/x", ".evil.example/x", "//evil.example", "x", ""])
def test_a_path_cannot_lead_to_another_host(web, make_client: Callable, path: str) -> None:
    """Joined to the address as text, "@evil.example" would send the key there."""
    for ask in (make_client().get, lambda p: make_client().send(p, {})):
        with pytest.raises(ValueError, match="must begin with one slash"):
            ask(path)
    assert web.calls == []


def test_a_question_that_was_never_asked_is_written_down(make_client, session_factory) -> None:
    make_client().record_not_covered("/news", {"symbol": "ORCL"}, "before the first year")
    [row] = fetches(session_factory)
    assert (row.outcome, row.attempts, row.http_status) == ("not_covered", 0, None)
