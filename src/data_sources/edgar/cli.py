"""SEC filings by hand: python -m data_sources.edgar.cli <command> TICKER ...

  fetch     download and store the companies' filings, figures and margins
  coverage  how many of the companies have each figure in their newest report, from what is stored

Uses DATABASE_URL. The exit code is 1 if a ticker is unknown or the SEC didn't answer.
"""

import argparse
import sys
from collections import Counter
from datetime import UTC, datetime

from sqlalchemy.orm import Session, sessionmaker

from core.db import get_engine
from data_sources.as_of import LiveReader
from data_sources.edgar.client import ContactMissing, edgar_client
from data_sources.edgar.fetch import FetchSummary, fetch_financials
from data_sources.edgar.read import UnknownCompany, latest_figure
from data_sources.formats import Figure


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m data_sources.edgar.cli",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("command", choices=("fetch", "coverage"))
    parser.add_argument("tickers", nargs="+")
    args = parser.parse_args(argv)
    session_factory = sessionmaker(bind=get_engine())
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
    return 1 if summary.not_covered or summary.unavailable else 0


def print_fetched(summary: FetchSummary) -> None:
    for ticker, new in summary.stored.items():
        print(
            f"{ticker}: added {new.filings} filings, {new.facts} figures, {new.margins} margins, "
            f"{new.missing} marked as missing"
        )
        for note in new.notes:
            print(f"  {note}")
    for title, tickers in (
        ("Not covered", summary.not_covered),
        ("Unavailable", summary.unavailable),
    ):
        for ticker, reason in tickers.items():
            print(f"{title}: {ticker}: {reason}")


def print_coverage(session: Session, tickers: list[str]) -> None:
    reader = LiveReader(session, datetime.now(tz=UTC))
    for figure in Figure:
        labels: Counter[str] = Counter()
        without: dict[str, str] = {}
        for ticker in tickers:
            try:
                rows = latest_figure(reader, ticker, figure)
            except UnknownCompany:
                without[ticker] = "not stored"
                continue
            if not rows:
                without[ticker] = "nothing stored"
            elif rows[0].value is None:
                without[ticker] = rows[0].missing_reason
            else:
                labels[rows[0].concept] += 1
        used = ", ".join(f"{label} {count}" for label, count in labels.most_common())
        print(f"{figure}: {labels.total()} of {len(tickers)}" + (f" ({used})" if used else ""))
        for ticker, reason in without.items():
            print(f"  {ticker}: {reason}")


if __name__ == "__main__":
    sys.exit(main())
