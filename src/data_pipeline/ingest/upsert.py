from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

import pandas as pd
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from data_pipeline.db.models import PriceBar, TickerMetadata
from data_pipeline.fetch.client import FetchError
from data_pipeline.fetch.prices import FetchedPrices
from data_pipeline.ingest.checks import iso_list, to_dates

PRICE_COLUMNS = [
    f"{kind}_{name}" for kind in ("raw", "adj") for name in ("open", "high", "low", "close")
]
VOLUME_COLUMNS = ["raw_volume", "adj_volume"]
# The values of listing_status for a stock that no longer trades.
STOPPED = ("delisted", "renamed")


def get_last_cached_date(session: Session, ticker: str) -> date | None:
    return session.scalar(select(func.max(PriceBar.date)).where(PriceBar.ticker == ticker))


def upsert_price_bars(session: Session, ticker: str, df: pd.DataFrame) -> int:
    """Insert new bars and update stored ones. On a stored bar only adj_* and fetched_at change:
    raw_* is corrected elsewhere (ingest/corrections.py), and a stored adj_volume is never replaced
    by 0, which is what yfinance writes when Yahoo has none. Returns the number of rows."""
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
    new = stmt.excluded
    adjusted_prices = [name for name in PRICE_COLUMNS if name.startswith("adj_")]
    stmt = stmt.on_conflict_do_update(
        index_elements=["ticker", "date"],
        set_={
            **{name: new[name] for name in (*adjusted_prices, "fetched_at")},
            "adj_volume": case((new.adj_volume > 0, new.adj_volume), else_=PriceBar.adj_volume),
        },
    )
    session.execute(stmt)
    return len(rows)


@dataclass(frozen=True)
class Rewritten:
    days: set[date]
    # Days with a stored volume where Yahoo now has none. The stored one was kept.
    kept_volumes: list[date]


def rewrite_stored_days(session: Session, ticker: str, fetched: FetchedPrices) -> Rewritten:
    """Rewrite the adjusted columns of every stored day. Adds no day.

    All or nothing: after a 4-for-1 split, one skipped day would stand at four times its
    neighbours. Raises FetchError if `fetched` lacks a price for any stored day. A missing volume
    doesn't stop it, because the restored history has thousands of days without one.
    """
    stored: dict[date, int] = {
        day: volume
        for day, volume in session.execute(
            select(PriceBar.date, PriceBar.adj_volume).where(PriceBar.ticker == ticker)
        )
    }
    absent = stored.keys() - set(to_dates(fetched.priced))
    if absent:
        raise FetchError(
            f"nothing was changed: Yahoo returned no complete price for {len(absent)} stored "
            f"day(s): {iso_list(absent)}"
        )
    rows = fetched.priced[fetched.priced.index.isin(pd.DatetimeIndex(stored))]
    upsert_price_bars(session, ticker, rows)
    no_volume = to_dates(rows[rows["adj_volume"] == 0])
    return Rewritten(set(stored), [day for day in no_volume if stored[day] > 0])


def upsert_metadata(session: Session, ticker: str, metadata: dict[str, str | None]) -> None:
    """Store what is known. A stored value is never replaced by a missing one, and while such an
    old value is kept, updated_at keeps its old time too. A person's mark that a stock stopped
    trading stays, even if Yahoo still quotes it."""
    names = ("sector", "industry", "listing_status")
    stmt = insert(TickerMetadata).values(
        ticker=ticker,
        updated_at=datetime.now(tz=UTC),
        **{name: metadata.get(name) for name in names},
    )
    new, old = stmt.excluded, TickerMetadata.__table__.c
    keeps_old_value = or_(*(and_(new[name].is_(None), old[name].is_not(None)) for name in names))
    stmt = stmt.on_conflict_do_update(
        index_elements=["ticker"],
        set_={
            **{name: func.coalesce(new[name], old[name]) for name in names},
            "listing_status": case(
                (old.listing_status.in_(STOPPED), old.listing_status),
                else_=func.coalesce(new.listing_status, old.listing_status),
            ),
            "updated_at": case((keeps_old_value, old.updated_at), else_=new.updated_at),
        },
    )
    session.execute(stmt)
