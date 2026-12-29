"""Which S&P 500 members have no price for a given trading day. The Phase 1 gate and the nightly
job both ask this. The day always comes from the market calendar, never from the data: comparing the
data with its own newest date would call a database that stopped updating "fresh"."""

from datetime import date

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from data_pipeline.db.models import PriceBar, TickerMetadata, UniverseSnapshot


class NoUniverse(RuntimeError):
    pass


def stale_members(session: Session, through: date) -> dict[str, date | None]:
    """Members in the newest universe snapshot with no price bar on `through`, each with its latest
    stored date (None if it has no prices at all). Empty means every member is up to date.

    A member marked as no longer trading is due a price only up to its last trading day."""
    newest = session.scalar(select(func.max(UniverseSnapshot.snapshot_at)))
    if newest is None:
        raise NoUniverse("No universe snapshot is stored, so freshness can't be checked.")
    member = UniverseSnapshot.ticker
    has_bar = exists().where(PriceBar.ticker == member, PriceBar.date == through)
    latest = select(func.max(PriceBar.date)).where(PriceBar.ticker == member).scalar_subquery()
    stopped = exists().where(
        TickerMetadata.ticker == member, TickerMetadata.last_trading_day < through
    )
    rows = session.execute(
        select(member, latest)
        .where(UniverseSnapshot.snapshot_at == newest, ~has_bar, ~stopped)
        .order_by(member)
    )
    return {ticker: day for ticker, day in rows}
