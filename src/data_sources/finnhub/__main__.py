"""Download company news by hand and store it. DATABASE_URL must be set, and not to `fathom`:

  python -m data_sources.finnhub ORCL JPM                     the last seven days
  python -m data_sources.finnhub ORCL --from 2026-06-01 --to 2026-06-30

The exit code is 1 if any news may be missing: no answer, days that aren't covered, an answer that
may have been cut off, or news that couldn't be stored.
"""

import argparse
import sys
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from core.config import Settings, get_settings
from core.db import make_engine
from data_sources.finnhub.client import FinnhubClient
from data_sources.finnhub.fetch import fetch_news

MAIN_DATABASE = "fathom"  # has no news tables yet, and is the default of the settings


def main(argv: list[str], settings: Settings) -> int:
    today = datetime.now(tz=UTC).date()
    parser = argparse.ArgumentParser(prog="python -m data_sources.finnhub")
    parser.add_argument("tickers", nargs="+", type=str.upper)
    parser.add_argument("--from", dest="first", type=date.fromisoformat)
    parser.add_argument("--to", dest="last", type=date.fromisoformat, default=today)
    arguments = parser.parse_args(argv)
    first = arguments.first or arguments.last - timedelta(days=7)
    if not _names_another_database(settings):
        print(f"Set DATABASE_URL to the database for the news, by name and not {MAIN_DATABASE!r}")
        return 1
    engine = make_engine(settings.database_url)
    try:
        session_factory = sessionmaker(bind=engine)
        client = FinnhubClient(settings, session_factory)
        results = fetch_news(arguments.tickers, session_factory, client, first, arguments.last)
    except ValueError as exc:  # no key, or wrong days
        print(exc)
        return 1
    except SQLAlchemyError as exc:
        print(f"the database gave an error: {type(exc).__name__}")
        return 1
    finally:
        engine.dispose()
    for ticker, result in results.items():
        new = result.stored
        print(f"{ticker}: {result.outcome}, {new.articles} new articles, {new.links} new links")
        for note in result.notes:
            print(f"  {note}")
    return 0 if all(result.complete for result in results.values()) else 1


def _names_another_database(settings: Settings) -> bool:
    if "database_url" not in settings.model_fields_set:
        return False
    try:
        url = make_url(settings.database_url)
    except ArgumentError:
        return False
    # Without a name Postgres takes the user's, and ?dbname= would win over the name.
    return url.database not in (None, "", MAIN_DATABASE) and "dbname" not in url.query


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], get_settings()))
