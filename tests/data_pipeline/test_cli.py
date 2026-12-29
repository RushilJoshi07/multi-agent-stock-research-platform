"""The command line: what it prints and its exit code. A scheduler sees only those two."""

from datetime import date, datetime

import pytest
from fake_yahoo import FakeYahoo
from sqlalchemy.orm import Session, sessionmaker

from data_pipeline import cli
from data_pipeline.ingest.upsert import upsert_metadata

Sessions = sessionmaker[Session]


@pytest.fixture
def tracked(session_factory: Sessions, yahoo: FakeYahoo, week: list[date]) -> Sessions:
    """GOOD works. DEAD1 and DEAD2 are tracked but Yahoo has nothing for them."""
    with session_factory.begin() as session:
        for ticker in ("GOOD", "DEAD1", "DEAD2"):
            upsert_metadata(session, ticker, {})
    yahoo.add("GOOD", week)
    return session_factory


@pytest.mark.parametrize("command", ["ingest", "refetch", "check-actions"])
def test_every_failed_ticker_is_printed_and_the_exit_code_says_so(
    tracked: Sessions, monday_evening: datetime, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    code = cli.main([command], now=monday_evening, session_factory=tracked)
    output = capsys.readouterr().out
    assert code == 1
    assert "2 failed" in output
    assert "DEAD1" in output
    assert "DEAD2" in output


@pytest.mark.parametrize("command", ["ingest", "refetch", "check-actions"])
def test_a_clean_run_exits_zero(
    session_factory: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    command: str,
) -> None:
    with session_factory.begin() as session:
        upsert_metadata(session, "GOOD", {})
    yahoo.add("GOOD", week)
    assert cli.main([command], now=monday_evening, session_factory=session_factory) == 0


def test_missing_bars_are_printed_with_their_dates_and_fail_the_command(
    session_factory: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with session_factory.begin() as session:
        upsert_metadata(session, "GAP", {})
    yahoo.add("GAP", week)
    yahoo.blank("GAP", week[2])
    assert cli.main(["ingest"], now=monday_evening, session_factory=session_factory) == 1
    assert "GAP: 2026-11-12" in capsys.readouterr().out


def test_nothing_tracked_is_an_error_not_an_empty_success(
    session_factory: Sessions, monday_evening: datetime, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["ingest"], now=monday_evening, session_factory=session_factory) == 1
    assert "No tickers" in capsys.readouterr().out


def test_an_unknown_command_is_refused(session_factory: Sessions) -> None:
    with pytest.raises(SystemExit) as stop:
        cli.main(["ingets"], session_factory=session_factory)
    assert stop.value.code == 2
