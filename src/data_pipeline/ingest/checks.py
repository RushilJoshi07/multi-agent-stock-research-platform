"""Compare what Yahoo returned with the days it should have returned."""

from collections.abc import Iterable
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.market_calendar import is_session
from data_pipeline.db.models import PriceBar
from data_pipeline.fetch.client import FetchError
from data_pipeline.fetch.prices import FetchedPrices


def missing_sessions(
    fetched: FetchedPrices, last_session: date, known_since: date | None
) -> list[date]:
    """Trading days up to `last_session` without a complete bar.

    `known_since` is the first day a bar was due. None means nothing is known about the ticker, so
    counting starts at Yahoo's first day for it: a company listed in 2024 isn't missing 2010.
    """
    complete = {day.date() for day in fetched.bars.index}
    first = known_since or min([*complete, *fetched.incomplete])
    days = (first + timedelta(days=n) for n in range((last_session - first).days + 1))
    return [day for day in days if day not in complete and is_session(day)]


def require_every_stored_day(session: Session, ticker: str, fetched: FetchedPrices) -> None:
    """Rewriting only some adjusted prices would mix two price scales in one history: after a
    4-for-1 split, a skipped day would stand at four times its neighbours."""
    stored = session.scalars(select(PriceBar.date).where(PriceBar.ticker == ticker))
    absent = set(stored) - {day.date() for day in fetched.bars.index}
    if absent:
        raise FetchError(
            f"nothing was changed: Yahoo returned no complete bar for {len(absent)} stored day(s): "
            f"{iso_list(absent)}"
        )


def iso_list(days: Iterable[date]) -> str:
    return ", ".join(day.isoformat() for day in sorted(days))
