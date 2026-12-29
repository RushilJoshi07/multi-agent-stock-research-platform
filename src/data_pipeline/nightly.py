"""The nightly price job: bring every tracked ticker up to the last completed session, then look for
new splits and dividends.

Safe to run at any time and any number of times. It works out what is missing from the database and
the market calendar, so a night the Mac was asleep is made up on the next run. `make nightly` runs
it by hand; ops/launchd/ holds the schedule.
"""

from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy.orm import Session, sessionmaker

from core.market_calendar import last_completed_session
from data_pipeline.freshness import stale_members
from data_pipeline.ingest.runner import (
    ActionsSummary,
    IngestSummary,
    check_corporate_actions,
    ingest_daily,
)
from data_pipeline.universe import all_tickers


@dataclass
class NightlySummary:
    last_session: date
    ingest: IngestSummary
    actions: ActionsSummary
    # S&P 500 members still without a price for the last session, with their latest date.
    stale: dict[str, date | None]

    @property
    def ok(self) -> bool:
        return not (
            self.ingest.failed or self.ingest.missing_bars or self.actions.failed or self.stale
        )


def run_nightly(now: datetime, session_factory: sessionmaker[Session]) -> NightlySummary:
    """Both steps run every time, weekends and holidays included. If only the second one failed last
    time, every price is there, but the history is on two price scales until it succeeds."""
    last_session = last_completed_session(now)
    with session_factory() as session:
        tickers = all_tickers(session)
    if not tickers:
        raise RuntimeError("No tickers are tracked, so the nightly job has nothing to update.")

    ingest = ingest_daily(tickers, now, session_factory)
    # After the ingest: a new split or dividend changes the scale of the bars it just added.
    actions = check_corporate_actions(tickers, now, session_factory)
    with session_factory() as session:
        stale = stale_members(session, last_session)
    return NightlySummary(last_session, ingest, actions, stale)
