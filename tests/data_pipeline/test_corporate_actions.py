"""Detecting a split and rewriting adjusted prices. Imported from the old project (49cc803).

Uses the date and ratio of AAPL's real 4-for-1 split on 2020-08-31; the prices are round made-up
numbers. The stored prices are from before the split was known.
"""

from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pandas as pd
from prices_df import make_price_df
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from data_pipeline.db.models import CorporateActionLog, PriceBar
from data_pipeline.fetch.prices import FetchedPrices
from data_pipeline.ingest.corporate_actions import handle_corporate_actions
from data_pipeline.ingest.upsert import upsert_price_bars

_TICKER = "AAPL"
_SPLIT_DATE = date(2020, 8, 31)


def _bars(raw: float, adj: float) -> pd.DataFrame:
    df = make_price_df(date(2020, 8, 28), n_days=2)  # Friday and Monday
    for kind, price in (("raw", raw), ("adj", adj)):
        df[[f"{kind}_{name}" for name in ("open", "high", "low", "close")]] = price
    return df


def test_split_detection_and_readjustment(
    session_factory: sessionmaker[Session], db_session: Session
) -> None:
    """Detect a new split; rewrite adj_* but leave raw_* untouched."""
    upsert_price_bars(db_session, _TICKER, _bars(raw=400.0, adj=400.0))
    db_session.commit()

    split = {"action_type": "split", "action_date": _SPLIT_DATE, "value": Decimal("4.0")}
    with (
        patch(
            "data_pipeline.ingest.corporate_actions.fetch_corporate_actions", return_value=[split]
        ),
        patch(
            "data_pipeline.ingest.corporate_actions.fetch_prices",
            return_value=FetchedPrices(_bars(raw=400.0, adj=100.0), []),
        ),
    ):
        assert handle_corporate_actions(session_factory, _TICKER, _SPLIT_DATE).new_actions == 1

    action = db_session.scalars(select(CorporateActionLog)).one()
    assert (action.ticker, action.action_type) == (_TICKER, "split")
    assert (action.action_date, action.value) == (_SPLIT_DATE, Decimal(4))

    bars = db_session.scalars(select(PriceBar).where(PriceBar.ticker == _TICKER)).all()
    assert [(bar.raw_close, bar.adj_close) for bar in bars] == [(400, 100), (400, 100)]
