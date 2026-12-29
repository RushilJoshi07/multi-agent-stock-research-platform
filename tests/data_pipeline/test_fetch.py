"""The one test that calls the real Yahoo. Imported from the old project (49cc803)."""

import csv
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from data_pipeline.db.models import PriceBar
from data_pipeline.fetch.prices import fetch_prices
from data_pipeline.ingest.upsert import upsert_price_bars

FIXTURE = Path(__file__).parent / "fixtures" / "known_prices.csv"
TOLERANCE = 0.01


@pytest.mark.live
@pytest.mark.enable_socket
def test_data_matches_known_source(db_session: Session) -> None:
    """A stored price matches the one in the fixture.

    The fixture's price has no recorded source: the old project left it as FILL_IN_SOURCE. Until
    someone checks it against a named source, a pass only shows that Yahoo still says the same.
    """
    with open(FIXTURE) as f:
        known = list(csv.DictReader(f))
    assert known

    for row in known:
        day = date.fromisoformat(row["date"])
        fetched = fetch_prices(row["ticker"], day, day + timedelta(days=1))
        upsert_price_bars(db_session, row["ticker"], fetched.bars)
        db_session.commit()

        bar = db_session.get_one(PriceBar, (row["ticker"], day))
        assert float(bar.raw_close) == pytest.approx(float(row["raw_close"]), abs=TOLERANCE)
