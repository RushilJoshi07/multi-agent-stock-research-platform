"""Run the price pipeline by hand: python -m data_pipeline.cli <command>

  ingest             store new prices up to the last completed session
  refetch            fetch the whole history again and rewrite the adjusted prices
  check-actions      look for new splits and dividends, and rewrite adjusted prices where needed
  universe-snapshot  store today's S&P 500 members; the next ingest fetches the new ones
  nightly            refresh the S&P 500 list if it is four days old, ingest, download the last five
                     sessions again and correct them, check-actions, then list S&P 500 members with
                     no new price
  repair-early-prices  download again every day since the first one that was stored less than 24
                     hours after its close, and correct it
  mark-stopped       record that a stock no longer trades, so the job leaves it out
  mark-active        take that back

Every ticker that failed is printed by name, and every missing day with its ticker. The exit code
is 1 if any ticker failed or any day is missing, even if everything else was stored. Stocks marked
as no longer trading are never asked for.
"""

import argparse
import logging
import sys
from datetime import UTC, date, datetime

from sqlalchemy.orm import Session, sessionmaker

from core.db import get_engine
from data_pipeline.db.models import TickerMetadata
from data_pipeline.fetch.client import FetchError
from data_pipeline.ingest.checks import iso_list
from data_pipeline.ingest.corrections import ChangedClose, early_sessions
from data_pipeline.ingest.runner import (
    ActionsSummary,
    IngestSummary,
    check_corporate_actions,
    full_refetch,
    ingest_daily,
)
from data_pipeline.nightly import NightlySummary, run_nightly
from data_pipeline.universe import (
    MarkRefused,
    all_tickers,
    mark_active,
    mark_stopped,
    why_stopped,
)
from data_pipeline.universe_snapshot import SnapshotSummary, take_snapshot

PRICE_COMMANDS = {
    "ingest": ingest_daily,
    "refetch": full_refetch,
    "check-actions": check_corporate_actions,
}

PRINTED_CLOSES = 50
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
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")
    for name in (*PRICE_COMMANDS, "universe-snapshot", "nightly", "repair-early-prices"):
        commands.add_parser(name)
    stopped = commands.add_parser("mark-stopped")
    stopped.add_argument("ticker")
    stopped.add_argument("--last-day", type=date.fromisoformat, required=True)
    stopped.add_argument("--reason", required=True)
    stopped.add_argument("--source", required=True, help="the web page that says so")
    stopped.add_argument("--successor", help="the listed company that took it over")
    stopped.add_argument(
        "--same-company", action="store_true", help="the successor is the same company, renamed"
    )
    stopped.add_argument(
        "--keep-later-prices",
        action="store_true",
        help="prices stored after the last day were seen, and stay for now",
    )
    commands.add_parser("mark-active").add_argument("ticker")
    args = parser.parse_args(argv)
    command = args.command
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

    if command in ("mark-stopped", "mark-active"):
        return _mark(args, session_factory)

    with session_factory() as session:
        tickers = all_tickers(session)
        early = early_sessions(session)
    if not tickers:
        print("No tickers are tracked, so there is nothing to do.")
        return 1

    if command == "repair-early-prices":
        if not early:
            print("No stored day was downloaded less than 24 hours after its close.")
            return 0
        print(f"Downloaded less than 24 hours after the close: {iso_list(early)}")
        summary = ingest_daily(tickers, now, session_factory, recheck_from=early[0])
    else:
        summary = PRICE_COMMANDS[command](tickers, now, session_factory)
    if isinstance(summary, IngestSummary):
        print_ingest(summary)
        return 0 if summary.ok else 1
    print_actions(summary)
    return 1 if summary.failed else 0


def _row(session: Session, ticker: str) -> TickerMetadata:
    return session.get_one(TickerMetadata, ticker, populate_existing=True)


def _mark(args: argparse.Namespace, session_factory: sessionmaker[Session]) -> int:
    try:
        with session_factory.begin() as session:
            if args.command == "mark-active":
                mark_active(session, args.ticker)
            else:
                mark_stopped(
                    session,
                    args.ticker,
                    args.last_day,
                    args.reason,
                    args.source,
                    args.successor,
                    args.same_company,
                    args.keep_later_prices,
                )
                session.flush()
                print(f"{args.ticker}: {why_stopped(session, _row(session, args.ticker))}")
    except MarkRefused as exc:
        print(f"Nothing was changed: {exc}")
        return 1
    print(f"{args.ticker}: done ({args.command})")
    return 0


def print_ingest(summary: IngestSummary) -> None:
    print(f"Run {summary.run_id}, prices up to {summary.last_session}")
    updated = {ticker: rows for ticker, rows in summary.rows_written.items() if rows}
    print(
        f"{len(updated)} updated ({sum(updated.values())} rows), "
        f"{len(summary.rows_written) - len(updated)} already up to date, "
        f"{len(summary.failed)} failed"
    )
    print(f"{summary.values_changed} values changed on days that were already stored")
    _print_each("Failed", summary.failed)
    if summary.failed:
        print("If one of them no longer trades, record it with mark-stopped.")
    _print_each("Missing bars, not stored and not filled in", _dates(summary.missing_bars))
    _print_each(
        "Refused, because the price can't be real",
        {
            ticker: "; ".join(f"{day}: {reason}" for day, reason in days.items())
            for ticker, days in summary.refused.items()
        },
    )
    _print_each(
        "Stored days not corrected, because the whole history has to change with them",
        summary.not_corrected,
    )
    _print_closes(summary.closes_changed)
    _print_each(
        "Yahoo no longer has a complete price, so the stored one was kept",
        _dates(summary.kept_days),
    )
    _print_each("Prices stored, metadata not fully updated", summary.metadata_errors)
    _print_each(KEPT_VOLUMES, _dates(summary.kept_volumes))


def print_actions(summary: ActionsSummary) -> None:
    print(f"{len(summary.new_actions)} with new splits or dividends, {len(summary.failed)} failed")
    _print_each("New splits or dividends", summary.new_actions)
    _print_each("Failed", summary.failed)
    _print_each(KEPT_VOLUMES, _dates(summary.kept_volumes))


def _print_closes(closes_changed: dict[str, list[ChangedClose]]) -> None:
    """The raw closes. The adjusted ones move with them, and with every dividend."""
    lines = [
        f"  {ticker} {close.day}: {close.old} is now {close.new}"
        for ticker, closes in closes_changed.items()
        for close in closes
        if close.kind == "raw"
    ]
    if lines:
        print("Closes that changed (all of them, adjusted ones too, are in close_changes):")
        print("\n".join(lines[:PRINTED_CLOSES]))
        if len(lines) > PRINTED_CLOSES:
            print(f"  and {len(lines) - PRINTED_CLOSES} more")


def print_nightly(summary: NightlySummary) -> None:
    for warning in summary.warnings:
        print(f"WARNING: {warning}")
    if summary.snapshot:
        print_snapshot(summary.snapshot)
    _print_each("Not asked for, no longer trading", summary.stopped)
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
