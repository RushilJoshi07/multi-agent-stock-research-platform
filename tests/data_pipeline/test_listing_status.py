"""Stocks that stopped trading: a person marks them, with a source, and the job leaves them out."""

from datetime import date, datetime, timedelta

import pytest
from fake_yahoo import FakeYahoo
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from data_pipeline import cli
from data_pipeline.db.models import PriceBar, TickerMetadata, UniverseSnapshot
from data_pipeline.freshness import stale_members
from data_pipeline.ingest.runner import ingest_daily
from data_pipeline.ingest.upsert import upsert_metadata
from data_pipeline.universe import all_tickers, one_ticker_per_company

Sessions = sessionmaker[Session]
SOURCE = "https://www.sec.gov/example"


@pytest.fixture
def tracked(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> Sessions:
    """GOOD trades. DEAD's last day was Thursday. OLDN became NEWN on Friday; Yahoo has moved the
    whole history to the new name."""
    yahoo.add("DEAD", week[:3])
    yahoo.add("OLDN", week[:3])
    ingest_daily(["DEAD", "OLDN"], monday_evening - timedelta(days=4), session_factory)
    for ticker in ("GOOD", "NEWN"):
        yahoo.add(ticker, week)
    with session_factory.begin() as session:
        for ticker in ("GOOD", "NEWN"):
            upsert_metadata(session, ticker, {})
        for ticker in ("GOOD", "NEWN", "DEAD"):
            session.add(
                UniverseSnapshot(snapshot_at=monday_evening, ticker=ticker, security_name=ticker)
            )
    return session_factory


def mark(session_factory: Sessions, ticker: str, *extra: str, last_day: str = "2026-11-12") -> int:
    arguments = ["mark-stopped", ticker, "--last-day", last_day, "--reason", "bought by X"]
    return cli.main([*arguments, "--source", SOURCE, *extra], session_factory=session_factory)


def test_an_unmarked_dead_stock_still_makes_the_night_fail(
    tracked: Sessions, monday_evening: datetime, capsys: pytest.CaptureFixture[str]
) -> None:
    """A real two-day problem at Yahoo looks the same, so nothing is dropped on its own."""
    assert cli.main(["nightly"], now=monday_evening, session_factory=tracked) == 1
    assert "mark-stopped" in capsys.readouterr().out


def test_marked_stocks_are_skipped_and_do_not_fail_the_night(
    tracked: Sessions,
    yahoo: FakeYahoo,
    monday_evening: datetime,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert mark(tracked, "DEAD") == 0
    assert mark(tracked, "OLDN", "--successor", "NEWN", "--same-company") == 0
    yahoo.price_calls.clear()
    capsys.readouterr()

    assert cli.main(["nightly"], now=monday_evening, session_factory=tracked) == 0

    assert set(yahoo.tickers_asked()) == {"GOOD", "NEWN"}
    assert "DEAD: last traded 2026-11-12, bought by X" in capsys.readouterr().out


def test_everything_about_the_mark_is_stored(tracked: Sessions) -> None:
    mark(tracked, "OLDN", "--successor", "NEWN", "--same-company")
    with tracked() as session:
        row = session.get_one(TickerMetadata, "OLDN")
    assert (row.listing_status, row.last_trading_day) == ("renamed", date(2026, 11, 12))
    assert (row.status_reason, row.status_source, row.successor) == ("bought by X", SOURCE, "NEWN")


def test_a_renamed_company_counts_once(tracked: Sessions, monday_evening: datetime) -> None:
    """Both histories are stored. A study over all stocks must not count the company twice."""
    mark(tracked, "DEAD", "--successor", "GOOD")
    mark(tracked, "OLDN", "--successor", "NEWN", "--same-company")
    ingest_daily(["GOOD", "NEWN"], monday_evening, tracked)
    with tracked() as session:
        # DEAD was another company, bought by GOOD. Leaving it out would be survivorship bias.
        assert one_ticker_per_company(session) == ["DEAD", "GOOD", "NEWN"]
        assert all_tickers(session) == ["GOOD", "NEWN"]


def test_yahoo_still_quoting_a_stopped_stock_does_not_undo_the_mark(
    tracked: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    mark(tracked, "DEAD")
    yahoo.add("DEAD", week[3:])
    ingest_daily(["DEAD"], monday_evening, tracked)
    with tracked() as session:
        assert session.get_one(TickerMetadata, "DEAD").listing_status == "delisted"


def test_a_member_that_stopped_trading_is_not_stale_from_the_next_day_on(tracked: Sessions) -> None:
    with tracked() as session:
        assert "DEAD" in stale_members(session, date(2026, 11, 13))
    mark(tracked, "DEAD", last_day="2026-11-13")
    with tracked() as session:
        # On its last trading day a price was still due.
        assert "DEAD" in stale_members(session, date(2026, 11, 13))
        assert "DEAD" not in stale_members(session, date(2026, 11, 16))


@pytest.mark.parametrize(
    ("ticker", "extra", "last_day", "message"),
    [
        pytest.param("NOPE", (), "2026-11-12", "not tracked", id="unknown-ticker"),
        pytest.param("DEAD", (), "2026-11-14", "no trading", id="a-saturday"),
        # A stored price after the last trading day means one of the two is wrong.
        pytest.param("DEAD", (), "2026-11-11", "2026-11-12", id="stored-price-after-it"),
        pytest.param("DEAD", ("--successor", "NOPE"), "2026-11-12", "NOPE", id="unknown-successor"),
        pytest.param("DEAD", ("--same-company",), "2026-11-12", "successor", id="renamed-to-what"),
    ],
)
def test_a_mark_that_cannot_be_right_is_refused(
    tracked: Sessions,
    capsys: pytest.CaptureFixture[str],
    ticker: str,
    extra: tuple[str, ...],
    last_day: str,
    message: str,
) -> None:
    assert mark(tracked, ticker, *extra, last_day=last_day) == 1
    assert message in capsys.readouterr().out
    with tracked() as session:
        assert session.get_one(TickerMetadata, "DEAD").listing_status == "active"


def test_a_mark_without_a_web_source_is_refused(
    tracked: Sessions, capsys: pytest.CaptureFixture[str]
) -> None:
    arguments = ["mark-stopped", "DEAD", "--last-day", "2026-11-12", "--reason", "x"]
    assert cli.main([*arguments, "--source", "I heard"], session_factory=tracked) == 1
    assert "source" in capsys.readouterr().out


def test_a_mistaken_mark_can_be_taken_back(tracked: Sessions) -> None:
    mark(tracked, "DEAD")
    assert cli.main(["mark-active", "DEAD"], session_factory=tracked) == 0
    with tracked() as session:
        row = session.get_one(TickerMetadata, "DEAD")
        assert (row.listing_status, row.last_trading_day, row.status_source) == (None, None, None)
        assert "DEAD" in all_tickers(session)


def test_the_database_itself_refuses_a_stopped_stock_without_a_source(tracked: Sessions) -> None:
    with pytest.raises(IntegrityError), tracked.begin() as session:
        session.get_one(TickerMetadata, "DEAD").listing_status = "delisted"


def test_days_missing_before_the_end_are_named_when_marking_and_every_night(
    tracked: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """KVUE has 8 September and 30 October, and nothing in between. Marking it takes it off the list
    of stocks that are checked, so this is the last chance to say that days are missing."""
    with tracked.begin() as session:
        session.delete(session.get_one(PriceBar, ("DEAD", week[1])))
    assert mark(tracked, "DEAD") == 0
    assert "1 trading day missing: 2026-11-11" in capsys.readouterr().out
    cli.main(["nightly"], now=monday_evening, session_factory=tracked)
    assert "1 trading day missing: 2026-11-11" in capsys.readouterr().out


def test_a_stopped_stock_still_in_a_newer_member_list_is_a_warning(
    tracked: Sessions, monday_evening: datetime, capsys: pytest.CaptureFixture[str]
) -> None:
    """Either the mark is wrong, or another company has the ticker now."""
    mark(tracked, "DEAD")
    mark(tracked, "OLDN", "--successor", "NEWN", "--same-company")
    capsys.readouterr()
    assert cli.main(["nightly"], now=monday_evening, session_factory=tracked) == 0
    assert "WARNING: DEAD is marked as stopped" in capsys.readouterr().out


def test_a_doubtful_later_price_can_stay_but_is_named_every_night(
    tracked: Sessions, monday_evening: datetime, capsys: pytest.CaptureFixture[str]
) -> None:
    """AES has a price from after its last trading day. Marking it doesn't delete that."""
    assert mark(tracked, "DEAD", "--keep-later-prices", last_day="2026-11-11") == 0
    cli.main(["nightly"], now=monday_evening, session_factory=tracked)
    [_, nightly] = capsys.readouterr().out.split("Nightly job", 1)
    assert "DOUBTFUL price stored after its last trading day: 2026-11-12" in nightly
    with tracked() as session:
        assert session.get(PriceBar, ("DEAD", date(2026, 11, 12))) is not None
