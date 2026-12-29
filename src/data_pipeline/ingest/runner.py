"""Run the pipeline over a list of tickers. One ticker's failure never stops the others.

Every function takes `now`, which decides the last completed session, and a session factory, so
nothing here can reach a database the caller didn't choose.
"""

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from sqlalchemy.orm import Session, sessionmaker

from core.market_calendar import last_completed_session
from data_pipeline.db.models import IngestionRun, IngestionRunTicker, TickerMetadata
from data_pipeline.fetch.client import FetchError, RateLimited, Turns
from data_pipeline.fetch.metadata import fetch_metadata
from data_pipeline.fetch.prices import fetch_prices
from data_pipeline.ingest.checks import iso_list, missing_sessions, require_every_stored_day
from data_pipeline.ingest.corporate_actions import handle_corporate_actions
from data_pipeline.ingest.upsert import get_last_cached_date, upsert_metadata, upsert_price_bars

logger = logging.getLogger(__name__)

DEFAULT_START = date(2010, 1, 1)


@dataclass
class IngestSummary:
    run_id: str
    last_session: date
    # Tickers that succeeded, 0 for one that was already up to date.
    rows_written: dict[str, int] = field(default_factory=dict)
    # Tickers that failed, with the reason. One that lacks only a complete bar for `last_session`
    # still has its other new bars stored.
    failed: dict[str, str] = field(default_factory=dict)
    # Trading days that Yahoo left out or returned incomplete. Never stored, never filled in.
    missing_bars: dict[str, list[date]] = field(default_factory=dict)
    # Prices were stored, but sector, industry and listing status were not updated.
    metadata_errors: dict[str, str] = field(default_factory=dict)


@dataclass
class ActionsSummary:
    # Tickers with splits or dividends not seen before, and how many.
    new_actions: dict[str, int] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)


def ingest_daily(
    tickers: list[str], now: datetime, session_factory: sessionmaker[Session]
) -> IngestSummary:
    """Store every bar after each ticker's newest one, or from DEFAULT_START if it has none."""
    return _run(tickers, now, session_factory, refetch=False)


def full_refetch(
    tickers: list[str], now: datetime, session_factory: sessionmaker[Session]
) -> IngestSummary:
    """Fetch the whole history again and rewrite the adjusted prices."""
    return _run(tickers, now, session_factory, refetch=True)


def check_corporate_actions(
    tickers: list[str], now: datetime, session_factory: sessionmaker[Session]
) -> ActionsSummary:
    """Look for new splits and dividends, and rewrite adjusted prices where there are any."""
    summary = ActionsSummary()
    last_session = last_completed_session(now)
    turns = Turns()
    for ticker in tickers:
        try:
            with turns.next(), session_factory.begin() as session:
                count = handle_corporate_actions(session, ticker, last_session)
        except Exception as exc:
            summary.failed[ticker] = _reason(ticker, exc)
            continue
        if count:
            summary.new_actions[ticker] = count
    return summary


def _run(
    tickers: list[str], now: datetime, session_factory: sessionmaker[Session], refetch: bool
) -> IngestSummary:
    summary = IngestSummary(run_id=str(uuid.uuid4()), last_session=last_completed_session(now))
    with session_factory.begin() as session:
        session.add(
            IngestionRun(id=summary.run_id, started_at=datetime.now(tz=UTC), status="in_progress")
        )

    turns = Turns()
    for ticker in tickers:
        try:
            _ingest_ticker(ticker, refetch, summary, turns, session_factory)
        except Exception as exc:
            reason = _reason(ticker, exc)
            with session_factory.begin() as session:
                session.add(_log_row(summary, ticker, "failed", 0, reason))
            summary.failed[ticker] = reason

    if not summary.failed:
        status = "success"
    elif summary.rows_written:
        status = "partial_success"
    else:
        status = "failed"
    with session_factory.begin() as session:
        run = session.get_one(IngestionRun, summary.run_id)
        run.finished_at = datetime.now(tz=UTC)
        run.status = status
    return summary


def _ingest_ticker(
    ticker: str,
    refetch: bool,
    summary: IngestSummary,
    turns: Turns,
    session_factory: sessionmaker[Session],
) -> None:
    """Fetch, then store the bars, the metadata and the log row in one transaction."""
    with session_factory() as session:
        newest = get_last_cached_date(session, ticker)
    if newest and newest >= summary.last_session and not refetch:
        with session_factory.begin() as session:
            session.add(_log_row(summary, ticker, "success", 0))
        summary.rows_written[ticker] = 0
        return

    due_since = newest + timedelta(days=1) if newest and not refetch else None
    with turns.next():
        fetched = fetch_prices(ticker, due_since or DEFAULT_START, summary.last_session)
        metadata, metadata_error = _try_metadata(ticker, turns)

    missing = missing_sessions(fetched, summary.last_session, due_since)
    failed = summary.last_session in missing
    problems = []
    if missing:
        problems.append(f"no complete bar for {iso_list(missing)}")
    if metadata_error:
        problems.append(f"metadata not updated: {metadata_error}")
    error = "; ".join(problems) or None

    with session_factory.begin() as session:
        if refetch:
            require_every_stored_day(session, ticker, fetched)
        rows = upsert_price_bars(session, ticker, fetched.bars)
        if metadata:
            upsert_metadata(session, ticker, metadata)
        elif session.get(TickerMetadata, ticker) is None:
            # This table is the list of tracked tickers, so a new one needs a row in any case.
            upsert_metadata(session, ticker, {})
        session.add(_log_row(summary, ticker, "failed" if failed else "success", rows, error))

    # Only after the commit, so the summary never claims rows that were rolled back.
    if missing:
        summary.missing_bars[ticker] = missing
    if metadata_error:
        summary.metadata_errors[ticker] = metadata_error
    if failed:
        summary.failed[ticker] = f"no complete bar for {summary.last_session}"
    else:
        summary.rows_written[ticker] = rows


def _try_metadata(ticker: str, turns: Turns) -> tuple[dict | None, str | None]:
    """Metadata, or the reason there is none. Prices are worth storing without it."""
    if turns.metadata_refused:
        return None, "not tried: Yahoo refused an earlier request for too many requests"
    try:
        return fetch_metadata(ticker), None
    except FetchError as exc:
        turns.metadata_refused = isinstance(exc, RateLimited)
        return None, str(exc)


def _reason(ticker: str, exc: Exception) -> str:
    """Why a ticker failed, for people. Anything but a FetchError is a bug or a database problem,
    so its traceback goes to the log."""
    expected = isinstance(exc, FetchError)
    reason = str(exc) if expected else f"{type(exc).__name__}: {exc}"
    logger.warning("%s failed: %s", ticker, reason, exc_info=not expected)
    return reason


def _log_row(
    summary: IngestSummary, ticker: str, status: str, rows: int, error: str | None = None
) -> IngestionRunTicker:
    return IngestionRunTicker(
        run_id=summary.run_id, ticker=ticker, status=status, rows_written=rows, error=error
    )
