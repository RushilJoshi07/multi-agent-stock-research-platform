"""SEC filings by hand: python -m data_sources.edgar.cli <command> TICKER ...

  fetch     download and store the companies' filings, figures, margins and debt totals
  coverage  how many of the companies have each figure in their newest report, from what is stored

DATABASE_URL has to be set for the command itself; the one in .env is not used. The exit code is 1
if a ticker is unknown, the SEC didn't answer, or an answer could not be stored.
"""

import argparse
import os
import sys
from collections import Counter
from datetime import UTC, datetime
from functools import partial

from sqlalchemy import Engine, inspect, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from core.db import make_engine
from core.db_guard import OldDatabaseRefused
from data_sources.as_of import LiveReader
from data_sources.edgar.client import ContactMissing, edgar_client
from data_sources.edgar.fetch import FetchSummary, fetch_financials
from data_sources.edgar.read import UnknownCompany, latest_figure, latest_total_debt
from data_sources.formats import Figure

PRICES_ONLY = "fathom"  # the real database: it has no source tables
TABLES_NEEDED = "financial_facts"


class WrongDatabase(Exception):
    """In one line, and never with the address: it contains the password."""


def _engine() -> Engine:
    address = os.environ.get("DATABASE_URL", "")
    if not address:
        raise WrongDatabase("Set DATABASE_URL in front of the command: there is no default.")
    try:
        url = make_url(address)
        if PRICES_ONLY in (url.database, url.query.get("dbname")):
            raise WrongDatabase("Use another database, not the database fathom.")
        engine = make_engine(address)
        ready = inspect(engine).has_table(TABLES_NEEDED)
    except OldDatabaseRefused:
        raise WrongDatabase("Refusing DATABASE_URL: it leads to the old project.") from None
    except (SQLAlchemyError, ValueError) as exc:
        raise WrongDatabase(f"DATABASE_URL can't be used ({type(exc).__name__}).") from None
    if not ready:
        raise WrongDatabase(f"The database {url.database} has no tables for this: migrate it.")
    return engine


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m data_sources.edgar.cli",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("command", choices=("fetch", "coverage"))
    parser.add_argument("tickers", nargs="+")
    args = parser.parse_args(argv)
    try:
        session_factory = sessionmaker(bind=_engine())
    except WrongDatabase as exc:
        print(exc)
        return 1
    if args.command == "coverage":
        with session_factory() as session:
            print_coverage(session, [ticker.upper() for ticker in args.tickers])
        return 0
    try:
        client = edgar_client(session_factory)
    except ContactMissing as exc:
        print(exc)
        return 1
    summary = fetch_financials(args.tickers, session_factory, client)
    print_fetched(summary)
    return 1 if summary.not_covered or summary.unavailable or summary.failed else 0


def print_fetched(summary: FetchSummary) -> None:
    for ticker, new in summary.stored.items():
        print(
            f"{ticker}: added {new.filings} filings, {new.facts} figures, {new.margins} margins, "
            f"{new.totals} debt totals, {new.missing} marked as missing"
        )
        for note in new.notes:
            print(f"  {note}")
    for title, tickers in (
        ("Not covered", summary.not_covered),
        ("Unavailable", summary.unavailable),
        ("Failed", summary.failed),
    ):
        for ticker, reason in tickers.items():
            print(f"{title}: {ticker}: {reason}")
    print(
        f"{len(summary.stored)} stored, {len(summary.not_covered)} not covered, "
        f"{len(summary.unavailable)} unavailable, {len(summary.failed)} failed"
    )


def print_coverage(session: Session, tickers: list[str]) -> None:
    reader = LiveReader(session, datetime.now(tz=UTC))
    questions = {str(figure): partial(latest_figure, figure=figure) for figure in Figure}
    questions["debt, reported or calculated"] = latest_total_debt
    for name, ask in questions.items():
        labels: Counter[str] = Counter()
        without: dict[str, str] = {}
        for ticker in tickers:
            try:
                latest = ask(reader, ticker)
            except UnknownCompany:
                without[ticker] = "not stored"
                continue
            if latest.missing_reason:
                without[ticker] = latest.missing_reason
            else:
                labels[next(row.concept for row in latest.rows if row.value is not None)] += 1
        used = ", ".join(f"{label} {count}" for label, count in labels.most_common())
        print(f"{name}: {labels.total()} of {len(tickers)}" + (f" ({used})" if used else ""))
        for ticker, reason in without.items():
            print(f"  {ticker}: {reason}")


if __name__ == "__main__":
    sys.exit(main())
