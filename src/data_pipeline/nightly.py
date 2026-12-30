"""The nightly price job: refresh the S&P 500 list when it is four days old, bring every ticker that
still trades up to the last completed session, correct the last few stored days, then look for new
splits and dividends.

Safe to run at any time and any number of times. It works out what is missing from the database and
the market calendar, so a night the Mac was asleep is made up on the next run. `make nightly` runs
it by hand; ops/launchd/ holds the schedule.
"""

import logging
from dataclasses import dataclass, field
from datetime import date, datetime

from sqlalchemy.orm import Session, sessionmaker

from core.market_calendar import last_completed_session, recent_sessions
from data_pipeline.fetch.client import FetchError
from data_pipeline.freshness import stale_members
from data_pipeline.ingest.runner import (
    ActionsSummary,
    IngestSummary,
    check_corporate_actions,
    ingest_daily,
)
from data_pipeline.universe import all_tickers, stopped_tickers, why_stopped
from data_pipeline.universe_snapshot import (
    SnapshotSummary,
    list_age,
    newest_members,
    refresh_is_due,
    take_snapshot,
)

logger = logging.getLogger(__name__)

# How many completed sessions are downloaded again every night (docs/decisions/0010).
RECHECKED_SESSIONS = 5


@dataclass
class NightlySummary:
    last_session: date
    ingest: IngestSummary
    actions: ActionsSummary
    # S&P 500 members still without a price for the last session, with their latest date.
    stale: dict[str, date | None]
    # Tickers marked as no longer trading: not asked for, with why.
    stopped: dict[str, str] = field(default_factory=dict)
    # The new S&P 500 list, on the night it was refreshed.
    snapshot: SnapshotSummary | None = None
    # Problems that leave no active stock without its price, so they don't fail the run.
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.ingest.ok and not (self.actions.failed or self.stale)


def run_nightly(now: datetime, session_factory: sessionmaker[Session]) -> NightlySummary:
    """Every step runs every time, weekends and holidays included. If only the last one failed last
    time, every price is there, but the history is on two price scales until it succeeds."""
    last_session = last_completed_session(now)
    # First, so a new member gets its whole history the same night.
    snapshot, warnings = None, []
    if refresh_is_due(now, session_factory):
        try:
            snapshot = take_snapshot(now, session_factory, require_agreement=True)
        except Exception as exc:
            # Whatever went wrong, even a bug: a weekly extra must not cost a night's prices.
            logger.warning(
                "the S&P 500 list was not refreshed", exc_info=not isinstance(exc, FetchError)
            )
            warnings.append(
                "the S&P 500 list was not refreshed, the old one is kept. It is "
                f"{list_age(now, session_factory).days} days old, and the Phase 1 gate refuses one "
                f"older than 7: {type(exc).__name__}: {exc}"
            )

    with session_factory() as session:
        tickers = all_tickers(session)
        stopped = {row.ticker: why_stopped(session, row) for row in stopped_tickers(session)}
        listed = newest_members(session)
    for ticker in sorted(listed & stopped.keys()):
        warnings.append(
            f"{ticker} is marked as stopped but is in the newest S&P 500 list: the mark is wrong, "
            "the list is older than the end, or another company has the ticker now"
        )
    if not tickers:
        raise RuntimeError("No tickers are tracked, so the nightly job has nothing to update.")

    recheck_from = recent_sessions(last_session, RECHECKED_SESSIONS)[0]
    ingest = ingest_daily(tickers, now, session_factory, recheck_from)
    # After the ingest: a new split or dividend changes the scale of the bars it just added.
    actions = check_corporate_actions(tickers, now, session_factory)
    with session_factory() as session:
        stale = stale_members(session, last_session)
    return NightlySummary(last_session, ingest, actions, stale, stopped, snapshot, warnings)
