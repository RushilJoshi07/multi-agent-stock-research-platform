"""The latest quotes, from one exchange (IEX). Stored first, then read back and returned, so nobody
can use a quote that isn't in the database.

A quote can look wrong and still be what the exchange said. It is stored as it came, with a note.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from core.market_calendar import NEW_YORK, is_session
from data_sources.alpaca.connection import DataClient, number, to_alpaca
from data_sources.client import Answer, SourceUnavailable
from data_sources.formats import Source
from data_sources.models import Quote

LATEST_QUOTES = "/v2/stocks/quotes/latest"
FEED = "IEX"
OPENS = time(9, 30)  # in New York, on every trading day
# The year 1 is how many programs write "no time". Not seen from Alpaca so far.
OLDEST_POSSIBLE = datetime(2000, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class QuoteReading:
    ticker: str
    quote: Quote | None  # the stored row, or None if there is no quote; the notes say why
    notes: tuple[str, ...] = ()


def fetch_quotes(
    tickers: Iterable[str], session_factory: sessionmaker[Session], client: DataClient
) -> dict[str, QuoteReading]:
    """One reading for every ticker asked for. Raises SourceUnavailable if Alpaca doesn't answer."""
    tickers = sorted(set(tickers))
    if not tickers:
        return {}
    answer = client.get(
        LATEST_QUOTES,
        {"symbols": ",".join(map(to_alpaca, tickers)), "feed": FEED.lower()},
        is_empty=lambda data: isinstance(data, dict) and data.get("quotes") == {},
    )
    return store_quotes(tickers, answer, session_factory)


def store_quotes(
    tickers: Iterable[str], answer: Answer, session_factory: sessionmaker[Session]
) -> dict[str, QuoteReading]:
    given = answer.data.get("quotes") if isinstance(answer.data, dict) else None
    if not isinstance(given, dict):
        raise SourceUnavailable(Source.ALPACA, "the answer has no list of quotes")

    ids: dict[str, int] = {}
    missing: dict[str, str] = {}
    with session_factory.begin() as session:
        for ticker in tickers:
            if to_alpaca(ticker) not in given:
                missing[ticker] = "Alpaca gave no quote for this ticker"
                continue
            try:
                values = _read(given[to_alpaca(ticker)])
            except ValueError as exc:
                missing[ticker] = f"the quote could not be read: {exc}"
                continue
            ids[ticker] = _store(session, ticker, values, answer)

    with session_factory() as session:
        stored = {
            quote.id: quote
            for quote in session.scalars(select(Quote).where(Quote.id.in_(ids.values())))
        }
    return {
        ticker: QuoteReading(ticker, None, (missing[ticker],))
        if ticker in missing
        else QuoteReading(
            ticker, stored[ids[ticker]], notes(stored[ids[ticker]], answer.fetched_at)
        )
        for ticker in tickers
    }


def notes(quote: Quote, at: datetime) -> tuple[str, ...]:
    """What a reader at `at` has to know before using this quote."""
    found = []
    quoted_at = quote.available_at.astimezone(NEW_YORK)
    opened = _last_opening(at)
    if quoted_at < opened:
        found.append(
            f"old: the quote is from {quoted_at:%Y-%m-%d %H:%M} New York time, "
            f"and the exchange has opened since ({opened:%Y-%m-%d %H:%M})"
        )
    if quote.bid_price is None:
        found.append("nobody was buying")
    if quote.ask_price is None:
        found.append("nobody was selling")
    if None not in (quote.bid_price, quote.ask_price) and quote.bid_price > quote.ask_price:
        found.append("crossed: the buying price is above the selling price")
    return tuple(found)


def _last_opening(at: datetime) -> datetime:
    """The last time the exchange opened, at or before `at`."""
    now = at.astimezone(NEW_YORK)
    day = now.date() if now.time() >= OPENS else now.date() - timedelta(days=1)
    while not is_session(day):
        day -= timedelta(days=1)
    return datetime.combine(day, OPENS, tzinfo=NEW_YORK)


def _read(given: Any) -> dict[str, Any]:
    if not isinstance(given, dict):
        raise ValueError("not a quote")
    bid_price, bid_size = _side(given.get("bp"), given.get("bs"))
    ask_price, ask_size = _side(given.get("ap"), given.get("as"))
    return {
        "available_at": _moment(given.get("t")),
        "bid_price": bid_price,
        "bid_size": bid_size,
        "ask_price": ask_price,
        "ask_size": ask_size,
    }


def _side(price: Any, size: Any) -> tuple[Decimal | None, int | None]:
    price = number(price)
    if price < 0:
        raise ValueError(f"a price below zero: {price}")
    if price == 0:  # taken to mean that nobody is there; not seen in a real answer yet
        return None, None
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise ValueError(f"not a size: {size!r}")
    return price, size


def _moment(text: Any) -> datetime:
    """The time has nanoseconds and the database microseconds. Rounded up, because rounded down it
    would be earlier than the quote."""
    if not isinstance(text, str):
        raise ValueError("no time")
    moment = datetime.fromisoformat(text)
    if moment.utcoffset() is None or moment < OLDEST_POSSIBLE:
        raise ValueError(f"not a usable time: {text}")
    fraction = text.partition(".")[2].rstrip("Zz").partition("+")[0].partition("-")[0]
    if fraction[6:].strip("0"):
        moment += timedelta(microseconds=1)
    return moment


def _store(session: Session, ticker: str, values: dict[str, Any], answer: Answer) -> int:
    """The number of the row with exactly this quote, new or already there. Until somebody quotes
    again, Alpaca repeats the last one."""
    same = {"ticker": ticker, "feed": FEED, **values}
    # The model itself: this asks what is in the table, not what was known at some moment.
    stored = session.scalar(
        select(Quote.id).where(
            *(getattr(Quote, name).is_not_distinct_from(value) for name, value in same.items())
        )
    )
    if stored is not None:
        return stored
    row = Quote(**same, fetched_at=answer.fetched_at, fetch_id=answer.fetch_id)
    session.add(row)
    session.flush()
    return row.id
