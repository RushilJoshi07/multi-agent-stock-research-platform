"""Which tickers Fathom tracks.

Not point-in-time: this is today's list. Results that use it carry survivorship bias, because
companies that went bankrupt or were bought before they were ever added are not in it.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from data_pipeline.db.models import TickerMetadata
from data_pipeline.universe_snapshot import newest_members


def all_tickers(session: Session) -> list[str]:
    """Every ticker already tracked, plus the newest snapshot's members, sorted.

    A new member is picked up here and gets its metadata row on its first ingest. Nothing is ever
    dropped, so a company that leaves the index keeps its prices up to date, as do tickers that
    were never in it (SPY, the benchmark).
    """
    return sorted({*session.scalars(select(TickerMetadata.ticker)), *newest_members(session)})
