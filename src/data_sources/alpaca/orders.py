"""Send one paper order. The only module that can, and no agent code may import it (Sacred Gate 3).

It decides nothing: plain code hands over a finished order. It can't cancel or change one either.

The danger is buying twice. A request can time out and still arrive, even minutes later. So every
order carries a number made from the decision it belongs to, and the order of work is fixed:
1. store "intended";
2. ask Alpaca for the number, always. If it has the order, store its answer and stop. If this
   database never sent one, the order is somebody else's: OrderConflict;
3. if a try was made in the last WAIT_BEFORE_SENDING_AGAIN, stop: it may still be on its way;
4. store "sending", then send once. The checks and this row are one step with a lock of its own;
5. store what Alpaca says. No clear answer: ask for the number, and if that doesn't help either,
   store "unknown" and raise OrderUnclear. The next call starts at 2.

What this guarantees: within the wait, one decision leads to at most one request, also after a kill.
After the wait it can be sent again with the same number. If the first request arrives later still,
only Alpaca can prevent a second order, by refusing a number it knows. NOT CONFIRMED: its
documentation calls the number unique, but doesn't say what happens to a repeated one.
"""

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings
from data_sources.alpaca.connection import PaperClient, number, to_alpaca
from data_sources.client import Answer, NotFound, SourceClient, SourceUnavailable
from data_sources.models import PaperOrder

ORDERS = "/v2/orders"
ORDER_BY_OUR_NUMBER = "/v2/orders:by_client_order_id"
# An unfilled order ends at the close, and it is the only choice for parts of a share. Both from
# Alpaca's documentation, neither tried.
TIME_IN_FORCE = "day"
# Long enough for a request that timed out here to arrive there, or never. A guess, not measured.
WAIT_BEFORE_SENDING_AGAIN = timedelta(minutes=10)

# Our own words for what we know. Every other status is Alpaca's.
INTENDED = "intended"
SENDING = "sending"  # stored before every try, so also a killed run shows that it may have sent
UNKNOWN = "unknown"  # sent, but nobody could say whether it arrived
REFUSAL_NOT_CONFIRMED = "refusal not confirmed"  # a later try was refused; an earlier may be there
REFUSED = "refused"  # Alpaca said no, and doesn't have it
CONFLICT = "conflict"  # Alpaca has another order under our number
OURS = (INTENDED, SENDING, UNKNOWN, REFUSAL_NOT_CONFIRMED, REFUSED, CONFLICT)


class OrderUnclear(Exception):
    """Nobody knows whether the order arrived, or will. Call again with the same decision, later."""


class OrderRefused(Exception):
    """Alpaca refused the order. The same decision is never sent again."""


class OrderConflict(Exception):
    """What Alpaca has under this number doesn't fit what we know. A person has to look at it."""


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


class _OrderClient(PaperClient):
    send = SourceClient.send


class PaperOrders:
    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        clock: Callable[[], datetime] = _now,
    ) -> None:
        # Raises NotPaper unless the settings name the paper account, exactly.
        self._client = _OrderClient(settings, session_factory)
        self._session_factory = session_factory
        self._clock = clock

    def place(
        self,
        decision_id: UUID,
        ticker: str,
        side: str,
        quantity: Decimal | int,
        order_type: str,
        limit_price: Decimal | int | None = None,
    ) -> PaperOrder:
        """Send this order, unless it was sent before, and return the stored row with Alpaca's
        answer. One decision is one order: a decision about two stocks needs two ids. The id is a
        random UUID, so it can't come up again in another database that uses the same account.

        Raises OrderUnclear, OrderRefused or OrderConflict, and ValueError for an order that makes
        no sense, before anything is stored or sent.
        """
        order = _checked(decision_id, ticker, side, quantity, order_type, limit_price)
        try:
            with self._one_at_a_time(order):
                self._intend(order)
                known = len(self._rows(order))
                try:
                    return self._look_up(order)
                except NotFound:
                    first = self._note_the_try(order, known)
                except (SourceUnavailable, _Unreadable) as exc:
                    raise OrderUnclear(
                        f"nothing sent by this call, because the check failed: {exc}"
                    ) from exc
                return self._send(order, first)
        except SQLAlchemyError as exc:
            # Also before anything is sent: an earlier call may have sent it, and a plain database
            # error would look as if there were no order.
            raise OrderUnclear(
                f"the database failed, so this call can't say whether there is an order: "
                f"{type(exc).__name__}"
            ) from exc

    def _note_the_try(self, order: _Order, known: int) -> bool:
        """Alpaca says it doesn't have the order. Check with fresh rows that it may be sent, and
        store "sending", in one step. Returns whether this is the first try.

        The outer lock isn't enough here. It hangs on a connection that waits while Alpaca answers,
        and if Postgres restarts meanwhile, another run gets in. So this step has a lock of its own,
        in the transaction that writes the row."""
        with self._session_factory.begin() as session:
            session.execute(_lock(order, 1))
            rows = list(session.scalars(_rows_of(order)))
            if len(rows) != known:
                raise OrderUnclear(
                    "nothing sent by this call: another run worked on this decision meanwhile, so "
                    "Alpaca's answer may be out of date"
                )
            self._check_that_it_may_be_sent(order, rows)
            first = not any(row.status == SENDING for row in rows)
            now = self._clock()
            session.add(PaperOrder(**vars(order), status=SENDING, available_at=now, fetched_at=now))
        return first

    def _check_that_it_may_be_sent(self, order: _Order, rows: list[PaperOrder]) -> None:
        """Raises unless it is safe to send an order that Alpaca says it doesn't have."""
        for row in rows:
            if row.status == REFUSED:
                raise OrderRefused(row.detail)
            if row.status == CONFLICT:
                raise OrderConflict(row.detail)
            if row.status not in OURS:
                raise OrderConflict(
                    f'Alpaca said "{row.status}" before and now doesn\'t have the order'
                )
        tries = [row for row in rows if row.status == SENDING]
        if not tries:
            return
        # Also stops here if our clock went back since then.
        if self._clock() - tries[-1].available_at < WAIT_BEFORE_SENDING_AGAIN:
            raise OrderUnclear(
                f"nothing sent by this call: the try at {tries[-1].available_at} may still be on "
                "its way"
            )
        if rows[-1].status == REFUSAL_NOT_CONFIRMED:
            self._store(order, REFUSED, detail=rows[-1].detail)
            raise OrderRefused(rows[-1].detail)

    def _send(self, order: _Order, first: bool) -> PaperOrder:
        body = {
            "client_order_id": order.client_order_id,
            "symbol": to_alpaca(order.ticker),
            "side": order.side,
            "qty": _plain(order.quantity),
            "type": order.order_type,
            "time_in_force": order.time_in_force,
        }
        if order.limit_price is not None:
            body["limit_price"] = _plain(order.limit_price)
        try:
            return self._store_answer(order, self._client.send(ORDERS, body))
        except (SourceUnavailable, _Unreadable) as exc:
            problem = exc

        # Also after a refusal: Alpaca may refuse the number because it already has the order.
        detail, status = str(problem), UNKNOWN
        try:
            return self._look_up(order)
        except NotFound as exc:
            detail = f"{detail}; asked for the number: {exc}"
            if _is_refusal(problem):
                # After an earlier try, no refusal is clear. That order may have arrived late and
                # tied up the money, or the number, while the lookup doesn't show it yet.
                status = REFUSED if first else REFUSAL_NOT_CONFIRMED
        except (SourceUnavailable, _Unreadable) as exc:
            detail = f"{detail}; asked for the number: {exc}"
        self._store(order, status, detail=detail)
        raise (OrderRefused if status == REFUSED else OrderUnclear)(detail)

    def _look_up(self, order: _Order) -> PaperOrder:
        """Alpaca's order with our number, stored. Raises NotFound if it has none. NOT CONFIRMED:
        that it answers 404 then; its documentation doesn't say. Any other answer sends nothing."""
        question = {"client_order_id": order.client_order_id}
        answer = self._client.get(ORDER_BY_OUR_NUMBER, question)
        return self._store_answer(order, answer)

    @contextmanager
    def _one_at_a_time(self, order: _Order) -> Iterator[None]:
        """A second run for the same decision waits here, then finds the first one's order. The
        lock goes away with the connection, so a killed run leaves nothing locked. The rows are
        stored in transactions of their own."""
        with self._session_factory.begin() as session:
            session.execute(_lock(order, 0))
            yield

    # Rows. Read directly and not through as_of: this module acts now, and asks nothing about the
    # past.

    def _intend(self, order: _Order) -> None:
        """Store the intention, or check that the one already there is for the same order."""
        now = self._clock()
        new = (
            insert(PaperOrder)
            .values(**vars(order), status=INTENDED, available_at=now, fetched_at=now)
            .on_conflict_do_nothing()
        )
        with self._session_factory.begin() as session:
            session.execute(new)
        intended = next(row for row in self._rows(order) if row.status == INTENDED)
        wanted = vars(order).items()
        different = [name for name, value in wanted if getattr(intended, name) != value]
        if different:
            raise OrderConflict(f"this decision already has another order: {', '.join(different)}")

    def _rows(self, order: _Order) -> list[PaperOrder]:
        with self._session_factory() as session:
            return list(session.scalars(_rows_of(order)))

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


def _rows_of(order: _Order) -> Select:
    return (
        select(PaperOrder)
        .where(PaperOrder.client_order_id == order.client_order_id)
        .order_by(PaperOrder.id)
    )


def client_order_id(decision_id: UUID) -> str:
    """The same decision always gives the same number. 43 characters; the column holds 48."""
    return f"fathom-{decision_id}"


def _checked(
    decision_id: UUID,
    ticker: str,
    side: str,
    quantity: Decimal | int,
    order_type: str,
    limit_price: Decimal | int | None,
) -> _Order:
    # Versions 4 and 7 are random. The others are made from something, which can come up again.
    if not isinstance(decision_id, UUID) or decision_id.version not in (4, 7):
        raise ValueError(f"the decision id must be a random UUID, got {decision_id!r}")
    if not isinstance(ticker, str) or not re.fullmatch(r"[A-Z][A-Z0-9-]{0,15}", ticker):
        raise ValueError(f"not a ticker: {ticker!r}")
    if side not in ("buy", "sell"):
        raise ValueError(f"not a side: {side!r}")
    if order_type not in ("market", "limit"):
        raise ValueError(f"not an order type: {order_type!r}")
    if (order_type == "limit") != (limit_price is not None):
        raise ValueError("a limit order needs a limit price, and a market order can't have one")
    quantity = _positive("quantity", quantity, decimals=9)
    if limit_price is not None:
        limit_price = _positive("limit price", limit_price, decimals=4)
        # From Alpaca's documentation, not tried. Refused here, not rounded: nobody decided on a
        # rounded price.
        if limit_price >= 1 and limit_price != round(limit_price, 2):
            raise ValueError(f"a limit price from 1 dollar on has whole cents, got {limit_price}")
    return _Order(client_order_id(decision_id), ticker, side, quantity, order_type, limit_price)


def _positive(name: str, value: Decimal | int, decimals: int) -> Decimal:
    # No float: 0.1 + 0.2 shares would be sent as 0.30000000000000004.
    if isinstance(value, bool) or not isinstance(value, Decimal | int):
        raise ValueError(f"the {name} must be a Decimal or a whole number, got {value!r}")
    value = Decimal(value)
    if not value.is_finite() or not 0 < value < 10**9:
        raise ValueError(f"the {name} must be above zero and below a billion, got {value}")
    if value != round(value, decimals):
        raise ValueError(f"the {name} has more than {decimals} decimals: {value}")
    return value


def _plain(value: Decimal) -> str:
    return f"{value:f}"  # never 1E+2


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


def _is_refusal(problem: Exception) -> bool:
    """Whether Alpaca said no to this request. "Too many requests", a timeout and a server error
    leave it open. So does a wrong key, but the lookup fails then as well. NOT CONFIRMED on a real
    answer: the documentation names 403 (no money) and 422 (not understood)."""
    status = getattr(problem, "http_status", None)
    return status is not None and 400 <= status < 500 and status not in (408, 429)
