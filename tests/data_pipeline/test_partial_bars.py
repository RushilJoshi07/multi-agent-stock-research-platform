"""A session's bar is only stored once the session is complete.

On Tuesday 2026-11-17 at 14:00 in New York the market is open. Yahoo already has a bar for Tuesday,
but its "close" is just the latest trade. The last completed session is Monday.
"""

from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from fake_yahoo import FakeYahoo
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from data_pipeline.db.models import CorporateActionLog, PriceBar
from data_pipeline.ingest.runner import check_corporate_actions, full_refetch, ingest_daily

Sessions = sessionmaker[Session]

TUESDAY = date(2026, 11, 17)
MARKET_OPEN = datetime(2026, 11, 17, 14, 0, tzinfo=ZoneInfo("America/New_York"))
TUESDAY_EVENING = datetime(2026, 11, 17, 18, 0, tzinfo=ZoneInfo("America/New_York"))


def closes(session_factory: Sessions) -> dict[date, Decimal]:
    with session_factory() as session:
        rows = session.execute(select(PriceBar.date, PriceBar.raw_close).order_by(PriceBar.date))
        return {day: close for day, close in rows}


@pytest.fixture
def stored_to_friday(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date]
) -> tuple[Sessions, FakeYahoo]:
    """AAA has prices up to Friday. Yahoo has Monday too, Tuesday's unfinished bar, and a dividend
    that makes check-actions fetch the prices again."""
    friday_evening = datetime(2026, 11, 13, 19, 0, tzinfo=ZoneInfo("America/New_York"))
    yahoo.add("AAA", week[:-1])
    ingest_daily(["AAA"], friday_evening, session_factory)
    yahoo.add("AAA", week[-1:])
    yahoo.add("AAA", [TUESDAY], close=90.0)
    yahoo.add_action("AAA", week[0], "Dividends", 0.25)
    yahoo.price_calls.clear()
    return session_factory, yahoo


@pytest.mark.parametrize("ignores_end", [False, True], ids=["yahoo-obeys", "yahoo-sends-more"])
@pytest.mark.parametrize("command", [ingest_daily, full_refetch, check_corporate_actions])
def test_no_path_asks_for_or_stores_the_unfinished_session(
    stored_to_friday: tuple[Sessions, FakeYahoo],
    week: list[date],
    command: Callable,
    ignores_end: bool,
) -> None:
    session_factory, yahoo = stored_to_friday
    yahoo.ignores_end = ignores_end

    summary = command(["AAA"], MARKET_OPEN, session_factory)

    assert summary.failed == {}
    # yfinance's `end` is exclusive, so asking up to Tuesday means Monday is the last day.
    assert yahoo.price_calls
    assert {call["end"] for call in yahoo.price_calls} == {TUESDAY}
    # check-actions rewrites stored days only, so it doesn't add Monday either.
    expected = week[:-1] if command is check_corporate_actions else week
    assert list(closes(session_factory)) == expected


def test_the_final_price_is_stored_once_the_session_is_complete(
    stored_to_friday: tuple[Sessions, FakeYahoo], week: list[date]
) -> None:
    """A partial close stored at 14:00 would stay for good, because raw prices are never
    overwritten."""
    session_factory, yahoo = stored_to_friday
    ingest_daily(["AAA"], MARKET_OPEN, session_factory)
    yahoo.tables["AAA"].loc["2026-11-17", ["Open", "High", "Low", "Close"]] = 101.0

    ingest_daily(["AAA"], TUESDAY_EVENING, session_factory)

    assert closes(session_factory) == {**dict.fromkeys(week, 100), TUESDAY: 101}


@pytest.mark.parametrize("ignores_end", [False, True], ids=["yahoo-obeys", "yahoo-sends-more"])
def test_an_action_on_the_unfinished_session_waits_too(
    session_factory: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    ignores_end: bool,
) -> None:
    yahoo.add("AAA", week)
    ingest_daily(["AAA"], monday_evening, session_factory)
    yahoo.add("AAA", [TUESDAY])
    yahoo.add_action("AAA", TUESDAY, "Stock Splits", 4.0)
    yahoo.ignores_end = ignores_end

    assert check_corporate_actions(["AAA"], MARKET_OPEN, session_factory).new_actions == {}
    with session_factory() as session:
        assert session.scalars(select(CorporateActionLog)).all() == []

    later = check_corporate_actions(["AAA"], TUESDAY_EVENING, session_factory)
    assert later.new_actions == {"AAA": 1}


def test_nothing_is_fetched_while_the_only_new_session_is_unfinished(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    yahoo.add("AAA", week)
    ingest_daily(["AAA"], monday_evening, session_factory)
    yahoo.price_calls.clear()
    assert ingest_daily(["AAA"], MARKET_OPEN, session_factory).rows_written == {"AAA": 0}
    assert yahoo.price_calls == []
