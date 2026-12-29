"""check_corporate_actions over several tickers: which had something new, and which failed."""

from datetime import date, datetime
from decimal import Decimal

from fake_yahoo import FakeYahoo
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from data_pipeline.db.models import CorporateActionLog, PriceBar
from data_pipeline.ingest.runner import check_corporate_actions, ingest_daily

Sessions = sessionmaker[Session]


def logged(session_factory: Sessions) -> list[tuple[str, str, date]]:
    with session_factory() as session:
        rows = session.scalars(select(CorporateActionLog).order_by(CorporateActionLog.id))
        return [(row.ticker, row.action_type, row.action_date) for row in rows]


def adjusted_closes(session_factory: Sessions, ticker: str) -> set[Decimal]:
    with session_factory() as session:
        return set(session.scalars(select(PriceBar.adj_close).where(PriceBar.ticker == ticker)))


def test_says_which_tickers_had_new_actions_and_which_failed(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    for ticker in ("SPLIT", "QUIET", "DOWN"):
        yahoo.add(ticker, week, close=400.0)
    ingest_daily(["SPLIT", "QUIET", "DOWN"], monday_evening, session_factory)
    yahoo.add_action("SPLIT", week[3], "Stock Splits", 4.0)
    yahoo.adjustment["SPLIT"] = 0.25
    yahoo.errors["DOWN"] = [ConnectionError("reset by peer")] * 10

    summary = check_corporate_actions(["DOWN", "SPLIT", "QUIET"], monday_evening, session_factory)

    assert summary.new_actions == {"SPLIT": 1}
    assert list(summary.failed) == ["DOWN"]
    assert "reset by peer" in summary.failed["DOWN"]
    assert logged(session_factory) == [("SPLIT", "split", week[3])]
    assert adjusted_closes(session_factory, "SPLIT") == {Decimal(100)}

    again = check_corporate_actions(["SPLIT", "QUIET"], monday_evening, session_factory)
    assert (again.new_actions, again.failed) == ({}, {})


def test_an_action_is_not_logged_unless_every_stored_price_was_readjusted(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    """Once logged, an action is never looked at again. Logging it without the new prices would
    leave the old adjustment in place for good."""
    yahoo.add("SPLIT", week, close=400.0)
    ingest_daily(["SPLIT"], monday_evening, session_factory)
    yahoo.add_action("SPLIT", week[3], "Stock Splits", 4.0)
    yahoo.adjustment["SPLIT"] = 0.25
    yahoo.blank("SPLIT", week[1])

    summary = check_corporate_actions(["SPLIT"], monday_evening, session_factory)

    assert week[1].isoformat() in summary.failed["SPLIT"]
    assert logged(session_factory) == []
    assert adjusted_closes(session_factory, "SPLIT") == {Decimal(400)}
