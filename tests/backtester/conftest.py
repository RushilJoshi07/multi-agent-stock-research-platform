"""Shared fixtures for backtester tests.

db_session and synthetic_data come from the root tests/conftest.py. The old project seeded these
rows through data_pipeline.ingest.upsert; here they are inserted as PriceBar rows directly, so the
backtester's tests don't depend on the ingest code.
"""

from datetime import UTC, datetime

import pandas as pd
import pytest

from data_pipeline.db.models import PriceBar


def synthetic_to_db_df(bt_df: pd.DataFrame) -> pd.DataFrame:
    """Convert a backtesting.py-shaped DataFrame to price_bars columns, indexed by date."""
    db_df = pd.DataFrame(
        {
            "raw_open": bt_df["Open"],
            "raw_high": bt_df["High"],
            "raw_low": bt_df["Low"],
            "raw_close": bt_df["Close"],
            "raw_volume": bt_df["Volume"].astype(int),
            "adj_open": bt_df["Open"],
            "adj_high": bt_df["High"],
            "adj_low": bt_df["Low"],
            "adj_close": bt_df["Close"],
            "adj_volume": bt_df["Volume"].astype(int),
            "fetched_at": datetime.now(tz=UTC),
        },
        index=bt_df.index,
    )
    db_df.index.name = "date"
    return db_df


@pytest.fixture
def seeded_db(db_session, synthetic_data):
    """Seed the test DB with synthetic AAPL-like price data and return the session."""
    db_df = synthetic_to_db_df(synthetic_data)
    for day, row in zip(db_df.index, db_df.to_dict("records"), strict=True):
        db_session.add(PriceBar(ticker="SYNTHETIC", date=day.date(), **row))
    db_session.commit()
    return db_session
