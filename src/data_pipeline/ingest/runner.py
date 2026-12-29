"""Run the pipeline over a list of tickers. One ticker's failure never stops the others.

Every function takes `now`, which decides the last completed session, and a session factory, so
nothing here can reach a database the caller didn't choose.
"""

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from core.market_calendar import last_completed_session
from data_pipeline.db.models import (
    CloseChange,
    IngestionRun,
    IngestionRunTicker,
    PriceBar,
    TickerMetadata,
)
from data_pipeline.fetch.client import FetchError, RateLimited, Turns
from data_pipeline.fetch.metadata import Metadata, fetch_metadata
from data_pipeline.fetch.prices import fetch_prices
from data_pipeline.ingest.checks import iso_list, missing_sessions, to_dates
from data_pipeline.ingest.corporate_actions import handle_corporate_actions
from data_pipeline.ingest.corrections import (
    ChangedClose,
    Correction,
    correct_stored_bars,
    scale_moved,
)
from data_pipeline.ingest.upsert import (
    get_last_cached_date,
    rewrite_stored_days,
    upsert_metadata,
    upsert_price_bars,
)

logger = logging.getLogger(__name__)

DEFAULT_START = date(2010, 1, 1)
# Written to a ticker's log row, and looked for by _rewrite_is_owed.
NOT_CORRECTED = "stored days not corrected"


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
    # Prices were stored, but sector, industry or listing status could not be updated. Stored
    # values were kept.
    metadata_errors: dict[str, str] = field(default_factory=dict)
    # Days Yahoo returned with a price that can't be real, with the reason. Never stored.
    refused: dict[str, dict[date, str]] = field(default_factory=dict)
    # Stored days asked for again: how many values had changed, and each close that had.
    values_changed: int = 0
    closes_changed: dict[str, list[ChangedClose]] = field(default_factory=dict)
    # Stored days asked for again that Yahoo no longer has complete. The stored values were kept.
    kept_days: dict[str, list[date]] = field(default_factory=dict)
    # The adjusted prices of older days changed too, and that history couldn't be rewritten, so no
    # stored day was corrected. New days are stored. Until it works, they can be on another scale.
    not_corrected: dict[str, str] = field(default_factory=dict)
    # Days whose stored volume was kept, because Yahoo no longer has one.
    kept_volumes: dict[str, list[date]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not (self.failed or self.missing_bars or self.not_corrected)


@dataclass
class ActionsSummary:
    # Tickers with splits or dividends not seen before, and how many.
    new_actions: dict[str, int] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)
    # Days whose stored volume was kept, because Yahoo no longer has one.
    kept_volumes: dict[str, list[date]] = field(default_factory=dict)


def ingest_daily(
    tickers: list[str],
    now: datetime,
    session_factory: sessionmaker[Session],
    recheck_from: date | None = None,
) -> IngestSummary:
    """Store every bar after each ticker's newest one, or from DEFAULT_START if it has none.

    With `recheck_from`, the stored days from there on are downloaded again and corrected, raw
    values included, and always the newest stored day too: it was the freshest when downloaded.
    """
    return _run(tickers, now, session_factory, refetch=False, recheck_from=recheck_from)


def full_refetch(
    tickers: list[str], now: datetime, session_factory: sessionmaker[Session]
) -> IngestSummary:
    """Fetch the whole history again and rewrite the adjusted prices."""
    return _run(tickers, now, session_factory, refetch=True)


def check_corporate_actions(
    tickers: list[str], now: datetime, session_factory: sessionmaker[Session]
) -> ActionsSummary:
    """Look for new splits and dividends, and rewrite the adjusted prices of the stored days where
    there are any. It never adds a day."""
    summary = ActionsSummary()
    last_session = last_completed_session(now)
    turns = Turns()
    for ticker in tickers:
        try:
            with turns.next():
                check = handle_corporate_actions(session_factory, ticker, last_session)
        except Exception as exc:
            summary.failed[ticker] = _reason(ticker, exc)
            continue
        if check.new_actions:
            summary.new_actions[ticker] = check.new_actions
        if check.kept_volumes:
            summary.kept_volumes[ticker] = check.kept_volumes
    return summary


def _run(
    tickers: list[str],
    now: datetime,
    session_factory: sessionmaker[Session],
    refetch: bool,
    recheck_from: date | None = None,
) -> IngestSummary:
    summary = IngestSummary(run_id=str(uuid.uuid4()), last_session=last_completed_session(now))
    with session_factory.begin() as session:
        session.add(
            IngestionRun(id=summary.run_id, started_at=datetime.now(tz=UTC), status="in_progress")
        )

    turns = Turns()
    for ticker in tickers:
        try:
            _ingest_ticker(ticker, refetch, recheck_from, summary, turns, session_factory)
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
        run.values_changed = summary.values_changed
    return summary


def _ingest_ticker(
    ticker: str,
    refetch: bool,
    recheck_from: date | None,
    summary: IngestSummary,
    turns: Turns,
    session_factory: sessionmaker[Session],
) -> None:
    """Fetch, then store the bars, the metadata and the log row in one transaction."""
    with session_factory() as session:
        newest = get_last_cached_date(session, ticker)
        first, recheck = _first_day_to_recheck(session, ticker, newest, recheck_from)
        recent = _adjusted_closes(session, ticker, recheck) if recheck else {}
        owed = bool(recheck) and _rewrite_is_owed(session, ticker, first)
    if newest and newest >= summary.last_session and not refetch and not recheck:
        with session_factory.begin() as session:
            session.add(_log_row(summary, ticker, "success", 0))
        summary.rows_written[ticker] = 0
        return

    due_since = recheck or (newest + timedelta(days=1) if newest and not refetch else None)
    with turns.next():
        fetched = fetch_prices(ticker, due_since or DEFAULT_START, summary.last_session)
        history, not_corrected = None, None
        if recheck and (owed or scale_moved(recent, fetched.possible)):
            try:
                history = fetch_prices(ticker, first, summary.last_session)
            except FetchError as exc:
                not_corrected = str(exc)
        metadata, metadata_error = _try_metadata(ticker, turns)

    with session_factory.begin() as session:
        new_bars, stored, kept_volumes = fetched.bars, set(), []
        if refetch:
            rewritten = rewrite_stored_days(session, ticker, fetched)
            stored, kept_volumes = rewritten.days, rewritten.kept_volumes
        correction = Correction()
        if recheck:
            stored = _adjusted_closes(session, ticker, recheck).keys()
            if not not_corrected:
                try:
                    # Both or neither: a savepoint, so a failure takes the correction back too.
                    with session.begin_nested():
                        correction = correct_stored_bars(session, ticker, fetched.possible)
                        _log_changed_closes(session, summary.run_id, ticker, correction)
                        kept_volumes = correction.kept_volumes
                        if history:
                            kept_volumes = rewrite_stored_days(
                                session, ticker, history
                            ).kept_volumes
                except FetchError as exc:
                    correction, kept_volumes, not_corrected = Correction(), [], str(exc)
        new_bars = new_bars[~new_bars.index.isin(pd.DatetimeIndex(list(stored)))]
        rows = (len(stored) if refetch else 0) + upsert_price_bars(session, ticker, new_bars)

        missing = missing_sessions(fetched, summary.last_session, due_since, stored)
        failed = summary.last_session in missing
        problems = [f"refused {day}: {reason}" for day, reason in fetched.refused.items()]
        if missing:
            problems.append(f"no complete bar for {iso_list(missing)}")
        if not_corrected:
            problems.append(f"{NOT_CORRECTED}: {not_corrected}")
        if metadata_error:
            problems.append(f"metadata not updated: {metadata_error}")
        error = "; ".join(problems) or None

        if metadata:
            upsert_metadata(session, ticker, metadata.values)
        elif session.get(TickerMetadata, ticker) is None:
            # This table is the list of tracked tickers, so a new one needs a row in any case.
            upsert_metadata(session, ticker, {})
        session.add(_log_row(summary, ticker, "failed" if failed else "success", rows, error))

    # Only after the commit, so the summary never claims rows that were rolled back.
    if missing:
        summary.missing_bars[ticker] = missing
    if metadata_error:
        summary.metadata_errors[ticker] = metadata_error
    if kept_volumes:
        summary.kept_volumes[ticker] = kept_volumes
    if fetched.refused:
        summary.refused[ticker] = fetched.refused
    summary.values_changed += correction.values_changed
    if correction.closes:
        summary.closes_changed[ticker] = correction.closes
    if not_corrected:
        summary.not_corrected[ticker] = not_corrected
    if recheck and (kept := sorted(stored - set(to_dates(fetched.possible)))):
        summary.kept_days[ticker] = kept
    if failed:
        summary.failed[ticker] = f"no complete bar for {summary.last_session}"
    else:
        summary.rows_written[ticker] = rows


def _first_day_to_recheck(
    session: Session, ticker: str, newest: date | None, recheck_from: date | None
) -> tuple[date | None, date | None]:
    """The first stored day, and the first one to download again. Never before the first stored day:
    a company listed yesterday isn't missing last week."""
    if not newest or not recheck_from:
        return None, None
    first = session.scalar(select(func.min(PriceBar.date)).where(PriceBar.ticker == ticker))
    return first, min(newest, max(recheck_from, first))


def _rewrite_is_owed(session: Session, ticker: str, first: date) -> bool:
    """Whether an earlier run had to rewrite the whole history and couldn't. The days asked for
    again move on every night and soon no longer show it. A rewrite touches every day, so the
    first stored day's `fetched_at` says whether one has worked since."""
    rewritten_at = session.get_one(PriceBar, (ticker, first)).fetched_at
    failed_since = (
        select(IngestionRunTicker.id)
        .join(IngestionRun)
        .where(
            IngestionRunTicker.ticker == ticker,
            IngestionRunTicker.error.contains(NOT_CORRECTED),
            IngestionRun.started_at > rewritten_at,
        )
    )
    return session.scalar(failed_since.limit(1)) is not None


def _adjusted_closes(session: Session, ticker: str, first: date) -> dict[date, Decimal]:
    rows = session.execute(
        select(PriceBar.date, PriceBar.adj_close).where(
            PriceBar.ticker == ticker, PriceBar.date >= first
        )
    )
    return {day: close for day, close in rows}


def _log_changed_closes(session: Session, run_id: str, ticker: str, correction: Correction) -> None:
    changed_at = datetime.now(tz=UTC)
    session.add_all(
        CloseChange(
            run_id=run_id,
            ticker=ticker,
            date=close.day,
            kind=close.kind,
            old_close=close.old,
            new_close=close.new,
            changed_at=changed_at,
        )
        for close in correction.closes
    )


def _try_metadata(ticker: str, turns: Turns) -> tuple[Metadata | None, str | None]:
    """Metadata, and what went wrong if it is absent or incomplete. Prices are worth storing
    without it."""
    if turns.metadata_refused:
        return None, "not tried: Yahoo refused an earlier request for too many requests"
    try:
        metadata = fetch_metadata(ticker)
    except FetchError as exc:
        turns.metadata_refused = isinstance(exc, RateLimited)
        return None, str(exc)
    if metadata.missing:
        return metadata, f"Yahoo gave no {', '.join(metadata.missing)}"
    return metadata, None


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
