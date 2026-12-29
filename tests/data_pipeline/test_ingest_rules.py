"""What ingest stores, what it refuses to store, and what it reports. The network is faked at
`yfinance.Ticker`; the database is real."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from fake_yahoo import FakeYahoo
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from yfinance.exceptions import YFRateLimitError

from data_pipeline.db.models import IngestionRun, IngestionRunTicker, PriceBar, TickerMetadata
from data_pipeline.fetch import client
from data_pipeline.ingest import runner
from data_pipeline.ingest.runner import full_refetch, ingest_daily

Sessions = sessionmaker[Session]


def stored(session_factory: Sessions, ticker: str) -> dict[date, PriceBar]:
    with session_factory() as session:
        bars = session.scalars(select(PriceBar).where(PriceBar.ticker == ticker))
        return {bar.date: bar for bar in bars}


def log_row(session_factory: Sessions, run_id: str, ticker: str) -> IngestionRunTicker:
    with session_factory() as session:
        return session.scalars(
            select(IngestionRunTicker).where(
                IngestionRunTicker.run_id == run_id, IngestionRunTicker.ticker == ticker
            )
        ).one()


def run_row(session_factory: Sessions, run_id: str) -> IngestionRun:
    with session_factory() as session:
        return session.get_one(IngestionRun, run_id)


# Missing values


@pytest.mark.parametrize(
    "columns",
    [
        pytest.param([], id="no-values-at-all"),
        pytest.param(["Close"], id="close"),
        # yfinance turns a missing volume into 0, so 0 has to count as missing.
        pytest.param(["Volume"], id="volume"),
    ],
)
def test_a_bar_with_a_missing_value_is_not_stored_and_is_named(
    session_factory: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    columns: list[str],
) -> None:
    yahoo.add("AAA", week)
    yahoo.blank("AAA", week[2], *columns)

    summary = ingest_daily(["AAA"], monday_evening, session_factory)

    assert sorted(stored(session_factory, "AAA")) == [*week[:2], *week[3:]]
    assert summary.missing_bars == {"AAA": [week[2]]}
    assert summary.failed == {}
    # The log row names the day too, so it can be found after the terminal output is gone.
    assert week[2].isoformat() in (log_row(session_factory, summary.run_id, "AAA").error or "")


def test_a_session_yahoo_leaves_out_entirely_is_named(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    yahoo.add("AAA", [*week[:2], *week[3:]])
    summary = ingest_daily(["AAA"], monday_evening, session_factory)
    assert summary.missing_bars == {"AAA": [week[2]]}


def test_days_before_a_new_ticker_first_traded_are_not_missing(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    yahoo.add("NEW", week)
    summary = ingest_daily(["NEW"], monday_evening, session_factory)
    assert summary.missing_bars == {}
    assert summary.rows_written == {"NEW": 5}


# No data


def test_no_data_when_a_session_was_due_is_a_failure(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    yahoo.add("GONE", week)
    ingest_daily(["GONE"], monday_evening, session_factory)

    tuesday = monday_evening + timedelta(days=1)
    summary = ingest_daily(["GONE"], tuesday, session_factory)

    assert list(summary.failed) == ["GONE"]
    assert run_row(session_factory, summary.run_id).status == "failed"
    row = log_row(session_factory, summary.run_id, "GONE")
    assert (row.status, row.rows_written) == ("failed", 0)


def test_missing_only_the_last_session_keeps_the_good_bars_and_still_fails(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    yahoo.add("AAA", week)
    yahoo.blank("AAA", week[-1])

    summary = ingest_daily(["AAA"], monday_evening, session_factory)

    assert "2026-11-16" in summary.failed["AAA"]
    assert sorted(stored(session_factory, "AAA")) == week[:-1]
    row = log_row(session_factory, summary.run_id, "AAA")
    assert (row.status, row.rows_written) == ("failed", 4)

    # Nothing marks the day as done, so the next run asks for it again.
    yahoo.add("BBB", week)
    yahoo.tables["AAA"] = yahoo.tables["BBB"]
    assert ingest_daily(["AAA"], monday_evening, session_factory).failed == {}
    assert sorted(stored(session_factory, "AAA")) == week


def test_already_up_to_date_makes_no_request(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    yahoo.add("AAA", week)
    ingest_daily(["AAA"], monday_evening, session_factory)
    yahoo.price_calls.clear()
    yahoo.info_calls.clear()

    summary = ingest_daily(["AAA"], monday_evening, session_factory)

    assert (yahoo.price_calls, yahoo.info_calls) == ([], [])
    assert (summary.rows_written, summary.failed) == ({"AAA": 0}, {})
    assert run_row(session_factory, summary.run_id).status == "success"


# Errors


def test_an_unexpected_error_fails_one_ticker_and_the_run_finishes(
    session_factory: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for ticker in ("AAA", "BBB", "CCC"):
        yahoo.add(ticker, week)
    real_upsert = runner.upsert_price_bars

    def broken_for_bbb(session, ticker, df):
        if ticker == "BBB":
            raise ZeroDivisionError("a bug nobody expected")
        return real_upsert(session, ticker, df)

    monkeypatch.setattr(runner, "upsert_price_bars", broken_for_bbb)
    summary = ingest_daily(["AAA", "BBB", "CCC"], monday_evening, session_factory)

    assert summary.failed == {"BBB": "ZeroDivisionError: a bug nobody expected"}
    assert summary.rows_written == {"AAA": 5, "CCC": 5}
    run = run_row(session_factory, summary.run_id)
    assert run.status == "partial_success"
    assert run.finished_at is not None


def test_a_network_error_is_retried_and_then_reported(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    """yfinance hides errors by default and returns an empty table, so the reason would be lost
    and nothing would be retried."""
    yahoo.add("SHAKY", week)
    yahoo.add("DOWN", week)
    yahoo.errors["SHAKY"] = [ConnectionError("reset by peer")]
    yahoo.errors["DOWN"] = [ConnectionError("reset by peer")] * 10

    summary = ingest_daily(["SHAKY", "DOWN"], monday_evening, session_factory)

    assert summary.rows_written == {"SHAKY": 5}
    assert "reset by peer" in summary.failed["DOWN"]


def test_a_metadata_failure_does_not_lose_the_prices(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    yahoo.add("AAA", week)
    yahoo.info_errors["AAA"] = ConnectionError("quote service down")

    summary = ingest_daily(["AAA"], monday_evening, session_factory)

    assert summary.rows_written == {"AAA": 5}
    assert "quote service down" in summary.metadata_errors["AAA"]
    with session_factory() as session:
        # Still tracked, with the sector left unknown.
        assert session.get_one(TickerMetadata, "AAA").sector is None


def test_a_metadata_failure_leaves_the_stored_metadata_alone(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    yahoo.add("AAA", week[:-1])
    ingest_daily(["AAA"], monday_evening - timedelta(days=3), session_factory)
    yahoo.add("AAA", week[-1:])
    yahoo.info_errors["AAA"] = ConnectionError("quote service down")

    ingest_daily(["AAA"], monday_evening, session_factory)

    with session_factory() as session:
        assert session.get_one(TickerMetadata, "AAA").sector == "Technology"


@pytest.mark.parametrize(
    ("gap", "field"),
    [("sector", "sector"), ("industry", "industry"), ("regularMarketPrice", "listing_status")],
)
def test_half_a_metadata_answer_never_erases_what_is_stored(
    session_factory: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    gap: str,
    field: str,
) -> None:
    yahoo.add("AAA", week[:-1])
    ingest_daily(["AAA"], monday_evening - timedelta(days=3), session_factory)
    with session_factory() as session:
        first = session.get_one(TickerMetadata, "AAA")
    yahoo.add("AAA", week[-1:])
    yahoo.info_gaps["AAA"] = {gap}

    summary = ingest_daily(["AAA"], monday_evening, session_factory)

    assert summary.rows_written == {"AAA": 1}
    assert field in summary.metadata_errors["AAA"]
    with session_factory() as session:
        now = session.get_one(TickerMetadata, "AAA")
    assert (now.sector, now.industry, now.listing_status) == ("Technology", "Software", "active")
    # The kept value was learned at the earlier time, not now.
    assert now.updated_at == first.updated_at


def test_a_fund_has_no_sector_and_that_is_not_an_error(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    yahoo.add("SPY", week)
    yahoo.info_gaps["SPY"] = {"sector", "industry"}
    yahoo.quote_types["SPY"] = "ETF"
    assert ingest_daily(["SPY"], monday_evening, session_factory).metadata_errors == {}


def test_metadata_is_not_asked_for_again_once_yahoo_refuses_it(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    for ticker in ("AAA", "BBB"):
        yahoo.add(ticker, week)
        yahoo.info_errors[ticker] = YFRateLimitError()

    summary = ingest_daily(["AAA", "BBB"], monday_evening, session_factory)

    assert summary.rows_written == {"AAA": 5, "BBB": 5}
    assert yahoo.info_calls == ["AAA"]
    assert "not tried" in summary.metadata_errors["BBB"]


# Pace


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Every wait, recorded instead of slept. tenacity and the pipeline both call time.sleep."""
    recorded: list[float] = []
    monkeypatch.setattr("time.sleep", recorded.append)
    return recorded


def test_a_pause_between_tickers_but_not_for_ones_that_need_no_request(
    session_factory: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    monkeypatch: pytest.MonkeyPatch,
    sleeps: list[float],
) -> None:
    monkeypatch.setattr(client, "PAUSE_BETWEEN_TICKERS_S", 0.5)
    for ticker in ("AAA", "BBB", "CCC"):
        yahoo.add(ticker, week)
    ingest_daily(["AAA", "BBB", "CCC"], monday_evening, session_factory)
    assert sleeps == [0.5, 0.5]

    sleeps.clear()
    ingest_daily(["AAA", "BBB", "CCC"], monday_evening, session_factory)
    assert sleeps == []


def test_a_rate_limit_waits_longer_each_time_and_longer_than_other_errors(
    session_factory: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    monkeypatch: pytest.MonkeyPatch,
    sleeps: list[float],
) -> None:
    monkeypatch.setattr(client, "RETRY_WAIT_S", 4)
    monkeypatch.setattr(client, "RATE_LIMIT_WAIT_S", 60)
    yahoo.add("AAA", week)
    yahoo.errors["AAA"] = [ConnectionError("reset")]
    ingest_daily(["AAA"], monday_evening, session_factory)
    assert sleeps == [4]

    sleeps.clear()
    yahoo.add("BBB", week)
    yahoo.errors["BBB"] = [YFRateLimitError(), YFRateLimitError()]
    assert ingest_daily(["BBB"], monday_evening, session_factory).failed == {}
    assert sleeps == [60, 120]


def test_the_run_stops_asking_once_yahoo_keeps_refusing(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    """Waiting several minutes for each of 500 tickers would take days, and keep annoying Yahoo."""
    refused = [f"R{n}" for n in range(client.RATE_LIMIT_GIVE_UP_AFTER)]
    for ticker in refused:
        yahoo.errors[ticker] = [YFRateLimitError() for _ in range(100)]
    yahoo.add("LATER", week)

    summary = ingest_daily([*refused, "LATER"], monday_evening, session_factory)

    assert yahoo.tickers_asked() == refused
    assert list(summary.failed) == [*refused, "LATER"]
    assert "not tried" in summary.failed["LATER"]
    assert run_row(session_factory, summary.run_id).status == "failed"


# Rewriting stored bars


def test_a_refetch_changes_adjusted_prices_and_never_raw_ones(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    yahoo.add("AAA", week, close=400.0)
    ingest_daily(["AAA"], monday_evening, session_factory)
    before = stored(session_factory, "AAA")

    # Yahoo now reports different values for every column of the same days.
    del yahoo.tables["AAA"]
    yahoo.add("AAA", week, close=100.0)
    yahoo.tables["AAA"]["Volume"] = 4000.0
    summary = full_refetch(["AAA"], monday_evening, session_factory)

    assert summary.rows_written == {"AAA": 5}
    after = stored(session_factory, "AAA")
    assert sorted(after) == week
    for day, bar in after.items():
        for name in ("open", "high", "low", "close"):
            assert getattr(bar, f"raw_{name}") == Decimal(400)
            assert getattr(bar, f"adj_{name}") == Decimal(100)
        assert (bar.raw_volume, bar.adj_volume) == (1000, 4000)
        assert bar.fetched_at > before[day].fetched_at


def test_a_refetch_that_misses_a_stored_day_changes_nothing(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    """Rewriting four of five days after a split would leave one day at four times the others."""
    yahoo.add("AAA", week, close=400.0)
    ingest_daily(["AAA"], monday_evening, session_factory)
    yahoo.adjustment["AAA"] = 0.25
    yahoo.blank("AAA", week[2])

    summary = full_refetch(["AAA"], monday_evening, session_factory)

    assert week[2].isoformat() in summary.failed["AAA"]
    closes = {bar.adj_close for bar in stored(session_factory, "AAA").values()}
    assert closes == {Decimal(400)}
