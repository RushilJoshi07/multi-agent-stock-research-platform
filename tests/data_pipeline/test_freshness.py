"""Which S&P 500 members have no price for the last completed session."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy.orm import Session

from data_pipeline.db.models import PriceBar, UniverseSnapshot
from data_pipeline.freshness import NoUniverse, stale_members

THROUGH = date(2026, 12, 24)
OLDER = datetime(2026, 9, 8, 22, 30, tzinfo=UTC)
NEWER = datetime(2026, 12, 28, 22, 30, tzinfo=UTC)


def member(ticker: str, at: datetime) -> UniverseSnapshot:
    return UniverseSnapshot(snapshot_at=at, ticker=ticker, security_name=ticker)


def bar(ticker: str, day: date) -> PriceBar:
    prices = {f"{kind}_{p}": 1 for kind in ("raw", "adj") for p in ("open", "high", "low", "close")}
    return PriceBar(ticker=ticker, date=day, raw_volume=1, adj_volume=1, fetched_at=NEWER, **prices)


def test_reports_stale_and_missing_members_with_their_latest_date(db_session: Session) -> None:
    db_session.add_all([member(t, NEWER) for t in ("FRESH", "STALE", "EMPTY")])
    db_session.add_all(
        [bar("FRESH", date(2026, 12, 23)), bar("FRESH", THROUGH), bar("STALE", date(2026, 12, 23))]
    )
    assert stale_members(db_session, THROUGH) == {"EMPTY": None, "STALE": date(2026, 12, 23)}


def test_all_fresh_is_empty(db_session: Session) -> None:
    db_session.add_all([member("FRESH", NEWER), bar("FRESH", THROUGH)])
    assert stale_members(db_session, THROUGH) == {}


def test_only_the_newest_snapshot_counts(db_session: Session) -> None:
    """A company that has left the index, or was never in it, is not a member."""
    db_session.add_all([member("LEFT", OLDER), member("STAYED", OLDER), member("STAYED", NEWER)])
    db_session.add_all([bar("STAYED", THROUGH), bar("SPY", date(2026, 8, 17))])
    assert stale_members(db_session, THROUGH) == {}


def test_a_bar_newer_than_the_session_does_not_hide_a_missing_one(db_session: Session) -> None:
    db_session.add_all([member("GAP", NEWER), bar("GAP", date(2026, 12, 23))])
    db_session.add(bar("GAP", date(2026, 12, 28)))
    assert stale_members(db_session, THROUGH) == {"GAP": date(2026, 12, 28)}


def test_no_snapshot_is_an_error_not_a_pass(db_session: Session) -> None:
    with pytest.raises(NoUniverse):
        stale_members(db_session, THROUGH)
