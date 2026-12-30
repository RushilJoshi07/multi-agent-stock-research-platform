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
only Alpaca can prevent a second order, by refusing a number it knows. It does: a number repeated
half a second after its order was refused on 2026-12-30, with HTTP 422, code 40010001,
"client_order_id must be unique". Not tried: whether it still does once that order has ended.

The rows and the question to Alpaca are in order_status, which can't send.
"""

import re
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings
from data_sources.alpaca.connection import PaperClient, to_alpaca
from data_sources.alpaca.order_status import (
    CONFLICT,
    INTENDED,
    OURS,
    REFUSAL_NOT_CONFIRMED,
    REFUSED,
    SENDING,
    UNKNOWN,
    OrderConflict,
    OrderRecords,
    _lock,
    _now,
    _Order,
    _rows_of,
    _Unreadable,
)
from data_sources.alpaca.order_status import ORDER_BY_OUR_NUMBER as ORDER_BY_OUR_NUMBER
from data_sources.client import NotFound, SourceClient, SourceUnavailable
from data_sources.models import PaperOrder

ORDERS = "/v2/orders"
# Long enough for a request that timed out here to arrive there, or never. A guess, not measured.
WAIT_BEFORE_SENDING_AGAIN = timedelta(minutes=10)


class OrderUnclear(Exception):
    """Nobody knows whether the order arrived, or will. Call again with the same decision, later."""


class OrderRefused(Exception):
    """Alpaca refused the order. The same decision is never sent again."""


class _OrderClient(PaperClient):
    send = SourceClient.send


class PaperOrders(OrderRecords):
    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        clock: Callable[[], datetime] = _now,
    ) -> None:
        # Raises NotPaper unless the settings name the paper account, exactly.
        super().__init__(_OrderClient(settings, session_factory), session_factory, clock)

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
            rows = list(session.scalars(_rows_of(order.client_order_id)))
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


def _is_refusal(problem: Exception) -> bool:
    """Whether Alpaca said no to this request. "Too many requests", a timeout and a server error
    leave it open. So does a wrong key, but the lookup fails then as well. Seen in a real answer:
    422, for a repeated number. Not seen: 403 (no money, from the documentation)."""
    status = getattr(problem, "http_status", None)
    return status is not None and 400 <= status < 500 and status not in (408, 429)
