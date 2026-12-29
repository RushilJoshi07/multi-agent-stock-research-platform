"""Imported from the old project (49cc803). The clock is now fixed, and the incremental start is
checked exactly instead of only being later than the first."""

from datetime import date, datetime, timedelta
from unittest.mock import patch

from prices_df import make_price_df
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from data_pipeline.db.models import IngestionRun, IngestionRunTicker, PriceBar
from data_pipeline.fetch.client import FetchError
from data_pipeline.fetch.metadata import Metadata
from data_pipeline.fetch.prices import FetchedPrices
from data_pipeline.ingest.runner import DEFAULT_START, ingest_daily

_TICKERS = ["AAA", "BBB", "CCC", "DDD", "EEE"]


def test_caching(session_factory: sessionmaker[Session], monday_evening: datetime) -> None:
    """The second ingest starts from the last stored date + 1 day, not from scratch."""
    starts: list[date] = []

    def _capture_fetch(ticker, start, *_):
        starts.append(start)
        first_day = date(2026, 11, 13) if len(starts) == 1 else start
        return FetchedPrices(make_price_df(first_day, n_days=2), [])

    with (
        patch("data_pipeline.ingest.runner.fetch_prices", side_effect=_capture_fetch),
        patch("data_pipeline.ingest.runner.fetch_metadata", return_value=Metadata({}, [])),
    ):
        ingest_daily(["AAA"], monday_evening, session_factory)
        ingest_daily(["AAA"], monday_evening + timedelta(days=2), session_factory)

    assert starts == [DEFAULT_START, date(2026, 11, 17)]


def test_partial_run_failure(
    session_factory: sessionmaker[Session], db_session: Session, monday_evening: datetime
) -> None:
    """A mid-list failure isolates to that ticker; others commit successfully."""

    def _side_effect(ticker, start, *_):
        if ticker == "DDD":
            raise FetchError("simulated network timeout")
        return FetchedPrices(make_price_df(date(2026, 11, 13), n_days=2), [])

    with (
        patch("data_pipeline.ingest.runner.fetch_prices", side_effect=_side_effect),
        patch("data_pipeline.ingest.runner.fetch_metadata", return_value=Metadata({}, [])),
    ):
        run_id = ingest_daily(_TICKERS, monday_evening, session_factory).run_id

    assert db_session.get_one(IngestionRun, run_id).status == "partial_success"

    counts = dict(
        db_session.execute(select(PriceBar.ticker, func.count()).group_by(PriceBar.ticker)).all()
    )
    assert counts == {"AAA": 2, "BBB": 2, "CCC": 2, "EEE": 2}

    log = {
        row.ticker: row
        for row in db_session.scalars(
            select(IngestionRunTicker).where(IngestionRunTicker.run_id == run_id)
        )
    }
    assert {ticker: row.status for ticker, row in log.items()} == {
        "AAA": "success",
        "BBB": "success",
        "CCC": "success",
        "DDD": "failed",
        "EEE": "success",
    }
    assert log["DDD"].error == "simulated network timeout"
