from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from data_pipeline.db.models import CorporateActionLog, PriceBar
from data_pipeline.fetch.client import FetchError
from data_pipeline.fetch.corporate_actions import Action, fetch_corporate_actions
from data_pipeline.fetch.prices import fetch_prices
from data_pipeline.ingest.checks import require_split_applied
from data_pipeline.ingest.upsert import rewrite_stored_days


@dataclass(frozen=True)
class ActionCheck:
    new_actions: int = 0
    # Days whose stored volume was kept, because Yahoo no longer has one.
    kept_volumes: list[date] = field(default_factory=list)


def handle_corporate_actions(
    session_factory: sessionmaker[Session], ticker: str, last_session: date
) -> ActionCheck:
    """Log splits and dividends not seen before and, if there are any, rewrite the adjusted prices
    of every stored day. Raw prices are never touched, and no day is added: that is ingest's job,
    which also reports the days that are missing.

    Raises FetchError, having changed nothing, if Yahoo fails, lacks a stored day, or lists a split
    that its own prices don't show yet. A logged action is never looked at again, so it is only
    logged together with its prices.
    """
    actions = fetch_corporate_actions(ticker, last_session)
    with session_factory() as session:
        new_actions = _not_logged(session, ticker, actions)
        earliest = _earliest_day(session, ticker)
    if not new_actions:
        return ActionCheck()

    # No connection is held here: with its retries, a download can take minutes.
    fetched = fetch_prices(ticker, earliest, last_session) if earliest else None
    if fetched:
        for action in new_actions:
            if action["action_type"] == "split":
                require_split_applied(fetched, action["action_date"], action["value"])

    with session_factory.begin() as session:
        kept: list[date] = []
        if fetched:
            kept = rewrite_stored_days(session, ticker, fetched).kept_volumes
        elif _earliest_day(session, ticker):
            raise FetchError("nothing was changed: prices were stored during the check; run again")
        # Read again, in case another run logged them in the meantime.
        new_actions = _not_logged(session, ticker, new_actions)
        detected_at = datetime.now(tz=UTC)
        session.add_all(
            CorporateActionLog(ticker=ticker, detected_at=detected_at, **action)
            for action in new_actions
        )
    return ActionCheck(len(new_actions), kept)


def _not_logged(session: Session, ticker: str, actions: list[Action]) -> list[Action]:
    rows = session.execute(
        select(CorporateActionLog.action_type, CorporateActionLog.action_date).where(
            CorporateActionLog.ticker == ticker
        )
    )
    logged = {(action_type, day) for action_type, day in rows}
    return [
        action for action in actions if (action["action_type"], action["action_date"]) not in logged
    ]


def _earliest_day(session: Session, ticker: str) -> date | None:
    return session.scalar(select(func.min(PriceBar.date)).where(PriceBar.ticker == ticker))
