"""Rewriting the adjusted prices of days already stored, by check-actions and by refetch."""

from collections.abc import Callable, Iterable
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from fake_yahoo import FakeYahoo
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from data_pipeline.db.models import CorporateActionLog, PriceBar
from data_pipeline.ingest.runner import check_corporate_actions, full_refetch, ingest_daily

Sessions = sessionmaker[Session]
BOTH = pytest.mark.parametrize("command", [check_corporate_actions, full_refetch])


def stored(session_factory: Sessions, ticker: str = "AAA") -> dict[date, PriceBar]:
    with session_factory() as session:
        bars = session.scalars(select(PriceBar).where(PriceBar.ticker == ticker))
        return {bar.date: bar for bar in bars}


def logged_dates(session_factory: Sessions) -> list[date]:
    with session_factory() as session:
        return list(session.scalars(select(CorporateActionLog.action_date)))


@pytest.fixture
def before_split(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> Sessions:
    """Five stored days at 400 with 1,000 shares traded."""
    yahoo.add("AAA", week, close=400.0)
    ingest_daily(["AAA"], monday_evening, session_factory)
    return session_factory


def split_4_for_1(yahoo: FakeYahoo, day: date) -> None:
    """Yahoo's own answer after a split: its prices are divided by 4 and its volumes multiplied by
    4 for every earlier day, whether or not it was asked for adjusted prices."""
    table = yahoo.tables["AAA"]
    table[["Open", "High", "Low", "Close"]] /= 4
    table["Volume"] *= 4
    yahoo.add_action("AAA", day, "Stock Splits", 4.0)


# Volume


@BOTH
def test_a_stored_day_without_volume_does_not_block_the_rewrite(
    before_split: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    command: Callable,
) -> None:
    """The restored history has thousands of such days, for 24 tickers."""
    with before_split.begin() as session:
        no_volume = {"raw_volume": 0, "adj_volume": 0}
        session.execute(update(PriceBar).where(PriceBar.date == week[1]).values(no_volume))
    yahoo.blank("AAA", week[1], "Volume")
    split_4_for_1(yahoo, week[3])

    summary = command(["AAA"], monday_evening, before_split)

    assert summary.failed == {}
    assert summary.kept_volumes == {}
    if command is full_refetch:
        assert summary.missing_bars == {}, "a stored day is not missing"
    bars = stored(before_split)
    assert {bar.adj_close for bar in bars.values()} == {Decimal(100)}
    assert {bar.raw_close for bar in bars.values()} == {Decimal(400)}
    assert [bars[day].adj_volume for day in week] == [4000, 0, 4000, 4000, 4000]
    assert [bars[day].raw_volume for day in week] == [1000, 0, 1000, 1000, 1000]


@BOTH
def test_a_real_volume_is_kept_when_yahoo_no_longer_has_one(
    before_split: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    command: Callable,
) -> None:
    split_4_for_1(yahoo, week[3])
    yahoo.blank("AAA", week[1], "Volume")

    summary = command(["AAA"], monday_evening, before_split)

    assert summary.failed == {}
    assert summary.kept_volumes == {"AAA": [week[1]]}
    bars = stored(before_split)
    assert {bar.adj_close for bar in bars.values()} == {Decimal(100)}
    assert [bars[day].adj_volume for day in week] == [4000, 1000, 4000, 4000, 4000]


def test_a_refetch_still_refuses_a_new_day_without_volume(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    yahoo.add("AAA", week)
    yahoo.blank("AAA", week[1], "Volume")
    summary = full_refetch(["AAA"], monday_evening, session_factory)
    assert summary.missing_bars == {"AAA": [week[1]]}
    assert week[1] not in stored(session_factory)


# New days are ingest's job


def test_check_actions_never_adds_a_day(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    """If check-actions stored Monday, ingest would see Monday as the newest day and never ask for
    the day before it."""
    yahoo.add("AAA", week[:3])
    ingest_daily(["AAA"], monday_evening - timedelta(days=4), session_factory)
    yahoo.add("AAA", week[3:])
    yahoo.blank("AAA", week[3])
    yahoo.add_action("AAA", week[1], "Dividends", 0.25)

    summary = check_corporate_actions(["AAA"], monday_evening, session_factory)

    assert summary.new_actions == {"AAA": 1}
    assert sorted(stored(session_factory)) == week[:3]
    assert ingest_daily(["AAA"], monday_evening, session_factory).missing_bars == {"AAA": [week[3]]}


# Database use


@pytest.mark.parametrize("command", [ingest_daily, full_refetch, check_corporate_actions])
def test_no_database_connection_is_held_while_waiting_for_yahoo(
    before_split: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    command: Callable,
) -> None:
    """One request can take 7 minutes with its retries. An open transaction would block others."""
    pool = before_split.kw["bind"].pool
    in_use: list[int] = []
    yahoo.on_request = lambda: in_use.append(pool.checkedout())
    yahoo.add("AAA", [date(2026, 11, 17)])
    yahoo.add_action("AAA", week[1], "Dividends", 0.25)

    command(["AAA"], monday_evening + timedelta(days=1), before_split)

    assert in_use
    assert set(in_use) == {0}


def test_days_stored_during_the_download_are_checked_too(
    before_split: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    """Another run stores Tuesday on the old scale while this one downloads up to Monday."""
    split_4_for_1(yahoo, week[3])
    tuesday = date(2026, 11, 17)

    def store_tuesday() -> None:
        yahoo.on_request = lambda: None
        with before_split.begin() as session:
            monday = session.get_one(PriceBar, ("AAA", week[-1]))
            values = {c.name: getattr(monday, c.name) for c in PriceBar.__table__.columns}
            session.add(PriceBar(**{**values, "date": tuesday}))

    yahoo.on_request = store_tuesday
    summary = check_corporate_actions(["AAA"], monday_evening, before_split)

    assert tuesday.isoformat() in summary.failed["AAA"]
    assert logged_dates(before_split) == []
    assert {bar.adj_close for bar in stored(before_split).values()} == {Decimal(400)}


def test_prices_first_stored_during_the_check_make_it_start_over(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    """Another run stores the first prices after this one saw none. Logging the action now would
    skip the check that those prices include it."""
    yahoo.add("AAA", week)
    yahoo.add_action("AAA", week[3], "Dividends", 0.25)

    class OtherRunFirst:
        """A session factory that lets the other run in just before the final write."""

        def __call__(self) -> Session:
            return session_factory()

        def begin(self):
            ingest_daily(["AAA"], monday_evening, session_factory)
            return session_factory.begin()

    summary = check_corporate_actions(["AAA"], monday_evening, OtherRunFirst())

    assert "run again" in summary.failed["AAA"]
    assert logged_dates(session_factory) == []


# A split Yahoo has listed but not yet applied


def set_closes(yahoo: FakeYahoo, closes: Iterable[float]) -> None:
    for name in ("Open", "High", "Low", "Close"):
        yahoo.tables["AAA"][name] = list(closes)


@pytest.mark.parametrize(
    ("ratio", "closes"),
    [
        pytest.param(4.0, [400, 404, 400, 101, 100], id="4-for-1"),
        pytest.param(1.5, [150, 151, 150, 101, 100], id="3-for-2"),
        pytest.param(0.1, [10, 10, 10, 98, 100], id="1-for-10"),
    ],
)
def test_a_split_not_yet_in_yahoos_prices_waits(
    before_split: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    ratio: float,
    closes: list[float],
) -> None:
    yahoo.add_action("AAA", week[3], "Stock Splits", ratio)
    set_closes(yahoo, closes)

    summary = check_corporate_actions(["AAA"], monday_evening, before_split)

    assert week[3].isoformat() in summary.failed["AAA"]
    assert "split" in summary.failed["AAA"]
    assert logged_dates(before_split) == []
    assert {bar.adj_close for bar in stored(before_split).values()} == {Decimal(400)}

    set_closes(yahoo, [100, 101, 100, 101, 100])
    assert check_corporate_actions(["AAA"], monday_evening, before_split).new_actions == {"AAA": 1}


@pytest.mark.parametrize(
    ("ratio", "closes"),
    [
        pytest.param(2.0, [100, 100, 100, 75, 75], id="a-25-percent-fall-on-the-day"),
        # A ratio this small can't be told from an ordinary day, so it is not checked.
        pytest.param(1.05, [100, 100, 100, 95, 95], id="small-stock-dividend"),
    ],
)
def test_an_applied_split_is_not_mistaken_for_a_missing_one(
    before_split: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    ratio: float,
    closes: list[float],
) -> None:
    yahoo.add_action("AAA", week[3], "Stock Splits", ratio)
    set_closes(yahoo, closes)
    summary = check_corporate_actions(["AAA"], monday_evening, before_split)
    assert (summary.new_actions, summary.failed) == ({"AAA": 1}, {})


def test_a_split_on_a_day_without_a_price_waits(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    """There is nothing to compare the earlier prices with."""
    yahoo.add("AAA", week[:-1])
    ingest_daily(["AAA"], monday_evening - timedelta(days=3), session_factory)
    yahoo.add("AAA", week[-1:])
    yahoo.add_action("AAA", week[-1], "Stock Splits", 4.0)
    yahoo.blank("AAA", week[-1])

    summary = check_corporate_actions(["AAA"], monday_evening, session_factory)

    assert "can't be checked" in summary.failed["AAA"]
    assert logged_dates(session_factory) == []


def test_a_split_older_than_the_stored_prices_is_only_logged(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    """Fathom stores prices from 2010, but Yahoo lists splits from long before."""
    yahoo.add("AAA", [date(2005, 2, 25), date(2005, 2, 28)])
    yahoo.add_action("AAA", date(2005, 2, 28), "Stock Splits", 2.0)
    yahoo.add("AAA", week)
    ingest_daily(["AAA"], monday_evening, session_factory)

    summary = check_corporate_actions(["AAA"], monday_evening, session_factory)

    assert (summary.new_actions, summary.failed) == ({"AAA": 1}, {})
    assert logged_dates(session_factory) == [date(2005, 2, 28)]
