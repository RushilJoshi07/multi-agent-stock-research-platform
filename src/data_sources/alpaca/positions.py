"""What the paper account owns: ask Alpaca and store it, and read it back as of a moment.

"Owns nothing" and "no answer" lead to different trades, so they never look the same: the first is
Holdings without positions, the second raises SourceUnavailable.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from data_sources.alpaca.connection import PaperClient, from_alpaca, number
from data_sources.as_of import BacktestReader, LiveReader, latest_fetch, live_rows
from data_sources.client import Answer, SourceUnavailable
from data_sources.formats import Outcome, Source
from data_sources.models import PositionSnapshot

# Seen in a real answer: only [], for an account that owns nothing. NOT CONFIRMED: the fields of a
# position, which come from Alpaca's documentation.
POSITIONS = "/v2/positions"
LONGEST_TICKER = 16


@dataclass(frozen=True)
class Holdings:
    fetched_at: datetime  # when Alpaca said so. Trades since then are not in it.
    age: timedelta  # at the reader's moment
    positions: tuple[PositionSnapshot, ...]
    notes: tuple[str, ...] = ()


def fetch_positions(session_factory: sessionmaker[Session], client: PaperClient) -> int:
    """Ask, store, and return how many positions there are. Raises SourceUnavailable if there is no
    usable answer."""
    # Only [] means "owns nothing". {} or null is an answer nobody understands.
    answer = client.get(POSITIONS, is_empty=lambda data: data == [])
    return store_positions(answer, session_factory)


def store_positions(answer: Answer, session_factory: sessionmaker[Session]) -> int:
    """All of them or none: a list without one of the positions would be wrong."""
    try:
        rows = [_read(given) for given in _checked_list(answer.data)]
        if len({row["ticker"] for row in rows}) < len(rows):
            raise ValueError("the same ticker twice")
    except ValueError as exc:
        # source_fetches says "ok" for this request. Without rows it is read as "no answer" below.
        raise SourceUnavailable(Source.ALPACA, f"the positions could not be read: {exc}") from None
    # When a position was opened isn't in the answer, so it counts as known from the fetch on.
    times = {
        "available_at": answer.fetched_at,
        "fetched_at": answer.fetched_at,
        "fetch_id": answer.fetch_id,
    }
    if rows:
        with session_factory.begin() as session:
            session.execute(
                insert(PositionSnapshot)
                .values([{**row, **times} for row in rows])
                .on_conflict_do_nothing(index_elements=["fetch_id", "ticker"])
            )
    return len(rows)


def holdings(reader: LiveReader | BacktestReader, *, max_age: timedelta) -> Holdings:
    """What was known at the reader's moment, from the last answer before it. Raises
    SourceUnavailable if there was none, if it is older than `max_age`, or if its positions weren't
    stored yet."""
    fetch = reader.session.scalar(
        latest_fetch(reader.at, Source.ALPACA, POSITIONS, Outcome.OK, Outcome.EMPTY)
    )
    if fetch is None:
        raise SourceUnavailable(Source.ALPACA, f"no answer about positions before {reader.at}")
    age = reader.at - fetch.fetched_at
    if age > max_age:
        raise SourceUnavailable(
            Source.ALPACA, f"the last answer about positions is {age} old, older than {max_age}"
        )
    notes = ()
    last = reader.session.scalar(latest_fetch(reader.at, Source.ALPACA, POSITIONS))
    if last.id != fetch.id:
        notes = (f"a later question failed, at {last.fetched_at}: {last.error}",)
    if fetch.outcome == Outcome.EMPTY:
        return Holdings(fetch.fetched_at, age, (), notes)

    position = reader.rows(PositionSnapshot)
    visible = reader.session.scalars(
        select(position).where(position.fetch_id == fetch.id).order_by(position.ticker)
    ).all()
    # Each row is stored a few microseconds after the one before. The table a day later has them
    # all, and is used only to see whether some are still missing at the reader's moment.
    complete = live_rows(PositionSnapshot, reader.at + timedelta(days=1))
    total = reader.session.scalar(
        select(func.count()).select_from(complete).where(complete.fetch_id == fetch.id)
    )
    if not visible or len(visible) < total:
        raise SourceUnavailable(
            Source.ALPACA, f"the positions fetched at {fetch.fetched_at} were not stored yet"
        )
    return Holdings(fetch.fetched_at, age, tuple(visible), notes)


def _checked_list(data: Any) -> list[dict[str, Any]]:
    if not isinstance(data, list) or not all(isinstance(given, dict) for given in data):
        raise ValueError("not a list of positions")
    return data


def _read(given: dict[str, Any]) -> dict[str, Any]:
    symbol, side = given.get("symbol"), given.get("side")
    if not isinstance(symbol, str) or not 0 < len(symbol) <= LONGEST_TICKER:
        raise ValueError(f"not a ticker: {symbol!r}")
    quantity = number(given.get("qty"))
    if side not in ("long", "short") or quantity == 0:
        raise ValueError(f"{symbol}: neither long nor short")
    # A short position is a debt of shares: always stored below zero. Alpaca's documentation
    # doesn't say whether its number already has the minus sign.
    quantity = abs(quantity) if side == "long" else -abs(quantity)
    value = given.get("market_value")
    return {
        "ticker": from_alpaca(symbol),
        "quantity": quantity,
        "average_entry_price": number(given.get("avg_entry_price")),
        "market_value": None if value is None else number(value),
    }
