"""The nightly job end to end, on the test database with a stand-in for Yahoo."""

import plistlib
import subprocess
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from fake_yahoo import FakeYahoo
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from data_pipeline import cli
from data_pipeline.db.models import PriceBar, UniverseSnapshot
from data_pipeline.ingest.upsert import upsert_metadata
from data_pipeline.nightly import run_nightly

ROOT = Path(__file__).resolve().parents[2]
Sessions = sessionmaker[Session]
TICKERS = ("AAA", "BBB", "SPY")


@pytest.fixture
def tracked(session_factory: Sessions, monday_evening: datetime) -> Sessions:
    """AAA and BBB are S&P 500 members; SPY is tracked but isn't one."""
    with session_factory.begin() as session:
        for ticker in TICKERS:
            upsert_metadata(session, ticker, {})
        for ticker in ("AAA", "BBB"):
            session.add(
                UniverseSnapshot(snapshot_at=monday_evening, ticker=ticker, security_name=ticker)
            )
    return session_factory


def newest_dates(session_factory: Sessions) -> dict[str, date]:
    query = select(PriceBar.ticker, func.max(PriceBar.date)).group_by(PriceBar.ticker)
    with session_factory() as session:
        return dict(session.execute(query).tuples().all())


def adjusted_closes(session_factory: Sessions, ticker: str) -> set[float]:
    query = select(PriceBar.adj_close).where(PriceBar.ticker == ticker)
    with session_factory() as session:
        return {float(value) for value in session.scalars(query)}


def test_brings_every_ticker_up_to_the_last_session(
    tracked: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    for ticker in TICKERS:
        yahoo.add(ticker, week)
    summary = run_nightly(monday_evening, tracked)
    assert summary.ok
    assert newest_dates(tracked) == dict.fromkeys(TICKERS, week[-1])


def test_a_second_run_the_same_evening_stores_nothing_new(
    tracked: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    for ticker in TICKERS:
        yahoo.add(ticker, week)
    run_nightly(monday_evening, tracked)
    summary = run_nightly(monday_evening + timedelta(hours=1), tracked)
    assert summary.ok
    assert summary.ingest.rows_written == dict.fromkeys(TICKERS, 0)


def test_a_failed_actions_check_is_not_ok_and_the_next_run_repairs_the_prices(
    tracked: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    """Every price has arrived, so only the actions check can notice the old days need rewriting."""
    for ticker in TICKERS:
        yahoo.add(ticker, week[:-1])
    run_nightly(monday_evening - timedelta(days=3), tracked)
    for ticker in TICKERS:
        yahoo.add(ticker, week[-1:])
    yahoo.add_action("AAA", week[-1], "Dividends", 1.0)
    yahoo.adjustment["AAA"] = 0.99
    # Yahoo has lost one stored day, so AAA's history can't be rewritten tonight.
    complete = yahoo.tables["AAA"].copy()
    yahoo.blank("AAA", week[0])
    first = run_nightly(monday_evening, tracked)
    assert (list(first.actions.failed), first.ingest.failed, first.stale) == (["AAA"], {}, {})
    assert not first.ok
    assert adjusted_closes(tracked, "AAA") == {100.0, 99.0}

    yahoo.tables["AAA"] = complete
    assert run_nightly(monday_evening + timedelta(hours=1), tracked).ok
    assert adjusted_closes(tracked, "AAA") == {99.0}


def test_a_missed_friday_is_made_up_on_saturday(
    tracked: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    """Saturday is not a trading day, but Friday's prices are still missing."""
    thursday, saturday = monday_evening - timedelta(days=4), monday_evening - timedelta(days=2)
    for ticker in TICKERS:
        yahoo.add(ticker, week)
    run_nightly(thursday, tracked)
    assert set(newest_dates(tracked).values()) == {date(2026, 11, 12)}
    assert run_nightly(saturday, tracked).ok
    assert set(newest_dates(tracked).values()) == {date(2026, 11, 13)}


def test_the_morning_run_stores_a_price_that_was_refused_the_evening_before(
    tracked: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    """AAA opens below the day's low, which can't be real. By the next morning Yahoo has put it
    right. Monday 23:30 fails and names it, Tuesday 07:30 is a good run for the same session."""
    for ticker in TICKERS:
        yahoo.add(ticker, week)
    yahoo.tables["AAA"].loc[str(week[-1]), "Open"] = 99.0
    evening = run_nightly(monday_evening + timedelta(hours=4, minutes=30), tracked)
    assert (evening.ok, list(evening.ingest.failed), list(evening.stale)) == (
        False,
        ["AAA"],
        ["AAA"],
    )
    yahoo.tables["AAA"].loc[str(week[-1]), "Open"] = 100.0
    morning = run_nightly(monday_evening + timedelta(hours=12, minutes=30), tracked)
    assert (morning.ok, morning.last_session) == (True, week[-1])
    assert set(newest_dates(tracked).values()) == {week[-1]}


def test_a_new_dividend_is_handled_the_same_night(
    tracked: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    for ticker in TICKERS:
        yahoo.add(ticker, week[:-1])
    run_nightly(monday_evening - timedelta(days=3), tracked)
    for ticker in TICKERS:
        yahoo.add(ticker, week[-1:])
    yahoo.add_action("AAA", week[-1], "Dividends", 1.0)
    yahoo.adjustment["AAA"] = 0.99
    summary = run_nightly(monday_evening, tracked)
    assert summary.actions.new_actions == {"AAA": 1}
    assert adjusted_closes(tracked, "AAA") == {99.0}


def test_a_failure_is_not_ok_and_names_the_stale_member(
    tracked: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for ticker in ("AAA", "SPY"):
        yahoo.add(ticker, week)
    assert cli.main(["nightly"], now=monday_evening, session_factory=tracked) == 1
    assert "BBB: no prices at all" in capsys.readouterr().out
    assert newest_dates(tracked)["AAA"] == week[-1]


def test_the_command_exits_zero_when_all_is_well(
    tracked: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for ticker in TICKERS:
        yahoo.add(ticker, week)
    assert cli.main(["nightly"], now=monday_evening, session_factory=tracked) == 0
    output = capsys.readouterr().out
    assert output.startswith("Nightly job, 2026-11-17T00:00:00+00:00")
    assert "3 updated" in output


def test_a_run_that_crashes_has_already_logged_its_start_time(
    session_factory: Sessions,
    yahoo: FakeYahoo,
    monday_evening: datetime,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(RuntimeError, match="No tickers are tracked"):
        cli.main(["nightly"], now=monday_evening, session_factory=session_factory)
    assert "Nightly job, 2026-11-17T00:00:00+00:00" in capsys.readouterr().out


def test_no_tracked_tickers_is_an_error_not_a_quiet_success(
    session_factory: Sessions, yahoo: FakeYahoo, monday_evening: datetime
) -> None:
    with pytest.raises(RuntimeError, match="No tickers are tracked"):
        run_nightly(monday_evening, session_factory)


def test_the_launchd_job_runs_make_nightly_late_and_again_the_next_morning() -> None:
    """`make nightly-plist` prints the file that `make nightly-install` would install. Monday to
    Friday at 23:30, and the morning after each of them at 07:30."""
    printed = subprocess.run(
        ["make", "-s", "nightly-plist"], cwd=ROOT, capture_output=True, check=True
    ).stdout
    assert b"@" not in printed, "a placeholder was not filled in"
    job = plistlib.loads(printed)
    assert job["ProgramArguments"] == [
        *("/usr/bin/caffeinate", "-i"),
        *("/usr/bin/make", "-C", str(ROOT), "nightly"),
    ]
    assert [(t["Weekday"], t["Hour"], t["Minute"]) for t in job["StartCalendarInterval"]] == [
        *((day, 23, 30) for day in range(1, 6)),
        *((day, 7, 30) for day in range(2, 7)),
    ]
    assert job["StandardOutPath"].startswith(str(Path.home()))
    assert not job.get("RunAtLoad"), "installing it must not start a download"
