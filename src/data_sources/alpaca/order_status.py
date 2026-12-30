"""How a paper order stands: ask Alpaca, and store what changed. It can only read at Alpaca.

    make paper-order-status ORDER=fathom-...

`check_order` is for the command and for the code that trades, not for agents: they read the stored
rows, never the network (.claude/rules/data-rigor.md).

Its client refuses to send, and nothing here could send, change or cancel an order: that needs
data_sources.alpaca.orders, which this module must not import (Sacred Gate 3). `orders` builds on
the rows and the lookup below, not the other way.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings
from data_sources.alpaca.connection import PaperClient, number, to_alpaca
from data_sources.client import Answer, SourceUnavailable
from data_sources.formats import Source
from data_sources.models import PaperOrder

ORDER_BY_OUR_NUMBER = "/v2/orders:by_client_order_id"
# An unfilled order ends at the close, and it is the only choice for parts of a share. Both from
# Alpaca's documentation. It takes "day" for a whole share; the rest isn't tried.
TIME_IN_FORCE = "day"
NO_SUCH_ORDER = "Alpaca has no order with this number"

# Our own words for what we know. Every other status is Alpaca's.
INTENDED = "intended"
SENDING = "sending"  # stored before every try, so also a killed run shows that it may have sent
UNKNOWN = "unknown"  # sent, but nobody could say whether it arrived
REFUSAL_NOT_CONFIRMED = "refusal not confirmed"  # a later try was refused; an earlier may be there
REFUSED = "refused"  # Alpaca said no, and doesn't have it
CONFLICT = "conflict"  # Alpaca has another order under our number
OURS = (INTENDED, SENDING, UNKNOWN, REFUSAL_NOT_CONFIRMED, REFUSED, CONFLICT)


class OrderConflict(Exception):
    """What Alpaca has under this number doesn't fit what we know. A person has to look at it."""


class UnknownOrder(Exception):
    """This database has no order with that number."""


def _now() -> datetime:
    return datetime.now(tz=UTC)


@dataclass(frozen=True)
class _Order:
    client_order_id: str
    ticker: str
    side: str
    quantity: Decimal
    order_type: str
    limit_price: Decimal | None
    time_in_force: str = TIME_IN_FORCE


class OrderRecords:
    """The stored rows of an order, and the question to Alpaca about it."""

    def __init__(
        self,
        client: PaperClient,
        session_factory: sessionmaker[Session],
        clock: Callable[[], datetime],
    ) -> None:
        self._client = client
        self._session_factory = session_factory
        self._clock = clock

    def _look_up(self, order: _Order) -> PaperOrder:
        """Alpaca's order with our number, stored. Raises NotFound if it has none: it
        answers 404 then, as seen on 2026-12-30. After any other failure `orders` sends nothing."""
        question = {"client_order_id": order.client_order_id}
        answer = self._client.get(ORDER_BY_OUR_NUMBER, question, not_found=NO_SUCH_ORDER)
        return self._store_answer(order, answer)

    @contextmanager
    def _one_at_a_time(self, order: _Order) -> Iterator[None]:
        """A second run for the same decision waits here, then finds the first one's order. The
        lock goes away with the connection, so a killed run leaves nothing locked. The rows are
        stored in transactions of their own."""
        with self._session_factory.begin() as session:
            session.execute(_lock(order, 0))
            yield

    # Rows. Read directly and not through as_of: this acts now, and asks nothing about the past.

    def _rows(self, order: _Order) -> list[PaperOrder]:
        with self._session_factory() as session:
            return list(session.scalars(_rows_of(order.client_order_id)))

    def _store_answer(self, order: _Order, answer: Answer) -> PaperOrder:
        given = _read(answer.data)
        different = [
            name
            for name, value in {**vars(order), "ticker": to_alpaca(order.ticker)}.items()
            if given.pop(name) != value
        ]
        problem = None
        # Fresh rows: another run may have sent it since this one began.
        if not any(row.status == SENDING for row in self._rows(order)):
            # Perhaps restored from a copy, or built anew. The order may look right, but nobody here
            # knows who sent it and when.
            problem = "Alpaca has an order under this number that this database never sent"
        elif different:
            problem = f"Alpaca's order under this number has another {', '.join(different)}"
        if problem:
            self._store(order, CONFLICT, answer, detail=problem)
            raise OrderConflict(problem)
        return self._store(order, given.pop("status"), answer, **given)

    def _store(
        self, order: _Order, status: str, answer: Answer | None = None, **learned: Any
    ) -> PaperOrder:
        """Add what was learned, unless the newest row already says exactly that."""
        news = {"status": status, **learned}
        newest = self._rows(order)[-1]
        if all(getattr(newest, name) == value for name, value in news.items()):
            return newest
        learned_at = answer.fetched_at if answer else self._clock()
        row = PaperOrder(
            **vars(order),
            **news,
            available_at=learned_at,
            fetched_at=learned_at,
            fetch_id=answer.fetch_id if answer else None,
        )
        with self._session_factory.begin() as session:
            session.add(row)
        return self._rows(order)[-1]


class _Unreadable(Exception):
    """Alpaca answered something that isn't an order. The order may exist all the same."""


def _lock(order: _Order, which: int) -> Select:
    """Waits for lock 0 (a whole run) or 1 (noting a try) of this order. Ends with the
    transaction."""
    return select(func.pg_advisory_xact_lock(func.hashtextextended(order.client_order_id, which)))


def _rows_of(client_order_id: str) -> Select:
    return (
        select(PaperOrder)
        .where(PaperOrder.client_order_id == client_order_id)
        .order_by(PaperOrder.id)
    )


def _read(data: Any) -> dict[str, Any]:
    """The parts of Alpaca's order we keep, under our column names."""
    try:
        status, broker_order_id = data["status"], data["id"]
        for text, longest in ((status, 24), (broker_order_id, 64)):
            if not isinstance(text, str) or not 0 < len(text) <= longest:
                raise ValueError(f"not a status or an id: {text!r}")
        if status in OURS:
            raise ValueError(f"a status that only we use: {status}")
        return {
            "client_order_id": data["client_order_id"],
            "ticker": data["symbol"],
            "side": data["side"],
            "quantity": number(data["qty"]),
            "order_type": data["type"],
            "limit_price": _number_or_none(data["limit_price"]),
            "time_in_force": data["time_in_force"],
            "status": status,
            "broker_order_id": broker_order_id,
            "filled_quantity": _number_or_none(data["filled_qty"]),
            "filled_average_price": _number_or_none(data["filled_avg_price"]),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise _Unreadable(f"the answer is not an order: {exc!r}") from None


def _number_or_none(value: Any) -> Decimal | None:
    return None if value is None else number(value)


@dataclass(frozen=True)
class OrderCheck:
    row: PaperOrder  # the newest thing known
    is_new: bool  # whether this check learned it


def check_order(
    settings: Settings,
    session_factory: sessionmaker[Session],
    client_order_id: str,
    clock: Callable[[], datetime] = _now,
) -> OrderCheck:
    """Ask Alpaca how the order stands now, and add a row if that is news.

    Raises UnknownOrder, before asking, for a number that isn't stored here; NotFound if Alpaca has
    no such order; SourceUnavailable without a usable answer. Those store nothing. OrderConflict if
    Alpaca has another order under the number, which is stored, as in `orders`."""
    records = OrderRecords(PaperClient(settings, session_factory), session_factory, clock)
    history = order_history(session_factory, client_order_id)
    if not history:
        raise UnknownOrder(f"no order {client_order_id} in this database")
    # The first row is what we wanted. Every later one repeats it.
    order = _Order(**{field.name: getattr(history[0], field.name) for field in fields(_Order)})
    # Not while the same order is being sent: an older answer could be stored after a newer one.
    with records._one_at_a_time(order):
        before = records._rows(order)[-1]
        try:
            row = records._look_up(order)
        except _Unreadable as exc:
            raise SourceUnavailable(Source.ALPACA, str(exc)) from None
    return OrderCheck(row, is_new=row.id != before.id)


def order_history(session_factory: sessionmaker[Session], client_order_id: str) -> list[PaperOrder]:
    """Every row about the order, oldest first."""
    with session_factory() as session:
        return list(session.scalars(_rows_of(client_order_id)))
