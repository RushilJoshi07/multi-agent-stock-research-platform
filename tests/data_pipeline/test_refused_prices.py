"""Prices that can't be real are not stored, and are named."""

from datetime import date, datetime

import pytest
from fake_yahoo import FakeYahoo
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from data_pipeline import cli
from data_pipeline.db.models import IngestionRunTicker, PriceBar
from data_pipeline.fetch.client import FetchError
from data_pipeline.fetch.prices import fetch_prices
from data_pipeline.ingest.runner import full_refetch, ingest_daily
from data_pipeline.ingest.upsert import upsert_metadata

Sessions = sessionmaker[Session]


def stored_days(session_factory: Sessions) -> list[date]:
    with session_factory() as session:
        return list(session.scalars(select(PriceBar.date).order_by(PriceBar.date)))


@pytest.mark.parametrize(
    ("values", "reason"),
    [
        # What Yahoo sent for PSKY on 2026-10-22, more than two weeks after the ticker ended.
        pytest.param((9.26, 9.775, 9.775, 9.775), "open 9.26 is outside", id="open-below-low"),
        pytest.param((103.0, 102.0, 99.0, 100.0), "open 103.0 is outside", id="open-above-high"),
        pytest.param((100.0, 102.0, 99.0, 98.0), "close 98.0 is outside", id="close-below-low"),
        pytest.param((100.0, 99.0, 101.0, 100.0), "low 101.0 is above", id="low-above-high"),
    ],
)
def test_an_impossible_bar_is_not_stored_and_is_named(
    session_factory: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    values: tuple[float, ...],
    reason: str,
) -> None:
    yahoo.add("AAA", week)
    yahoo.tables["AAA"].loc[week[2].isoformat(), ["Open", "High", "Low", "Close"]] = values

    summary = ingest_daily(["AAA"], monday_evening, session_factory)

    assert stored_days(session_factory) == [*week[:2], *week[3:]]
    assert reason in summary.refused["AAA"][week[2]]
    assert summary.missing_bars == {"AAA": [week[2]]}
    with session_factory() as session:
        assert reason in session.scalars(select(IngestionRunTicker.error)).one()


def test_rounding_in_the_last_digits_is_not_impossible(yahoo: FakeYahoo, week: list[date]) -> None:
    yahoo.add("AAA", week)
    yahoo.tables["AAA"]["Open"] = 100.000008
    assert fetch_prices("AAA", week[0], week[-1]).refused == {}


def test_a_price_from_before_the_requested_days_is_refused(
    session_factory: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """For a stock that stopped trading, Yahoo answers with its last quote, whatever was asked."""
    yahoo.add("DEAD", week[:2])
    ingest_daily(["DEAD"], monday_evening.replace(day=11), session_factory)
    yahoo.add("DEAD", [week[2]])
    monkeypatch.setattr(yahoo, "ignores_start", True)
    with pytest.raises(FetchError, match="2026-11-12"):
        fetch_prices("DEAD", week[3], week[-1])


def test_a_price_on_a_day_without_trading_is_refused(
    yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    saturday = date(2026, 11, 14)
    yahoo.add("AAA", [*week, saturday])
    fetched = fetch_prices("AAA", week[0], week[-1])
    assert list(fetched.refused) == [saturday]
    assert "no trading" in fetched.refused[saturday]
    assert saturday not in {day.date() for day in fetched.bars.index}


def test_refused_prices_are_printed(
    session_factory: Sessions,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with session_factory.begin() as session:
        upsert_metadata(session, "AAA", {})
    yahoo.add("AAA", week)
    yahoo.tables["AAA"].loc[week[2].isoformat(), "Open"] = 90.0
    assert cli.main(["ingest"], now=monday_evening, session_factory=session_factory) == 1
    output = capsys.readouterr().out
    assert "Refused" in output
    assert "AAA: 2026-11-12: open 90.0 is outside" in output


def test_an_odd_bar_stored_long_ago_does_not_block_a_rewrite(
    session_factory: Sessions, yahoo: FakeYahoo, week: list[date], monday_evening: datetime
) -> None:
    """HUBB's restored bar for 2021-05-05 opens below its low. If refusing it also hid it from the
    rewrite, HUBB's adjusted prices could never be corrected again."""
    yahoo.add("AAA", week)
    ingest_daily(["AAA"], monday_evening, session_factory)
    yahoo.tables["AAA"].loc[week[1].isoformat(), "Open"] = 90.0
    yahoo.adjustment["AAA"] = 0.5
    summary = full_refetch(["AAA"], monday_evening, session_factory)
    assert summary.failed == {}
    with session_factory() as session:
        assert {float(c) for c in session.scalars(select(PriceBar.adj_close))} == {50.0}
