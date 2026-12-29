"""Which tickers Fathom tracks.

Not point-in-time: this is today's list. Results that use it carry survivorship bias, because
companies that went bankrupt or were bought before they were ever added are not in it.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from data_pipeline.db.models import TickerMetadata


def all_tickers(session: Session) -> list[str]:
    """Every ticker with stored metadata, sorted."""
    return sorted(session.scalars(select(TickerMetadata.ticker)))
