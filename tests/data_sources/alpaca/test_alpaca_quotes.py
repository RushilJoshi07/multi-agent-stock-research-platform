"""Quotes: stored before they are returned, missing when missing, odd ones with a note.

The structure is that of a real answer from 2026-12-29. The numbers are made up.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from data_sources.alpaca.__main__ import main
from data_sources.alpaca.connection import DataClient
from data_sources.alpaca.quotes import fetch_quotes, notes, store_quotes
from data_sources.client import Answer, SourceUnavailable
from data_sources.models import Quote, SourceFetch


def quote(**changes) -> dict:
    now = f"{datetime.now(UTC):%Y-%m-%dT%H:%M:%S}.123456789Z"
    given = {"ap": 10.5, "as": 200, "ax": "V", "bp": 10.25, "bs": 100, "bx": "V"}
    return {**given, "c": ["R"], "t": now, "z": "A", **changes}


def rows(session_factory) -> list[Quote]:
    with session_factory() as session:
        return list(session.scalars(select(Quote).order_by(Quote.id)))


@pytest.fixture
def ask(web, settings, session_factory):
    def ask(given: object, *tickers: str):
        web.reply({"quotes": given})
        client = DataClient(settings, session_factory)
        return fetch_quotes(tickers or ("ORCL",), session_factory, client)

    return ask


def test_a_quote_is_stored_and_the_stored_row_is_returned(ask, web, session_factory) -> None:
    reading = ask({"ORCL": quote(t="2026-12-29T19:50:06.072349122Z")})["ORCL"]
    [row] = rows(session_factory)
    [call] = web.calls
    assert call["url"] == "https://data.alpaca.markets/v2/stocks/quotes/latest"
    assert call["params"] == {"symbols": "ORCL", "feed": "iex"}
    assert (row.id, row.ticker, row.feed) == (reading.quote.id, "ORCL", "IEX")
    assert (row.bid_price, row.bid_size) == (Decimal("10.25"), 100)
    assert (row.ask_price, row.ask_size) == (Decimal("10.5"), 200)
    # The quote's own time, never earlier than it: the last 122 nanoseconds are rounded up.
    assert row.available_at == datetime(2026, 12, 29, 19, 50, 6, 72350, tzinfo=UTC)
    with session_factory() as session:
        fetch = session.get(SourceFetch, row.fetch_id)
    assert (row.fetched_at, fetch.outcome) == (fetch.fetched_at, "ok")


def test_nothing_is_returned_if_it_cannot_be_stored(ask, session_factory, monkeypatch) -> None:
    def full(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("data_sources.alpaca.quotes._store", full)
    with pytest.raises(OSError):
        ask({"ORCL": quote()})
    assert rows(session_factory) == []


def test_a_price_of_zero_means_that_nobody_is_there(ask, session_factory) -> None:
    reading = ask({"ORCL": quote(bp=0, bs=0)})["ORCL"]
    [row] = rows(session_factory)
    assert (row.bid_price, row.bid_size, row.ask_price) == (None, None, Decimal("10.5"))
    assert reading.notes == ("nobody was buying",)
    assert ask({"ORCL": quote(ap=0, bp=0)})["ORCL"].notes == (
        "nobody was buying",
        "nobody was selling",
    )


def test_a_ticker_that_is_not_in_the_answer_is_missing(ask, session_factory) -> None:
    readings = ask({"ORCL": quote(), "OTHER": quote()}, "ORCL", "NONE")
    assert set(readings) == {"ORCL", "NONE"}
    assert (readings["NONE"].quote, readings["NONE"].notes) == (
        None,
        ("Alpaca gave no quote for this ticker",),
    )
    assert [row.ticker for row in rows(session_factory)] == ["ORCL"]
    assert ask({}, "NONE")["NONE"].quote is None


@pytest.mark.parametrize(
    "changes",
    [
        {"t": None},
        {"t": "0001-01-01T00:00:00Z"},
        {"t": "2026-12-29T19:50:06"},
        {"t": "soon"},
        {"bp": None},
        {"bp": "NaN"},
        {"bp": -1},
        {"bp": True},
        {"as": None},
        {"as": 1.5},
    ],
    ids=str,
)
def test_an_unreadable_quote_is_missing_and_does_not_hide_the_others(
    ask, session_factory, changes
) -> None:
    readings = ask({"ORCL": quote(**changes), "JPM": quote()}, "ORCL", "JPM")
    assert readings["ORCL"].quote is None
    assert "could not be read" in readings["ORCL"].notes[0]
    assert readings["JPM"].quote.ticker == "JPM"


@pytest.mark.parametrize("data", [None, [], {}, {"quotes": None}, {"message": "sorry"}])
def test_an_answer_without_quotes_is_unavailable(web, settings, session_factory, data) -> None:
    web.reply(data)
    with pytest.raises(SourceUnavailable):
        fetch_quotes(["ORCL"], session_factory, DataClient(settings, session_factory))


def test_no_answer_is_unavailable(web, settings, session_factory, sleeps) -> None:
    web.reply((503, {}))
    with pytest.raises(SourceUnavailable):
        fetch_quotes(["ORCL"], session_factory, DataClient(settings, session_factory))


# Notes


def test_a_normal_quote_has_no_note(ask) -> None:
    assert ask({"ORCL": quote()})["ORCL"].notes == ()


def test_a_crossed_quote_is_returned_as_it_came_with_a_note(ask) -> None:
    reading = ask({"ORCL": quote(bp=11, ap=10)})["ORCL"]
    assert (reading.quote.bid_price, reading.quote.ask_price) == (11, 10)
    assert reading.notes == ("crossed: the buying price is above the selling price",)


@pytest.mark.parametrize(
    ("quoted", "asked", "old"),
    [
        # 28 December 2026 is a Monday. Hours in UTC; New York opens at 14:30 and closes at 21:00.
        pytest.param((24, 17), (28, 14, 29), False, id="thursdays-quote-before-mondays-open"),
        pytest.param((24, 17), (28, 14, 30), True, id="thursdays-quote-from-mondays-open-on"),
        pytest.param((24, 17), (28, 20), True, id="thursdays-quote-on-monday-afternoon"),
        pytest.param((24, 17), (26, 20), False, id="nothing-opened-on-the-weekend"),
        pytest.param((28, 20), (28, 23), False, id="mondays-quote-in-the-evening"),
        pytest.param((28, 20), (29, 14), False, id="mondays-quote-early-on-tuesday"),
        pytest.param((29, 13, 5), (29, 20), True, id="from-before-todays-open-in-the-afternoon"),
        pytest.param((29, 13, 5), (29, 14, 29), False, id="from-before-todays-open-before-it"),
        pytest.param((29, 14, 30), (29, 20), False, id="from-the-moment-of-the-open"),
        # 01:00 UTC on the 29th is still the 28th in New York.
        pytest.param((29, 1), (29, 15), True, id="the-day-is-new-yorks"),
    ],
)
def test_a_quote_from_before_the_last_opening_is_marked(quoted, asked, old) -> None:
    given = Quote(
        available_at=datetime(2026, 12, *quoted, tzinfo=UTC), bid_price=Decimal(1), ask_price=2
    )
    found = notes(given, datetime(2026, 12, *asked, tzinfo=UTC))
    assert [note.startswith("old: ") for note in found] == ([True] if old else [])


# Twice


def test_the_same_quote_is_stored_once(ask, session_factory) -> None:
    given = {"ORCL": quote(bp=0)}
    first, second = ask(given)["ORCL"], ask(given)["ORCL"]
    assert first.quote.id == second.quote.id
    assert len(rows(session_factory)) == 1
    ask({"ORCL": {**given["ORCL"], "ap": 10.75}})
    assert len(rows(session_factory)) == 2


def test_the_fetch_time_is_the_answers_own(web, settings, session_factory) -> None:
    web.reply({"quotes": {"ORCL": quote()}})
    answer = DataClient(settings, session_factory).get("/x")
    earlier = Answer(answer.data, answer.fetched_at - timedelta(hours=3), answer.fetch_id)
    store_quotes(["ORCL"], earlier, session_factory)
    [row] = rows(session_factory)
    assert row.fetched_at == earlier.fetched_at


def test_share_classes_are_written_differently_at_alpaca(ask, web, session_factory) -> None:
    assert ask({"BRK.B": quote()}, "BRK-B")["BRK-B"].quote.ticker == "BRK-B"
    assert web.calls[0]["params"]["symbols"] == "BRK.B"


def test_the_command_prints_what_was_stored(web, settings, session_factory, capsys) -> None:
    web.reply({"quotes": {"ORCL": quote()}})
    assert main(["quotes", "ORCL", "NONE"], settings, session_factory) == 1
    printed = capsys.readouterr().out
    assert "ORCL IEX: buying 10.25" in printed and "NONE missing" in printed
    assert "TEST-SECRET" not in printed
