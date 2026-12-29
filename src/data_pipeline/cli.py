"""Run the price pipeline by hand: python -m data_pipeline.cli <command>

  ingest             store new prices up to the last completed session
  refetch            fetch the whole history again and rewrite the adjusted prices
  check-actions      look for new splits and dividends, and rewrite adjusted prices where needed
  universe-snapshot  store today's S&P 500 members; the next ingest fetches the new ones
  nightly            ingest, then check-actions, then list S&P 500 members with no new price

Every ticker that failed is printed by name, and every missing day with its ticker. The exit code
is 1 if any ticker failed or any day is missing, even if everything else was stored.
"""

import argparse
import logging
import sys
from datetime import UTC, date, datetime

from sqlalchemy.orm import Session, sessionmaker

from core.db import get_engine
from data_pipeline.fetch.client import FetchError
from data_pipeline.ingest.checks import iso_list
from data_pipeline.ingest.runner import (
    ActionsSummary,
    IngestSummary,
    check_corporate_actions,
    full_refetch,
    ingest_daily,
)
from data_pipeline.nightly import NightlySummary, run_nightly
from data_pipeline.universe import all_tickers
from data_pipeline.universe_snapshot import SnapshotSummary, take_snapshot

PRICE_COMMANDS = {
    "ingest": ingest_daily,
    "refetch": full_refetch,
    "check-actions": check_corporate_actions,
}

KEPT_VOLUMES = "Prices rewritten, but Yahoo has no volume any more, so the stored one was kept"


def main(
    argv: list[str] | None = None,
    now: datetime | None = None,
    session_factory: sessionmaker[Session] | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m data_pipeline.cli",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("command", choices=[*PRICE_COMMANDS, "universe-snapshot", "nightly"])
    command = parser.parse_args(argv).command
    now = now or datetime.now(tz=UTC)
    session_factory = session_factory or sessionmaker(bind=get_engine())

    if command == "universe-snapshot":
        try:
            print_snapshot(take_snapshot(now, session_factory))
        except FetchError as exc:
            print(f"No snapshot was stored: {exc}")
            return 1
        return 0

    if command == "nightly":
        # Before the work: the log file collects every night, and a crash needs a time too.
        print(f"Nightly job, {now.astimezone(UTC).isoformat(timespec='seconds')}", flush=True)
        nightly = run_nightly(now, session_factory)
        print_nightly(nightly)
        return 0 if nightly.ok else 1

    with session_factory() as session:
        tickers = all_tickers(session)
    if not tickers:
        print("No tickers are tracked, so there is nothing to do.")
        return 1

    summary = PRICE_COMMANDS[command](tickers, now, session_factory)
    if isinstance(summary, IngestSummary):
        print_ingest(summary)
        return 1 if summary.failed or summary.missing_bars else 0
    print_actions(summary)
    return 1 if summary.failed else 0


def print_ingest(summary: IngestSummary) -> None:
    print(f"Run {summary.run_id}, prices up to {summary.last_session}")
    updated = {ticker: rows for ticker, rows in summary.rows_written.items() if rows}
    print(
        f"{len(updated)} updated ({sum(updated.values())} rows), "
        f"{len(summary.rows_written) - len(updated)} already up to date, "
        f"{len(summary.failed)} failed"
    )
    _print_each("Failed", summary.failed)
    _print_each("Missing bars, not stored and not filled in", _dates(summary.missing_bars))
    _print_each("Prices stored, metadata not fully updated", summary.metadata_errors)
    _print_each(KEPT_VOLUMES, _dates(summary.kept_volumes))


def print_actions(summary: ActionsSummary) -> None:
    print(f"{len(summary.new_actions)} with new splits or dividends, {len(summary.failed)} failed")
    _print_each("New splits or dividends", summary.new_actions)
    _print_each("Failed", summary.failed)
    _print_each(KEPT_VOLUMES, _dates(summary.kept_volumes))


def print_nightly(summary: NightlySummary) -> None:
    print_ingest(summary.ingest)
    print_actions(summary.actions)
    _print_each(
        f"S&P 500 members without a price for {summary.last_session}",
        {t: f"latest is {day}" if day else "no prices at all" for t, day in summary.stale.items()},
    )


def print_snapshot(summary: SnapshotSummary) -> None:
    print(f"Stored {len(summary.members)} members as of {summary.snapshot_at.isoformat()}")
    for title, tickers in (
        ("On Wikipedia, not held by SPY", summary.only_wikipedia),
        ("Held by SPY, not on Wikipedia", summary.only_spy),
        ("Joined since the last snapshot", summary.joined),
        ("Left since the last snapshot", summary.left),
    ):
        print(f"{title}: {', '.join(tickers) or 'none'}")


def _dates(by_ticker: dict[str, list[date]]) -> dict[str, str]:
    return {ticker: iso_list(days) for ticker, days in by_ticker.items()}


def _print_each(title: str, by_ticker: dict[str, object]) -> None:
    if by_ticker:
        print(f"{title}:")
        for ticker, detail in by_ticker.items():
            print(f"  {ticker}: {detail}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    sys.exit(main())
