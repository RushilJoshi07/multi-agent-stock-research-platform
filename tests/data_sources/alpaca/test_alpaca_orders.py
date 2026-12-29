"""Paper orders, against a made-up broker. Nothing here, or anywhere else, sends a real one.

The shape of an order comes from Alpaca's public documentation (Create an Order). Not documented
there, and so assumed: that a lookup for an unknown number answers 404, and that a number used twice
is refused. The tests with SloppyBroker don't rely on the second.
"""

import threading
from datetime import UTC, datetime
from decimal import Decimal

import pytest
import requests
from sqlalchemy import event, func, select

from data_sources.alpaca import orders as orders_module
from data_sources.alpaca.orders import (
    OrderConflict,
    OrderRefused,
    OrderUnclear,
    PaperOrders,
    client_order_id,
)
from data_sources.models import PaperOrder, SourceFetch

ORDER = ("decision-1", "ORCL", "buy", 3, "limit", Decimal("10.50"))
OUR_ID = client_order_id("decision-1")


class SloppyBroker:
    """Takes every order it gets, also with a number it knows. So only our code can prevent two."""

    def __init__(self) -> None:
        self.orders: list[dict] = []
        self.calls: list[str] = []
        # What happens to the next requests: "lost", "answer lost", a (status, data) reply, or None.
        self.trouble: list = []

    def request(self, method: str, url: str, **kwargs) -> requests.Response:
        self.calls.append(method)
        assert url.startswith("https://paper-api.alpaca.markets/v2/orders")
        trouble = self.trouble.pop(0) if self.trouble else None
        if trouble == "lost":
            raise requests.ConnectionError("lost")
        if isinstance(trouble, tuple):
            return reply(*trouble)
        answer = self.take(kwargs["json"]) if method == "POST" else self.find(kwargs["params"])
        if trouble == "answer lost":
            raise requests.Timeout("slow")
        return answer

    def take(self, body: dict) -> requests.Response:
        self.orders.append(order_from(body, len(self.orders)))
        return reply(200, self.orders[-1])

    def find(self, params: dict) -> requests.Response:
        wanted = params["client_order_id"]
        for order in self.orders:
            if order["client_order_id"] == wanted:
                return reply(200, order)
        return reply(404, {"message": "order not found"})


class StrictBroker(SloppyBroker):
    """Refuses a number it knows."""

    def take(self, body: dict) -> requests.Response:
        if any(order["client_order_id"] == body["client_order_id"] for order in self.orders):
            return reply(422, {"message": "client_order_id must be unique"})
        return super().take(body)


def reply(status: int, data) -> requests.Response:
    made = requests.Response()
    made.status_code = status
    made._content = requests.compat.json.dumps(data).encode()
    return made


def order_from(body: dict, number: int) -> dict:
    return {
        "id": f"00000000-0000-0000-0000-{number:012}",
        "created_at": "2026-12-29T15:00:00.123456789Z",
        "asset_class": "us_equity",
        "notional": None,
        "filled_qty": "0",
        "filled_avg_price": None,
        "order_class": "",
        "order_type": body["type"],
        "limit_price": None,
        "stop_price": None,
        "status": "accepted",
        "extended_hours": False,
        "legs": None,
        **body,
    }


@pytest.fixture
def broker(monkeypatch: pytest.MonkeyPatch, sleeps) -> SloppyBroker:
    made = SloppyBroker()
    monkeypatch.setattr(requests, "request", made.request)
    return made


@pytest.fixture
def place(settings, session_factory):
    def place(*order):
        return PaperOrders(settings, session_factory).place(*(order or ORDER))

    return place


def statuses(session_factory) -> list[str]:
    with session_factory() as session:
        return list(session.scalars(select(PaperOrder.status).order_by(PaperOrder.id)))


# The normal way


def test_an_order_is_intended_sent_and_answered(broker, place, session_factory) -> None:
    row = place()
    [sent] = broker.orders
    assert {name: sent[name] for name in ("symbol", "side", "qty", "type", "limit_price")} == {
        "symbol": "ORCL",
        "side": "buy",
        "qty": "3",
        "type": "limit",
        "limit_price": "10.50",
    }
    assert (sent["client_order_id"], sent["time_in_force"]) == (OUR_ID, "day")
    assert statuses(session_factory) == ["intended", "accepted"]
    assert (row.status, row.broker_order_id, row.filled_quantity) == ("accepted", sent["id"], 0)
    with session_factory() as session:
        fetch = session.get(SourceFetch, row.fetch_id)
    assert row.available_at == row.fetched_at == fetch.fetched_at


def test_the_intention_is_stored_before_anything_is_sent(broker, place, session_factory) -> None:
    seen = []
    real = broker.take
    broker.take = lambda body: seen.append(statuses(session_factory)) or real(body)
    place()
    assert seen == [["intended"]]


def test_a_market_order_has_no_limit_price(broker, place) -> None:
    row = place("d", "BRK-B", "sell", Decimal("0.5"), "market")
    assert (broker.orders[0]["symbol"], broker.orders[0]["qty"]) == ("BRK.B", "0.5")
    assert (row.ticker, row.side, row.limit_price) == ("BRK-B", "sell", None)


def test_a_round_quantity_is_not_written_with_an_exponent(broker, place) -> None:
    place("d", "ORCL", "buy", Decimal("1E+2"), "market")
    assert broker.orders[0]["qty"] == "100"


def test_the_number_comes_from_the_decision_alone() -> None:
    assert client_order_id("a") == client_order_id("a") != client_order_id("b")
    assert len(client_order_id("a" * 500)) <= 48


def test_the_same_decision_again_asks_and_sends_nothing(broker, place, session_factory) -> None:
    first, second = place(), place()
    assert (first.id, broker.calls) == (second.id, ["POST", "GET"])
    broker.orders[0] |= {"status": "filled", "filled_qty": "3", "filled_avg_price": "10.4"}
    third = place()
    assert (third.status, third.filled_quantity) == ("filled", 3)
    assert third.filled_average_price == Decimal("10.4")
    assert statuses(session_factory) == ["intended", "accepted", "filled"]
    assert len(broker.orders) == 1


# Trouble


def test_a_lost_answer_is_looked_up(broker, place, session_factory) -> None:
    broker.trouble = ["answer lost"]
    assert place().status == "accepted"
    assert broker.calls == ["POST", "GET"]
    assert statuses(session_factory) == ["intended", "accepted"]


def test_an_order_that_never_arrived_is_unknown_and_can_be_sent_again(
    broker, place, session_factory
) -> None:
    broker.trouble = ["lost"]
    with pytest.raises(OrderUnclear):
        place()
    # Not sent again by itself: it could still be on its way.
    assert (broker.calls, broker.orders) == (["POST", "GET"], [])
    assert statuses(session_factory) == ["intended", "unknown"]
    assert place().status == "accepted"
    assert [order["client_order_id"] for order in broker.orders] == [OUR_ID]
    assert statuses(session_factory) == ["intended", "unknown", "accepted"]


def test_nothing_is_sent_while_the_check_fails(broker, place, session_factory) -> None:
    broker.trouble = ["answer lost", *["lost"] * 4]
    with pytest.raises(OrderUnclear):
        place()
    for trouble in (["lost"] * 4, [(200, {"message": "sorry"})]):
        broker.trouble = trouble
        with pytest.raises(OrderUnclear, match="not sent"):
            place()
    assert broker.calls.count("POST") == 1
    assert place().status == "accepted"
    assert (broker.calls.count("POST"), len(broker.orders)) == (1, 1)


@pytest.mark.parametrize("answer", [(200, {}), (200, []), (200, {"id": "x"}), (500, {}), (429, {})])
def test_an_unreadable_answer_may_still_mean_an_order(broker, place, answer) -> None:
    """The order isn't there now, but nobody can say that it won't be."""
    broker.trouble = [answer]
    with pytest.raises(OrderUnclear):
        place()


def test_a_refused_order_stays_refused(broker, place, session_factory) -> None:
    broker.trouble = [(403, {"message": "insufficient buying power"})]
    with pytest.raises(OrderRefused, match="insufficient buying power"):
        place()
    with pytest.raises(OrderRefused, match="insufficient buying power"):
        place()
    assert (broker.calls.count("POST"), broker.orders) == (1, [])
    assert statuses(session_factory) == ["intended", "refused"]


def test_a_number_already_taken_is_not_a_refusal(place, monkeypatch, sleeps) -> None:
    """The first try arrives so late that the lookup misses it. The second is refused as a repeat,
    which means that the order is there."""
    broker = StrictBroker()
    monkeypatch.setattr(requests, "request", broker.request)
    broker.trouble = ["answer lost", (404, {})]
    with pytest.raises(OrderUnclear):
        place()
    broker.trouble = [(404, {})]
    assert place().status == "accepted"
    assert (broker.calls.count("POST"), len(broker.orders)) == (2, 1)


def test_a_number_already_taken_is_unclear_while_the_order_cannot_be_found(
    place, monkeypatch, sleeps, session_factory
) -> None:
    broker = StrictBroker()
    monkeypatch.setattr(requests, "request", broker.request)
    # The answer is lost. Later the number is taken, and the lookups still don't find the order.
    broker.trouble = ["answer lost", (404, {})]
    with pytest.raises(OrderUnclear):
        place()
    broker.trouble = [(404, {}), None, (404, {})]
    with pytest.raises(OrderUnclear, match="must be unique"):
        place()
    assert place().status == "accepted"
    assert "refused" not in statuses(session_factory)
    assert len(broker.orders) == 1


def test_an_order_that_vanished_is_not_sent_again(broker, place) -> None:
    """For example because the paper account was reset."""
    place()
    broker.orders.clear()
    with pytest.raises(OrderConflict, match="accepted"):
        place()
    assert broker.orders == []


@pytest.mark.parametrize(
    "changed",
    [
        ("decision-1", "JPM", "buy", 3, "limit", Decimal("10.50")),
        ("decision-1", "ORCL", "sell", 3, "limit", Decimal("10.50")),
        ("decision-1", "ORCL", "buy", 4, "limit", Decimal("10.50")),
        ("decision-1", "ORCL", "buy", 3, "limit", Decimal("10.51")),
        ("decision-1", "ORCL", "buy", 3, "market"),
    ],
)
def test_one_decision_cannot_have_two_orders(broker, place, changed) -> None:
    place()
    with pytest.raises(OrderConflict):
        place(*changed)
    assert broker.calls == ["POST"]


@pytest.mark.parametrize("name", ["symbol", "side", "qty", "type", "limit_price"])
def test_another_order_under_our_number_is_noticed(broker, place, session_factory, name) -> None:
    """For example after a new database began to count its decisions from 1 again."""
    other = {"symbol": "JPM", "side": "sell", "qty": "4", "type": "market", "limit_price": "9"}
    broker.trouble = ["lost"]
    with pytest.raises(OrderUnclear):
        place()
    ours = {"symbol": "ORCL", "side": "buy", "qty": "3", "type": "limit", "limit_price": "10.5"}
    body = {**ours, name: other[name], "client_order_id": OUR_ID, "time_in_force": "day"}
    broker.take(body)
    for _ in range(2):
        with pytest.raises(OrderConflict):
            place()
    broker.orders.clear()
    with pytest.raises(OrderConflict):
        place()
    assert broker.calls.count("POST") == 1
    assert statuses(session_factory) == ["intended", "unknown", "conflict"]


# Killed


class Killed(BaseException):
    """Not an Exception, so no `except Exception` can swallow it, like a real kill."""


class Killer:
    """Kills the run at step `at`. Steps: before and after each request, and each commit."""

    def __init__(self, at: int) -> None:
        self.at, self.step = at, 0

    def __call__(self, *_) -> None:
        self.step += 1
        if self.step == self.at:
            raise Killed


@pytest.mark.parametrize("trouble", [[], ["answer lost"], ["lost"]], ids=str)
def test_a_run_killed_at_any_step_never_leads_to_two_orders(
    broker, place, session_factory, migrated_engine, trouble
) -> None:
    real, step, killed = broker.request, 0, 0
    while True:
        step += 1
        order = (f"decision-{trouble}-{step}", *ORDER[1:])
        broker.orders.clear()
        broker.trouble = list(trouble)
        killer = Killer(step)

        def request(*args, killer=killer, **kwargs):
            killer()
            try:
                return real(*args, **kwargs)
            finally:
                killer()

        requests.request = request
        event.listen(migrated_engine, "commit", killer)
        try:
            place(*order)
            survived = True
        except OrderUnclear:
            survived = True
        except Killed:
            survived = False
        finally:
            event.remove(migrated_engine, "commit", killer)
            requests.request = real
        # Whatever was left behind, the next two runs bring it to one order, not two.
        broker.trouble = []
        assert [place(*order).status for _ in range(2)] == ["accepted", "accepted"], step
        assert len(broker.orders) == 1, f"killed at step {step}"
        if survived:
            break
        killed += 1
    # Two for the request and one for each commit: intended, the fetch, the answer, the lock.
    assert killed >= 6


def test_two_runs_at_once_send_one_order(broker, place, session_factory) -> None:
    """The second waits for the first, even with a broker that would take both."""
    in_the_middle, go_on = threading.Event(), threading.Event()
    real = broker.take

    def slow(body):
        in_the_middle.set()
        assert go_on.wait(10)
        return real(body)

    broker.take = slow
    results = []
    first = threading.Thread(target=lambda: results.append(place().status))
    second = threading.Thread(target=lambda: results.append(place().status))
    first.start()
    assert in_the_middle.wait(10)
    second.start()
    second.join(0.5)
    waiting = second.is_alive()
    go_on.set()
    first.join(10)
    second.join(10)
    assert (waiting, results, len(broker.orders)) == (True, ["accepted", "accepted"], 1)


# What makes no sense is refused before anything happens


@pytest.mark.parametrize(
    "order",
    [
        ("", "ORCL", "buy", 1, "market"),
        (" ", "ORCL", "buy", 1, "market"),
        (None, "ORCL", "buy", 1, "market"),
        ("d", "", "buy", 1, "market"),
        ("d", "orcl", "buy", 1, "market"),
        ("d", "ORCL\n", "buy", 1, "market"),
        ("d", "ORCL", "short", 1, "market"),
        ("d", "ORCL", "BUY", 1, "market"),
        ("d", "ORCL", "buy", 0, "market"),
        ("d", "ORCL", "buy", -1, "market"),
        ("d", "ORCL", "buy", Decimal("NaN"), "market"),
        ("d", "ORCL", "buy", Decimal("Infinity"), "market"),
        ("d", "ORCL", "buy", 0.5, "market"),
        ("d", "ORCL", "buy", "1", "market"),
        ("d", "ORCL", "buy", True, "market"),
        ("d", "ORCL", "buy", Decimal("0.0000000001"), "market"),
        ("d", "ORCL", "buy", 10**9, "market"),
        ("d", "ORCL", "buy", 1, "stop", Decimal(1)),
        ("d", "ORCL", "buy", 1, "limit"),
        ("d", "ORCL", "buy", 1, "market", Decimal(1)),
        ("d", "ORCL", "buy", 1, "limit", Decimal(0)),
        ("d", "ORCL", "buy", 1, "limit", Decimal(-1)),
        ("d", "ORCL", "buy", 1, "limit", Decimal("NaN")),
        ("d", "ORCL", "buy", 1, "limit", 10.5),
        ("d", "ORCL", "buy", 1, "limit", Decimal("10.505")),
        ("d", "ORCL", "buy", 1, "limit", Decimal("0.12345")),
    ],
    ids=str,
)
def test_an_order_that_makes_no_sense_is_refused(broker, place, session_factory, order) -> None:
    with pytest.raises(ValueError):
        place(*order)
    assert broker.calls == []
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(PaperOrder)) == 0


def test_a_price_below_one_dollar_may_have_four_decimals(broker, place) -> None:
    place("d", "ORCL", "buy", 1, "limit", Decimal("0.1234"))
    assert broker.orders[0]["limit_price"] == "0.1234"


def test_nothing_here_cancels_or_changes_an_order() -> None:
    public = {name for name in vars(PaperOrders) if not name.startswith("_")}
    assert public == {"place"}
    assert {orders_module.ORDERS, orders_module.ORDER_BY_OUR_NUMBER} == {
        "/v2/orders",
        "/v2/orders:by_client_order_id",
    }


def test_the_newest_row_is_the_last_thing_learned(broker, place, session_factory) -> None:
    """All times are from our own clock, so "intended" never looks newer than "accepted"."""
    place()
    with session_factory() as session:
        times = session.scalars(select(PaperOrder.available_at).order_by(PaperOrder.id)).all()
    assert times == sorted(times) and times[-1] <= datetime.now(UTC)
