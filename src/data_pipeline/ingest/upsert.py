from datetime import UTC, date, datetime
from decimal import Decimal

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from data_pipeline.db.models import PriceBar, TickerMetadata

PRICE_COLUMNS = [
    f"{kind}_{name}" for kind in ("raw", "adj") for name in ("open", "high", "low", "close")
]
VOLUME_COLUMNS = ["raw_volume", "adj_volume"]


def get_last_cached_date(session: Session, ticker: str) -> date | None:
    return session.scalar(select(func.max(PriceBar.date)).where(PriceBar.ticker == ticker))


def upsert_price_bars(session: Session, ticker: str, df: pd.DataFrame) -> int:
    """Insert new bars and update stored ones. On a stored bar only adj_* and fetched_at change:
    raw_* is never overwritten. Returns the number of rows processed."""
    if df.empty:
        return 0

    rows = [
        {
            "ticker": ticker,
            "date": day.date(),
            **{name: Decimal(str(row[name])) for name in PRICE_COLUMNS},
            **{name: int(row[name]) for name in VOLUME_COLUMNS},
            "fetched_at": row["fetched_at"],
        }
        for day, row in df.iterrows()
    ]
    stmt = insert(PriceBar).values(rows)
    updated = [name for name in (*PRICE_COLUMNS, *VOLUME_COLUMNS) if name.startswith("adj_")]
    stmt = stmt.on_conflict_do_update(
        index_elements=["ticker", "date"],
        set_={name: stmt.excluded[name] for name in (*updated, "fetched_at")},
    )
    session.execute(stmt)
    return len(rows)


def upsert_metadata(session: Session, ticker: str, metadata: dict[str, str | None]) -> None:
    names = ("sector", "industry", "listing_status")
    stmt = insert(TickerMetadata).values(
        ticker=ticker,
        updated_at=datetime.now(tz=UTC),
        **{name: metadata.get(name) for name in names},
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["ticker"],
        set_={name: stmt.excluded[name] for name in (*names, "updated_at")},
    )
    session.execute(stmt)
