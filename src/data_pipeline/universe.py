"""Which tickers Fathom tracks, and which of them still trade.

Not point-in-time: this is today's list. Results that use it carry survivorship bias, because
companies that went bankrupt or were bought before they were ever added are not in it.
"""

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.market_calendar import is_session
from data_pipeline.db.models import PriceBar, TickerMetadata
from data_pipeline.ingest.checks import iso_list
from data_pipeline.ingest.upsert import STOPPED
from data_pipeline.universe_snapshot import newest_members


class MarkRefused(ValueError):
    pass


def all_tickers(session: Session) -> list[str]:
    """Every tracked ticker that still trades, plus the newest snapshot's members, sorted.

    A new member is picked up here and gets its metadata row on its first ingest. A company that
    leaves the index keeps its prices up to date, as do tickers that were never in it (SPY, the
    benchmark). Only a stock a person marked as stopped is left out.
    """
    tracked = {*session.scalars(select(TickerMetadata.ticker)), *newest_members(session)}
    return sorted(tracked - {row.ticker for row in stopped_tickers(session)})


def stopped_tickers(session: Session) -> list[TickerMetadata]:
    query = select(TickerMetadata).where(TickerMetadata.listing_status.in_(STOPPED))
    return list(session.scalars(query.order_by(TickerMetadata.ticker)))


def why_stopped(session: Session, row: TickerMetadata) -> str:
    """For people: when and why, and which of its days are missing. A stopped stock is no longer
    checked, so without this nobody would hear of its gaps again."""
    text = f"last traded {row.last_trading_day}, {row.status_reason}"
    days = set(session.scalars(select(PriceBar.date).where(PriceBar.ticker == row.ticker)))
    if not days:
        return f"{text}; no prices stored"
    later = sorted(day for day in days if day > row.last_trading_day)
    count = (row.last_trading_day - min(days)).days + 1
    span = (min(days) + timedelta(days=n) for n in range(count))
    missing = [day for day in span if day not in days and is_session(day)]
    if missing:
        listed = iso_list(missing) if len(missing) <= 5 else f"{missing[0]} to {missing[-1]}"
        text += f"; {len(missing)} trading day{'s'[: len(missing) > 1]} missing: {listed}"
    if later:
        text += f"; DOUBTFUL price stored after its last trading day: {iso_list(later)}"
    return text


def one_ticker_per_company(session: Session) -> list[str]:
    """Every ticker with stored prices, each company once: a renamed one only under its new name,
    where Yahoo keeps the whole history. Bought companies stay in. Leaving them out would make old
    results look better than they were (survivorship bias). Use this for studies over all stocks."""
    renamed = {t.ticker for t in stopped_tickers(session) if t.listing_status == "renamed"}
    return sorted(set(session.scalars(select(PriceBar.ticker).distinct())) - renamed)


def mark_stopped(
    session: Session,
    ticker: str,
    last_trading_day: date,
    reason: str,
    source: str,
    successor: str | None = None,
    same_company: bool = False,
    keep_later_prices: bool = False,
) -> None:
    """Record that `ticker` stopped trading. A person decides this, from a source. Stopping on its
    own after a failure would silently drop a stock that Yahoo has a two-day problem with.

    `successor` is the listed company that took it over. With `same_company` it is the same company
    under a new ticker, and both histories count as one. A stored price after the last trading day
    is refused unless `keep_later_prices` says it was seen; it is then named every night. Raises
    MarkRefused.
    """
    row = session.get(TickerMetadata, ticker)
    if row is None:
        raise MarkRefused(f"{ticker} is not tracked")
    if not is_session(last_trading_day):
        raise MarkRefused(f"{last_trading_day} is a day with no trading")
    if not source.startswith(("https://", "http://")):
        raise MarkRefused("the source must be a web address that says when trading stopped")
    if same_company and not successor:
        raise MarkRefused("a renamed company needs its successor, the new ticker")
    if successor and session.get(TickerMetadata, successor) is None:
        raise MarkRefused(f"the successor {successor} is not tracked")
    later = select(PriceBar.date).where(PriceBar.ticker == ticker, PriceBar.date > last_trading_day)
    if not keep_later_prices and (days := list(session.scalars(later))):
        raise MarkRefused(
            f"{ticker} has stored prices after {last_trading_day}: {iso_list(days)}. Either the "
            "day or the prices are wrong"
        )
    row.listing_status = "renamed" if same_company else "delisted"
    row.last_trading_day = last_trading_day
    row.status_reason = reason
    row.status_source = source
    row.successor = successor
    row.updated_at = func.now()


def mark_active(session: Session, ticker: str) -> None:
    """Take a mistaken mark back. The status stays unknown until the next ingest asks Yahoo."""
    row = session.get(TickerMetadata, ticker)
    if row is None:
        raise MarkRefused(f"{ticker} is not tracked")
    row.listing_status = row.last_trading_day = row.successor = None
    row.status_reason = row.status_source = None
    row.updated_at = func.now()
