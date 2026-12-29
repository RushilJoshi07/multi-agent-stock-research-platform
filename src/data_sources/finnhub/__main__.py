"""Download company news by hand and store it, in the database from DATABASE_URL:

  python -m data_sources.finnhub ORCL JPM                     the last seven days
  python -m data_sources.finnhub ORCL --from 2026-06-01 --to 2026-06-30

The exit code is 1 if a ticker had no complete answer or the days aren't covered.
"""

import argparse
import sys
from datetime import UTC, date, datetime, timedelta

from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings, get_settings
from core.db import get_engine
from data_sources.finnhub.client import FinnhubClient
from data_sources.finnhub.fetch import StoreFailed, fetch_news
from data_sources.formats import Outcome


def main(argv: list[str], settings: Settings, session_factory: sessionmaker[Session]) -> int:
    today = datetime.now(tz=UTC).date()
    parser = argparse.ArgumentParser(prog="python -m data_sources.finnhub")
    parser.add_argument("tickers", nargs="+", type=str.upper)
    parser.add_argument("--from", dest="first", type=date.fromisoformat)
    parser.add_argument("--to", dest="last", type=date.fromisoformat, default=today)
    arguments = parser.parse_args(argv)
    first = arguments.first or arguments.last - timedelta(days=7)
    try:
        client = FinnhubClient(settings, session_factory)
        results = fetch_news(arguments.tickers, session_factory, client, first, arguments.last)
    except (ValueError, StoreFailed) as exc:  # no key, wrong days, or the database refused
        print(exc)
        return 1
    for ticker, result in results.items():
        new = result.stored
        print(f"{ticker}: {result.outcome}, {new.articles} new articles, {new.links} new links")
        for note in result.notes:
            print(f"  {note}")
    failed = (Outcome.UNAVAILABLE, Outcome.NOT_COVERED)
    return 1 if any(result.outcome in failed for result in results.values()) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], get_settings(), sessionmaker(bind=get_engine())))
