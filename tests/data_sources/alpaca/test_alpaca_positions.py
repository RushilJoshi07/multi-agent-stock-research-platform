"""Positions: "owns nothing" and "no answer" are never the same.

Only the empty list was seen in a real answer. The shape of a position comes from Alpaca's public
documentation (Get All Open Positions). The numbers are made up.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from data_sources.alpaca.__main__ import main
from data_sources.alpaca.connection import PaperClient
from data_sources.alpaca.positions import fetch_positions, holdings, store_positions
from data_sources.as_of import BacktestReader, LiveReader
from data_sources.client import SourceUnavailable
from data_sources.models import PositionSnapshot, SourceFetch

READERS = pytest.mark.parametrize("reader", [LiveReader, BacktestReader])
SECOND, HOUR = timedelta(seconds=1), timedelta(hours=1)


def position(symbol: str = "ORCL", **changes) -> dict:
    return {
        "asset_id": "00000000-0000-0000-0000-000000000001",
        "symbol": symbol,
        "exchange": "NYSE",
        "asset_class": "us_equity",
        "asset_marginable": True,
        "avg_entry_price": "10.5",
        "qty": "3",
        "qty_available": "3",
        "side": "long",
        "market_value": "33.0",
        "cost_basis": "31.5",
        "unrealized_pl": "1.5",
        "unrealized_plpc": "0.0476",
        "unrealized_intraday_pl": "0",
        "unrealized_intraday_plpc": "0",
        "current_price": "11.0",
        "lastday_price": "11.0",
        "change_today": "0",
        **changes,
    }


@pytest.fixture
def client(settings, session_factory) -> PaperClient:
    return PaperClient(settings, session_factory)


@pytest.fixture
def fetch(web, client, session_factory):
    """Give Alpaca's answer, fetch it, and return when it was fetched and last stored."""

    def fetch(reply):
        web.reply(reply)
        try:
            fetch_positions(session_factory, client)
        except SourceUnavailable:
            pass
        with session_factory() as session:
            last = session.scalar(select(SourceFetch).order_by(SourceFetch.id.desc()).limit(1))
            stored = session.scalars(
                select(PositionSnapshot.stored_at).where(PositionSnapshot.fetch_id == last.id)
            ).all()
            return max([last.fetched_at, *stored])

    return fetch


def owned(session_factory, at, reader=LiveReader, max_age=HOUR) -> dict | str:
    with session_factory() as session:
        try:
            found = holdings(reader(session, at), max_age=max_age)
        except SourceUnavailable:
            return "no answer"
        return {row.ticker: row.quantity for row in found.positions}


def test_positions_are_stored_with_their_source(fetch, web, session_factory) -> None:
    fetch([position(), position("BRK.B", qty="0.5", market_value=None)])
    [call] = web.calls
    assert (call["method"], call["url"]) == ("GET", "https://paper-api.alpaca.markets/v2/positions")
    with session_factory() as session:
        [first, second] = session.scalars(select(PositionSnapshot).order_by(PositionSnapshot.id))
        source = session.get(SourceFetch, first.fetch_id)
    assert (first.ticker, first.quantity, float(first.average_entry_price)) == ("ORCL", 3, 10.5)
    assert (first.available_at, first.fetched_at) == (source.fetched_at, source.fetched_at)
    assert (second.ticker, float(second.quantity), second.market_value) == ("BRK-B", 0.5, None)


@READERS
def test_the_last_answer_before_the_moment_decides(fetch, session_factory, sleeps, reader) -> None:
    first = fetch([position()])
    nothing = fetch([])
    broken = fetch((503, {}))
    again = fetch([position("JPM")])

    def at(moment) -> dict | str:
        return owned(session_factory, moment, reader)

    assert at(first - timedelta(hours=1)) == "no answer"
    assert at(first) == {"ORCL": 3}
    assert at(nothing) == {}
    # A failed question says nothing about the account, so the answer before it still stands. Its
    # time is in Holdings.fetched_at.
    assert at(broken) == {}
    assert at(again) == {"JPM": 3}


def test_an_answer_whose_rows_are_not_there_yet_is_no_answer(fetch, session_factory) -> None:
    """Between the answer and the storing. Read as "owns nothing", it would lead to a purchase."""
    fetch([])
    moment = fetch([position(), position("JPM")])
    with session_factory.begin() as session:
        late = moment + 5 * SECOND
        session.execute(update(PositionSnapshot).values(stored_at=late))
    assert owned(session_factory, moment) == "no answer"
    assert owned(session_factory, late) == {"ORCL": 3, "JPM": 3}


def test_half_of_an_answer_is_no_answer(fetch, session_factory) -> None:
    moment = fetch([position(), position("JPM")])
    with session_factory.begin() as session:
        late = moment + 5 * SECOND
        session.execute(
            update(PositionSnapshot).where(PositionSnapshot.ticker == "JPM").values(stored_at=late)
        )
    assert owned(session_factory, moment) == "no answer"
    assert owned(session_factory, late) == {"ORCL": 3, "JPM": 3}


@pytest.mark.parametrize(
    "data",
    [
        pytest.param({}, id="an-empty-object"),
        pytest.param(None, id="null"),
        pytest.param({"message": "sorry"}, id="a-message"),
        pytest.param([position(), {"symbol": "JPM"}], id="one-unreadable"),
        pytest.param([position(qty="many")], id="no-number"),
        pytest.param([position(side="both")], id="unknown-side"),
        pytest.param([position(symbol="ORCL261218C00100000")], id="an-option"),
        pytest.param([position(), position()], id="twice"),
    ],
)
def test_an_unreadable_answer_is_no_answer_and_stores_nothing(
    fetch, web, client, session_factory, data
) -> None:
    before = fetch([position("SKYD")])
    after = fetch(data)
    assert owned(session_factory, before) == {"SKYD": 3}
    assert owned(session_factory, after) == "no answer"
    with pytest.raises(SourceUnavailable):
        fetch_positions(session_factory, client)


@pytest.mark.parametrize("quantity", ["3", "-3"])
def test_a_short_position_is_below_zero(fetch, session_factory, quantity) -> None:
    moment = fetch([position(side="short", qty=quantity)])
    assert owned(session_factory, moment) == {"ORCL": -3}


@READERS
def test_an_answer_says_how_old_it_is_and_expires(fetch, session_factory, reader) -> None:
    fetch([position()])
    with session_factory() as session:
        fetched_at = session.scalar(select(SourceFetch.fetched_at))
        at = fetched_at + 10 * SECOND
        found = holdings(reader(session, at), max_age=10 * SECOND)
        assert (found.fetched_at, found.age, found.notes) == (fetched_at, 10 * SECOND, ())
        with pytest.raises(SourceUnavailable, match="older"):
            holdings(reader(session, at), max_age=9 * SECOND)


def test_nothing_owned_expires_too(fetch, session_factory) -> None:
    moment = fetch([])
    assert owned(session_factory, moment + HOUR, max_age=2 * HOUR) == {}
    assert owned(session_factory, moment + HOUR + SECOND) == "no answer"


def test_the_caller_has_to_say_how_old_is_too_old(session_factory) -> None:
    with session_factory() as session, pytest.raises(TypeError, match="max_age"):
        holdings(LiveReader(session, datetime.now(UTC)))


def test_a_later_question_that_failed_is_mentioned(fetch, session_factory, sleeps) -> None:
    before = fetch([position()])
    failed = fetch((503, {}))
    with session_factory() as session:
        assert holdings(LiveReader(session, before), max_age=HOUR).notes == ()
        [note] = holdings(LiveReader(session, failed), max_age=HOUR).notes
    assert "HTTP 503" in note
    after = fetch([position()])
    with session_factory() as session:
        assert holdings(LiveReader(session, after), max_age=HOUR).notes == ()


def test_the_same_answer_stored_twice_adds_nothing(web, client, session_factory) -> None:
    web.reply([position()])
    answer = client.get("/v2/positions")
    assert [store_positions(answer, session_factory) for _ in range(2)] == [1, 1]
    with session_factory() as session:
        assert len(session.scalars(select(PositionSnapshot)).all()) == 1


def test_the_command_tells_nothing_owned_from_no_answer(
    web, settings, session_factory, sleeps, capsys
) -> None:
    web.reply([])
    assert main(["positions"], settings, session_factory) == 0
    assert "0 positions" in capsys.readouterr().out
    web.reply((503, {}))
    assert main(["positions"], settings, session_factory) == 1
    assert "unavailable" in capsys.readouterr().out
