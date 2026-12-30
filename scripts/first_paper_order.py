"""Send a paper order, and see two things Alpaca's documentation doesn't say. Done once, by the user
on 2026-12-30: the repeated number was refused, and the unknown one answered 404. Running it again
sends another order.

Only a person runs this:

    make first-paper-order

It asks for "yes" first, and then:
1. sends an order to the paper account, with play money: buy 1 ORCL at 50 dollars or less. The
   share costs far more, so it should not be filled, and it should end when the market next closes;
2. shows the order as it is stored in the database fathom_phase2;
3. sends the same order with the same number again. Alpaca should refuse it;
4. asks Alpaca for an order number that doesn't exist. It should answer 404.

`data_sources.alpaca.orders` never sends a number twice, so step 3 goes around it here, once. It
stands outside src/, so no agent code can import it. It can't cancel an order: that is done on
Alpaca's website.
"""

import sys
import uuid
from collections.abc import Callable
from decimal import Decimal

from sqlalchemy import make_url, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings, get_settings
from core.db import make_engine
from data_sources.alpaca.connection import NotPaper, PaperClient
from data_sources.alpaca.order_status import (
    NO_SUCH_ORDER,
    ORDER_BY_OUR_NUMBER,
    TIME_IN_FORCE,
    OrderConflict,
)
from data_sources.alpaca.orders import (
    ORDERS,
    OrderRefused,
    OrderUnclear,
    PaperOrders,
    client_order_id,
)
from data_sources.client import NotFound, SourceClient, SourceUnavailable
from data_sources.models import PaperOrder

DATABASE = "fathom_phase2"
TICKER, SIDE, QUANTITY, KIND, LIMIT = "ORCL", "buy", 1, "limit", Decimal(50)
LOOK = "Look at the orders on Alpaca's website."
SHOWN = (
    *("id", "status", "ticker", "side", "quantity", "order_type", "limit_price", "time_in_force"),
    *("filled_quantity", "filled_average_price", "broker_order_id", "detail", "available_at"),
)


class _Repeater(PaperClient):
    """Can send, unlike PaperClient. The check for the paper account stays."""

    send = SourceClient.send


def typed(prompt: str) -> str:
    """What a person types. Nothing if the text comes from a file or another program."""
    return input(prompt) if sys.stdin.isatty() else ""


def main(
    settings: Settings, session_factory: sessionmaker[Session], ask: Callable[[str], str] = typed
) -> int:
    try:
        orders, client = (
            PaperOrders(settings, session_factory),
            _Repeater(settings, session_factory),
        )
    except NotPaper as exc:
        print(f"Nothing was sent: {exc}")
        return 1
    print(f"Paper account, play money: {SIDE} {QUANTITY} {TICKER} at {LIMIT} dollars or less.")
    print("Then the same number once more. If Alpaca takes it twice, there are two such orders.")
    if ask('Type "yes" to send it: ') != "yes":
        print("Nothing was sent.")
        return 1

    decision = uuid.uuid4()
    number = client_order_id(decision)
    print(f"\n1. Sending order {number}")
    problem = None
    try:
        orders.place(decision, TICKER, SIDE, QUANTITY, KIND, LIMIT)
    except (OrderRefused, OrderUnclear, OrderConflict) as exc:
        problem = f"{type(exc).__name__}: {exc}"
    print("\n2. As stored, oldest row first")
    try:
        _show(session_factory, number)
    except SQLAlchemyError as exc:
        problem = problem or f"the database failed: {type(exc).__name__}"
    if problem:
        print(f"\nStopped, and not sent again. {problem}")
        print(LOOK)
        return 1
    # Both, also if the first one goes wrong.
    results = [_send_again(client, number), _look_up_a_stranger(client)]
    print("\nIt should end when the market next closes. To end it earlier, use Alpaca's website.")
    print(f"After that, see how it ended: make paper-order-status ORDER={number}")
    return 0 if all(results) else 1


def _show(session_factory: sessionmaker[Session], number: str) -> None:
    with session_factory() as session:
        query = select(PaperOrder).where(PaperOrder.client_order_id == number)
        for row in session.scalars(query.order_by(PaperOrder.id)):
            given = ((name, getattr(row, name)) for name in SHOWN)
            print("  " + ", ".join(f"{name}={value}" for name, value in given if value is not None))


def _send_again(client: _Repeater, number: str) -> bool:
    print("\n3. The same order with the same number again")
    body = {
        "client_order_id": number,
        "symbol": TICKER,
        "side": SIDE,
        "qty": str(QUANTITY),
        "type": KIND,
        "time_in_force": TIME_IN_FORCE,
        "limit_price": str(LIMIT),
    }
    try:
        answer = client.send(ORDERS, body)
    except SourceUnavailable as exc:
        if exc.http_status == 422 and "client_order_id" in exc.reason:
            print(f"  Alpaca refused the repeated number: {exc.reason}")
            return True
        print(f"  NOT CLEAR whether the number was the reason, or whether it arrived: {exc.reason}")
        print(f"  {LOOK}")
        return False
    except SQLAlchemyError as exc:
        # The database is written to after Alpaca has answered.
        print(f"  NOT CLEAR, because the database failed ({type(exc).__name__}). There may be two.")
        print(f"  {LOOK}")
        return False
    second = answer.data.get("id") if isinstance(answer.data, dict) else None
    print(f"  Alpaca ACCEPTED it. Its own number for this one: {second}")
    print("  If that differs from broker_order_id above, there are TWO ORDERS now.")
    print("  Cancel both on Alpaca's website.")
    return False


def _look_up_a_stranger(client: PaperClient) -> bool:
    number = client_order_id(uuid.uuid4())
    print(f"\n4. Asking for a number that doesn't exist, {number}")
    try:
        question = {"client_order_id": number}
        answer = client.get(ORDER_BY_OUR_NUMBER, question, not_found=NO_SUCH_ORDER)
    except NotFound:
        print("  Alpaca answered 404, as the code expects.")
        return True
    except SourceUnavailable as exc:
        print(f"  Not a 404, and the code expects one: {exc.reason}")
        return False
    except SQLAlchemyError as exc:
        print(f"  No result, because the database failed ({type(exc).__name__}).")
        return False
    print(f"  Not a 404, and the code expects one. It answered: {str(answer.data)[:300]}")
    return False


def sessions(settings: Settings) -> sessionmaker[Session]:
    url = make_url(settings.database_url).set(database=DATABASE)
    return sessionmaker(bind=make_engine(url))


if __name__ == "__main__":
    sys.exit(main(get_settings(), sessions(get_settings())))
