"""The nightly re-download of days already stored: Yahoo keeps changing a day's numbers for hours
after the close, so the last few days are asked for again and the stored values corrected."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from fake_yahoo import FakeYahoo
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from data_pipeline import cli
from data_pipeline.db.models import CloseChange, IngestionRun, PriceBar, UniverseSnapshot
from data_pipeline.ingest.corrections import early_sessions
from data_pipeline.ingest.runner import ingest_daily
from data_pipeline.ingest.upsert import upsert_metadata
from data_pipeline.nightly import run_nightly

Sessions = sessionmaker[Session]
NEW_YORK = ZoneInfo("America/New_York")
# The five sessions before `week`.
WEEK_BEFORE = [date(2026, 11, day) for day in (3, 4, 5, 6, 9)]


def bars(session_factory: Sessions, ticker: str = "AAA") -> dict[date, PriceBar]:
    with session_factory() as session:
        rows = session.scalars(select(PriceBar).where(PriceBar.ticker == ticker))
        return {bar.date: bar for bar in rows}


def close_changes(session_factory: Sessions) -> list[tuple]:
    with session_factory() as session:
        rows = session.scalars(select(CloseChange).order_by(CloseChange.date, CloseChange.kind))
        return [(r.ticker, r.date, r.kind, r.old_close, r.new_close) for r in rows]


@pytest.fixture
def stored(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> Sessions:
    """AAA, an S&P 500 member, with ten stored days at 100."""
    with session_factory.begin() as session:
        upsert_metadata(session, "AAA", {})
        session.add(UniverseSnapshot(snapshot_at=monday_evening, ticker="AAA", security_name="AAA"))
    yahoo.add("AAA", [*WEEK_BEFORE, *week])
    ingest_daily(["AAA"], monday_evening, session_factory)
    return session_factory


def set_values(yahoo: FakeYahoo, day: date, **values: float) -> None:
    for name, value in values.items():
        yahoo.tables["AAA"].loc[day.isoformat(), name] = value


def test_the_nightly_job_corrects_raw_and_adjusted_values_of_the_last_five_sessions(
    stored: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    set_values(yahoo, week[0], High=102.0, Volume=1500.0)
    set_values(yahoo, week[1], High=102.0, Close=101.0)

    summary = run_nightly(monday_evening + timedelta(hours=1), stored)

    assert summary.ok
    after = bars(stored)
    assert (after[week[0]].raw_high, after[week[0]].adj_high) == (102, 102)
    assert (after[week[0]].raw_volume, after[week[0]].adj_volume) == (1500, 1500)
    assert (after[week[1]].raw_close, after[week[1]].adj_close) == (101, 101)
    # Raw and adjusted high and volume on one day, raw and adjusted high and close on the next.
    assert summary.ingest.values_changed == 8
    with stored() as session:
        assert session.get_one(IngestionRun, summary.ingest.run_id).values_changed == 8


def test_every_changed_close_is_logged_with_its_old_and_new_value(
    stored: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    capsys: pytest.CaptureFixture[str],
) -> None:
    set_values(yahoo, week[1], High=102.0, Close=101.0)
    assert cli.main(["nightly"], now=monday_evening, session_factory=stored) == 0
    assert close_changes(stored) == [
        ("AAA", week[1], "adj", Decimal(100), Decimal(101)),
        ("AAA", week[1], "raw", Decimal(100), Decimal(101)),
    ]
    output = capsys.readouterr().out
    assert "4 values changed" in output
    assert "AAA 2026-11-11: 100.000000 is now 101.000000" in output


def test_a_day_before_the_last_five_sessions_is_left_alone(
    stored: Sessions, yahoo: FakeYahoo, monday_evening: datetime
) -> None:
    set_values(yahoo, WEEK_BEFORE[-1], High=102.0, Close=101.0)
    summary = run_nightly(monday_evening, stored)
    assert summary.ingest.values_changed == 0
    assert bars(stored)[WEEK_BEFORE[-1]].raw_close == 100


def test_unchanged_values_count_as_zero_changes(stored: Sessions, monday_evening: datetime) -> None:
    summary = run_nightly(monday_evening, stored)
    assert (summary.ingest.values_changed, close_changes(stored)) == (0, [])


def test_rounding_in_yahoos_last_digits_is_not_counted_as_a_change(
    stored: Sessions, yahoo: FakeYahoo, monday_evening: datetime
) -> None:
    """Asked twice, Yahoo gives 86.302749 and 86.302756 for the same adjusted price."""
    yahoo.adjustment["AAA"] = 1.0000001
    summary = run_nightly(monday_evening, stored)
    assert (summary.ingest.values_changed, close_changes(stored)) == (0, [])


def test_one_cent_on_an_expensive_stock_is_a_change(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    with session_factory.begin() as session:
        session.add(UniverseSnapshot(snapshot_at=monday_evening, ticker="AAA", security_name="A"))
    yahoo.add("AAA", week, close=9000.0)
    ingest_daily(["AAA"], monday_evening, session_factory)
    set_values(yahoo, week[0], High=9000.01, Close=9000.01)
    assert run_nightly(monday_evening, session_factory).ingest.values_changed == 4


def test_the_newest_stored_day_is_corrected_even_after_a_long_pause(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    """The Mac was off for more than five sessions. The last evening before that was downloaded
    three hours after its close, and no later run has seen it."""
    with session_factory.begin() as session:
        session.add(UniverseSnapshot(snapshot_at=monday_evening, ticker="AAA", security_name="A"))
    yahoo.add("AAA", WEEK_BEFORE[:2])
    early = datetime(2026, 11, 4, 19, 0, tzinfo=NEW_YORK)
    ingest_daily(["AAA"], early, session_factory)
    yahoo.add("AAA", [*WEEK_BEFORE[2:], *week])
    set_values(yahoo, WEEK_BEFORE[1], High=102.0, Close=101.0)

    assert run_nightly(monday_evening, session_factory).ok

    after = bars(session_factory)
    assert after[WEEK_BEFORE[1]].raw_close == 101
    assert sorted(after) == [*WEEK_BEFORE, *week]


def test_a_day_yahoo_left_out_is_filled_in_when_it_appears_later(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    """Without the re-download, a day older than the newest stored one was never asked for again."""
    with session_factory.begin() as session:
        session.add(UniverseSnapshot(snapshot_at=monday_evening, ticker="AAA", security_name="A"))
    yahoo.add("AAA", week)
    complete = yahoo.tables["AAA"].copy()
    yahoo.blank("AAA", week[2])
    assert run_nightly(monday_evening, session_factory).ingest.missing_bars == {"AAA": [week[2]]}
    yahoo.tables["AAA"] = complete
    summary = run_nightly(monday_evening + timedelta(hours=1), session_factory)
    assert summary.ok
    assert summary.ingest.rows_written == {"AAA": 1}
    assert sorted(bars(session_factory)) == week


def test_a_stored_day_yahoo_no_longer_has_is_kept_and_named(
    stored: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    capsys: pytest.CaptureFixture[str],
) -> None:
    yahoo.blank("AAA", week[2])
    assert cli.main(["nightly"], now=monday_evening, session_factory=stored) == 0
    assert bars(stored)[week[2]].raw_close == 100
    assert "AAA: 2026-11-12" in capsys.readouterr().out


def test_after_a_split_there_is_still_only_one_change_of_scale(
    stored: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    """Yahoo divides every earlier price by 4. Corrected days are always the newest ones, so the raw
    prices change scale once, and no old-scale day is left between new-scale ones."""
    table = yahoo.tables["AAA"]
    table[["Open", "High", "Low", "Close"]] /= 4
    yahoo.add_action("AAA", week[3], "Stock Splits", 4.0)
    assert run_nightly(monday_evening, stored).ok
    after = bars(stored)
    raw = [after[day].raw_close for day in sorted(after)]
    assert raw == [100] * 5 + [25] * 5
    assert {bar.adj_close for bar in after.values()} == {Decimal(25)}


def adjusted(session_factory: Sessions) -> set[float]:
    return {float(bar.adj_close) for bar in bars(session_factory).values()}


def test_a_split_seen_the_morning_before_it_counts_is_applied_to_the_whole_history(
    stored: Sessions, yahoo: FakeYahoo, monday_evening: datetime
) -> None:
    """Tuesday 09:00, the day AAA splits. Monday is the last completed session, so the split itself
    isn't due yet, but Yahoo has already divided every price. Correcting only the last five days
    would show a fall of 75% that never happened."""
    yahoo.add("AAA", [date(2026, 11, 17)])
    yahoo.tables["AAA"][["Open", "High", "Low", "Close"]] /= 4
    yahoo.add_action("AAA", date(2026, 11, 17), "Stock Splits", 4.0)
    summary = run_nightly(monday_evening + timedelta(hours=14), stored)
    assert summary.ok
    assert summary.actions.new_actions == {}
    assert adjusted(stored) == {25.0}


def test_a_dividend_yahoo_applies_late_is_applied_to_the_whole_history(
    stored: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    """The first night the dividend is listed, but the prices don't include it yet. It is logged, so
    check-actions never looks at it again."""
    yahoo.add_action("AAA", week[-1], "Dividends", 1.0)
    assert run_nightly(monday_evening, stored).actions.new_actions == {"AAA": 1}
    yahoo.adjustment["AAA"] = 0.99
    assert run_nightly(monday_evening + timedelta(hours=1), stored).ok
    assert adjusted(stored) == {99.0}


def test_if_the_whole_history_cannot_be_rewritten_the_stock_is_named(
    stored: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    capsys: pytest.CaptureFixture[str],
) -> None:
    yahoo.blank("AAA", WEEK_BEFORE[0])
    yahoo.adjustment["AAA"] = 0.99
    assert cli.main(["nightly"], now=monday_evening, session_factory=stored) == 1
    assert adjusted(stored) == {100.0}, "no day may be corrected alone"
    output = capsys.readouterr().out
    assert "not corrected" in output and "2026-11-03" in output


def test_a_failed_rewrite_is_not_forgotten_when_the_five_days_have_moved_on(
    stored: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    """The dividend is logged before Yahoo's prices include it. When they do, one old day is
    missing, so the rewrite fails. Five sessions later no re-downloaded day shows the change."""
    yahoo.add_action("AAA", week[-1], "Dividends", 1.0)
    run_nightly(monday_evening, stored)
    before = yahoo.tables["AAA"].index < "2026-11-16"
    yahoo.tables["AAA"].loc[before, ["Open", "High", "Low", "Close"]] *= 0.99
    complete = yahoo.tables["AAA"].copy()
    yahoo.blank("AAA", WEEK_BEFORE[0])
    assert run_nightly(monday_evening, stored).ingest.not_corrected.keys() == {"AAA"}

    yahoo.tables["AAA"] = complete
    yahoo.add("AAA", [date(2026, 11, day) for day in (17, 18, 19, 20, 23)])
    week_later = monday_evening + timedelta(days=7)
    assert run_nightly(week_later, stored).ok
    closes = [float(bar.adj_close) for _, bar in sorted(bars(stored).items())]
    assert closes == [99.0] * 9 + [100.0] * 6
    # Done, so it isn't downloaded once more.
    yahoo.price_calls.clear()
    run_nightly(week_later, stored)
    assert min(c["start"] for c in yahoo.price_calls if c["start"]) == date(2026, 11, 17)


def test_a_day_without_volume_still_gets_its_corrected_prices(
    stored: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    """After a split, a day that kept its old raw price would stand at four times its neighbours."""
    yahoo.tables["AAA"][["Open", "High", "Low", "Close"]] /= 4
    yahoo.add_action("AAA", week[3], "Stock Splits", 4.0)
    yahoo.blank("AAA", week[1], "Volume")
    summary = run_nightly(monday_evening, stored)
    assert summary.ok
    after = bars(stored)
    assert [after[day].raw_close for day in sorted(after)] == [100] * 5 + [25] * 5
    assert after[week[1]].raw_volume == 1000
    assert summary.ingest.kept_volumes == {"AAA": [week[1]]}


# The one-time repair


def run_at(session_factory: Sessions, start: datetime) -> None:
    with session_factory.begin() as session:
        session.add(
            IngestionRun(
                id=start.isoformat(),
                started_at=start,
                finished_at=start + timedelta(minutes=8),
                status="success",
            )
        )


def test_early_sessions_are_those_downloaded_within_24_hours_of_their_close(
    session_factory: Sessions,
) -> None:
    run_at(session_factory, datetime(2026, 9, 8, 18, 37, tzinfo=NEW_YORK))  # 2.6 hours after
    run_at(session_factory, datetime(2026, 7, 26, 13, 28, tzinfo=NEW_YORK))  # Sunday
    run_at(session_factory, datetime(2026, 12, 28, 23, 57, tzinfo=NEW_YORK))  # past midnight
    # The Friday before is more than 24 hours old here; Monday isn't over yet.
    run_at(session_factory, datetime(2026, 11, 16, 9, 0, tzinfo=NEW_YORK))
    with session_factory() as session:
        assert early_sessions(session) == [date(2026, 9, 8), date(2026, 12, 28)]


def test_early_sessions_does_not_rely_on_fetched_at(session_factory: Sessions) -> None:
    """check-actions rewrites adjusted prices and moves fetched_at to that moment, so a bar whose
    raw values are early can look as if it was downloaded months later."""
    run_at(session_factory, datetime(2026, 9, 8, 18, 37, tzinfo=NEW_YORK))
    with session_factory.begin() as session:
        prices = {f"{k}_{p}": 1 for k in ("raw", "adj") for p in ("open", "high", "low", "close")}
        fetched = datetime(2026, 12, 29, 5, 0, tzinfo=UTC)
        volumes = {"raw_volume": 1, "adj_volume": 1}
        session.add(
            PriceBar(ticker="AAA", date=date(2026, 9, 8), fetched_at=fetched, **volumes, **prices)
        )
    with session_factory() as session:
        assert early_sessions(session) == [date(2026, 9, 8)]


def test_the_repair_covers_every_day_since_the_first_early_one(
    session_factory: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    capsys: pytest.CaptureFixture[str],
) -> None:
    yahoo.add("AAA", WEEK_BEFORE)
    ingest_daily(["AAA"], datetime(2026, 11, 9, 19, 0, tzinfo=NEW_YORK), session_factory)
    run_at(session_factory, datetime(2026, 11, 4, 19, 0, tzinfo=NEW_YORK))
    for day in WEEK_BEFORE:
        set_values(yahoo, day, High=102.0, Close=101.0)

    # The runs above are stamped with the real clock, so only the planted one counts here.
    now = datetime(2026, 11, 9, 20, 0, tzinfo=NEW_YORK)
    assert cli.main(["repair-early-prices"], now=now, session_factory=session_factory) == 0

    closes = [bar.raw_close for _, bar in sorted(bars(session_factory).items())]
    assert closes == [100, 101, 101, 101, 101]
    assert "2026-11-04" in capsys.readouterr().out
