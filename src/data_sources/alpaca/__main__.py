"""Read from Alpaca by hand and store it, in the database from DATABASE_URL:

  python -m data_sources.alpaca quotes ORCL JPM
  python -m data_sources.alpaca positions

There is no command for orders.
"""

import argparse
import sys
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings, get_settings
from core.db import get_engine
from data_sources.alpaca.connection import DataClient, NotPaper, PaperClient
from data_sources.alpaca.positions import fetch_positions, holdings
from data_sources.alpaca.quotes import fetch_quotes
from data_sources.as_of import LiveReader
from data_sources.client import SourceUnavailable


def main(argv: list[str], settings: Settings, session_factory: sessionmaker[Session]) -> int:
    parser = argparse.ArgumentParser(prog="python -m data_sources.alpaca")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("quotes").add_argument("tickers", nargs="+")
    commands.add_parser("positions")
    arguments = parser.parse_args(argv)
    try:
        if arguments.command == "quotes":
            return _quotes(arguments.tickers, settings, session_factory)
        return _positions(settings, session_factory)
    except (SourceUnavailable, NotPaper) as exc:
        print(exc)
        return 1


def _quotes(tickers: list[str], settings: Settings, session_factory: sessionmaker[Session]) -> int:
    readings = fetch_quotes(tickers, session_factory, DataClient(settings, session_factory))
    for ticker, reading in readings.items():
        quote = reading.quote
        if quote is None:
            print(ticker, "missing:", *reading.notes)
            continue
        print(
            f"{ticker} {quote.feed}: buying {quote.bid_price} x {quote.bid_size}, "
            f"selling {quote.ask_price} x {quote.ask_size}, at {quote.available_at}",
            *reading.notes,
            sep="; ",
        )
    return 1 if any(reading.quote is None for reading in readings.values()) else 0


def _positions(settings: Settings, session_factory: sessionmaker[Session]) -> int:
    fetch_positions(session_factory, PaperClient(settings, session_factory))
    with session_factory() as session:
        owned = holdings(LiveReader(session, datetime.now(tz=UTC)), max_age=timedelta(minutes=1))
    print(f"{len(owned.positions)} positions at {owned.fetched_at}", *owned.notes, sep="; ")
    for position in owned.positions:
        print(position.ticker, position.quantity, "bought at", position.average_entry_price)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], get_settings(), sessionmaker(bind=get_engine())))
