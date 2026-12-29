from datetime import UTC, date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from data_pipeline.db.models import CorporateActionLog, PriceBar
from data_pipeline.fetch.corporate_actions import fetch_corporate_actions
from data_pipeline.fetch.prices import fetch_prices
from data_pipeline.ingest.checks import require_every_stored_day
from data_pipeline.ingest.upsert import upsert_price_bars


def _known_actions(session: Session, ticker: str) -> set[tuple[str, date]]:
    rows = session.execute(
        select(CorporateActionLog.action_type, CorporateActionLog.action_date).where(
            CorporateActionLog.ticker == ticker
        )
    )
    return {(action_type, action_date) for action_type, action_date in rows}


def handle_corporate_actions(session: Session, ticker: str, last_session: date) -> int:
    """Log splits and dividends not seen before and, if there are any, rewrite the ticker's
    adjusted prices. Raw prices are never touched. The caller commits.

    Returns the number of new actions. Raises FetchError if Yahoo fails or no longer has every
    stored day; then nothing may be committed, or the action would count as dealt with.
    """
    known = _known_actions(session, ticker)
    new_actions = [
        action
        for action in fetch_corporate_actions(ticker, last_session)
        if (action["action_type"], action["action_date"]) not in known
    ]
    if not new_actions:
        return 0

    earliest = session.scalar(select(func.min(PriceBar.date)).where(PriceBar.ticker == ticker))
    if earliest:
        fetched = fetch_prices(ticker, earliest, last_session)
        require_every_stored_day(session, ticker, fetched)
        upsert_price_bars(session, ticker, fetched.bars)

    detected_at = datetime.now(tz=UTC)
    session.add_all(
        CorporateActionLog(ticker=ticker, detected_at=detected_at, **action)
        for action in new_actions
    )
    return len(new_actions)
