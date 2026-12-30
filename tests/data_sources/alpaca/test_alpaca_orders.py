"""Paper orders, against a made-up broker. Nothing here, or anywhere else, sends a real one.

The shape of an order comes from Alpaca's public documentation (Create an Order). Not documented
there, but seen on 2026-12-30: a lookup for an unknown number answers 404, and a number used twice
is refused with 422. The tests with SloppyBroker don't rely on the second.
"""

import contextlib
import threading
import uuid
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import requests
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import OperationalError

from data_sources.alpaca import orders as orders_module
from data_sources.alpaca.orders import (
    WAIT_BEFORE_SENDING_AGAIN,
    OrderConflict,
    OrderRefused,
    OrderUnclear,
    PaperOrders,
    client_order_id,
)
from data_sources.models import PaperOrder, SourceFetch

DECISION = uuid.UUID("6f1c2f0e-8d3b-4c53-9a57-3f4f3f6d1a01")
ORDER = (DECISION, "ORCL", "buy", 3, "limit", Decimal("10.50"))
OUR_ID = client_order_id(DECISION)
SECOND = timedelta(seconds=1)


class SloppyBroker:
    """Takes every order it gets, also with a number it knows. So only our code can prevent two."""

    def __init__(self) -> None:
        self.orders: list[dict] = []
        self.on_the_way: list[dict] = []
        self.calls: list[str] = []
        # What happens to the next POSTs and GETs: "lost", "answer lost", "late" (lands when the
        # test calls `land`), a (status, data) reply, or None.
        self.post: list = []
        self.get: list = []

    def request(self, method: str, url: str, **kwargs) -> requests.Response:
        self.calls.append(method)
        assert url.startswith("https://paper-api.alpaca.markets/v2/orders")
        planned = self.post if method == "POST" else self.get
        trouble = planned.pop(0) if planned else None
        if trouble == "lost":
            raise requests.ConnectionError("lost")
        if trouble == "late":
            self.on_the_way.append(kwargs["json"])
            raise requests.Timeout("slow")
        if isinstance(trouble, tuple):
            return reply(*trouble)
        answer = self.take(kwargs["json"]) if method == "POST" else self.find(kwargs["params"])
        if trouble == "answer lost":
            raise requests.Timeout("slow")
        return answer

    def land(self) -> None:
        while self.on_the_way:
            self.take(self.on_the_way.pop(0))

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


class Clock:
    """The real time, moved forward by the test."""

    def __init__(self) -> None:
        self.ahead = timedelta(0)

    def __call__(self) -> datetime:
        return datetime.now(UTC) + self.ahead


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def place(settings, session_factory, clock):
    def place(*order):
        return PaperOrders(settings, session_factory, clock).place(*(order or ORDER))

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
    # Asked first, also for a new decision.
    assert broker.calls == ["GET", "POST"]
    assert statuses(session_factory) == ["intended", "sending", "accepted"]
    assert (row.status, row.broker_order_id, row.filled_quantity) == ("accepted", sent["id"], 0)
    with session_factory() as session:
        fetch = session.get(SourceFetch, row.fetch_id)
    assert row.available_at == row.fetched_at == fetch.fetched_at


def test_every_try_is_stored_before_it_is_sent(broker, place, session_factory, clock) -> None:
    seen = []
    real = broker.request

    def request(method, *args, **kwargs):
        if method == "POST":
            seen.append(statuses(session_factory))
        return real(method, *args, **kwargs)

    requests.request = request  # the broker fixture puts the real one back
    broker.post = ["lost"]
    with pytest.raises(OrderUnclear):
        place()
    clock.ahead += WAIT_BEFORE_SENDING_AGAIN
    place()
    assert seen == [["intended", "sending"], ["intended", "sending", "unknown", "sending"]]


def test_a_market_order_has_no_limit_price(broker, place) -> None:
    row = place(DECISION, "BRK-B", "sell", Decimal("0.5"), "market")
    assert (broker.orders[0]["symbol"], broker.orders[0]["qty"]) == ("BRK.B", "0.5")
    assert (row.ticker, row.side, row.limit_price) == ("BRK-B", "sell", None)


def test_a_round_quantity_is_not_written_with_an_exponent(broker, place) -> None:
    place(DECISION, "ORCL", "buy", Decimal("1E+2"), "market")
    assert broker.orders[0]["qty"] == "100"


def test_the_number_comes_from_the_decision_alone() -> None:
    other = uuid.uuid4()
    assert client_order_id(DECISION) == f"fathom-{DECISION}" != client_order_id(other)
    assert len(client_order_id(other)) <= 48


def test_the_same_decision_again_asks_and_sends_nothing(broker, place, session_factory) -> None:
    first, second = place(), place()
    assert (first.id, broker.calls) == (second.id, ["GET", "POST", "GET"])
    broker.orders[0] |= {"status": "filled", "filled_qty": "3", "filled_avg_price": "10.4"}
    third = place()
    assert (third.status, third.filled_quantity) == ("filled", 3)
    assert third.filled_average_price == Decimal("10.4")
    assert statuses(session_factory) == ["intended", "sending", "accepted", "filled"]
    assert len(broker.orders) == 1


# No clear answer


def test_a_lost_answer_is_looked_up(broker, place, session_factory) -> None:
    broker.post = ["answer lost"]
    assert place().status == "accepted"
    assert broker.calls == ["GET", "POST", "GET"]
    assert statuses(session_factory) == ["intended", "sending", "accepted"]


def test_an_order_that_never_arrived_is_sent_again_only_after_the_wait(
    broker, place, session_factory, clock
) -> None:
    broker.post = ["lost"]
    for ahead in (timedelta(0), timedelta(0), WAIT_BEFORE_SENDING_AGAIN - 5 * SECOND):
        clock.ahead = ahead
        with pytest.raises(OrderUnclear):
            place()
    assert (broker.calls.count("POST"), broker.orders) == (1, [])
    assert statuses(session_factory) == ["intended", "sending", "unknown"]
    clock.ahead = WAIT_BEFORE_SENDING_AGAIN
    assert place().status == "accepted"
    assert [order["client_order_id"] for order in broker.orders] == [OUR_ID]


def test_the_wait_starts_anew_with_every_try(broker, place, clock) -> None:
    broker.post = ["lost", "lost"]
    for minutes, posts in [(0, 1), (10, 2), (15, 2), (19, 2)]:
        clock.ahead = timedelta(minutes=minutes, seconds=1)
        with pytest.raises(OrderUnclear):
            place()
        assert broker.calls.count("POST") == posts
    clock.ahead = timedelta(minutes=21)
    assert place().status == "accepted"


def test_a_clock_that_went_back_sends_nothing(broker, place, clock) -> None:
    broker.post = ["lost"]
    with pytest.raises(OrderUnclear):
        place()
    clock.ahead = -timedelta(days=1)
    with pytest.raises(OrderUnclear):
        place()
    assert broker.calls.count("POST") == 1


def test_an_order_that_lands_after_the_retry_looked_is_still_the_only_one(
    broker, place, clock
) -> None:
    """The first request is still on its way while the second run asks. This broker would take a
    second order with the same number."""
    broker.post = ["late"]
    with pytest.raises(OrderUnclear):
        place()
    clock.ahead = timedelta(minutes=2)
    with pytest.raises(OrderUnclear, match="nothing sent by this call"):
        place()
    broker.land()
    clock.ahead = timedelta(minutes=30)
    assert place().status == "accepted"
    assert (broker.calls.count("POST"), len(broker.orders)) == (1, 1)


def test_nothing_is_sent_while_the_check_fails(broker, place, clock) -> None:
    broker.get = ["lost"] * 4
    with pytest.raises(OrderUnclear, match="nothing sent by this call"):
        place()
    assert broker.calls.count("POST") == 0
    broker.post, broker.get = ["answer lost"], [None, *["lost"] * 4]
    with pytest.raises(OrderUnclear):
        place()
    clock.ahead = WAIT_BEFORE_SENDING_AGAIN
    for trouble in (["lost"] * 4, [(200, {"message": "sorry"})]):
        broker.get = trouble
        with pytest.raises(OrderUnclear, match="nothing sent by this call"):
            place()
    assert place().status == "accepted"
    assert (broker.calls.count("POST"), len(broker.orders)) == (1, 1)


@pytest.mark.parametrize("answer", [(200, {}), (200, []), (200, {"id": "x"}), (500, {}), (429, {})])
def test_an_unreadable_answer_may_still_mean_an_order(broker, place, answer) -> None:
    """The order isn't there now, but nobody can say that it won't be."""
    broker.post = [answer]
    with pytest.raises(OrderUnclear):
        place()


def test_what_both_answers_said_is_stored(broker, place, session_factory) -> None:
    broker.post = [(500, {})]
    with pytest.raises(OrderUnclear):
        place()
    with session_factory() as session:
        detail = session.scalar(select(PaperOrder.detail).where(PaperOrder.status == "unknown"))
    assert "HTTP 500" in detail and "HTTP 404" in detail


@pytest.mark.parametrize("failing", ["the fetch", "the answer"])
def test_a_database_that_fails_after_sending_leaves_it_unclear(
    broker, place, session_factory, migrated_engine, failing
) -> None:
    commits = {"the fetch": 1, "the answer": 2}[failing]

    def fail(*_) -> None:
        nonlocal commits
        if "POST" in broker.calls:
            commits -= 1
            if commits == 0:
                raise OperationalError("COMMIT", {}, Exception("connection lost"))

    event.listen(migrated_engine, "commit", fail)
    try:
        with pytest.raises(OrderUnclear, match="database"):
            place()
    finally:
        event.remove(migrated_engine, "commit", fail)
    assert place().status == "accepted"
    assert len(broker.orders) == 1


@pytest.mark.parametrize("step", ["_intend", "_rows"])
def test_a_database_error_on_a_repeat_never_looks_like_an_order_that_was_not_sent(
    broker, place, monkeypatch, step
) -> None:
    """The first run sent the order. A plain database error now would invite somebody to buy again
    under a new decision."""
    broker.post = ["late"]
    with pytest.raises(OrderUnclear):
        place()

    def fail(*_):
        raise OperationalError("SELECT", {}, Exception("connection lost"))

    monkeypatch.setattr(PaperOrders, step, fail)
    with pytest.raises(OrderUnclear, match="database"):
        place()


# Refused


def test_a_refused_first_try_is_final(broker, place, session_factory, clock) -> None:
    broker.post = [(403, {"message": "insufficient buying power"})]
    for ahead in (timedelta(0), timedelta(days=1)):
        clock.ahead = ahead
        with pytest.raises(OrderRefused, match="insufficient buying power"):
            place()
    assert (broker.calls.count("POST"), broker.orders) == (1, [])
    assert statuses(session_factory) == ["intended", "sending", "refused"]


@pytest.mark.parametrize(
    "refusal",
    [(403, {"message": "insufficient buying power"}), (422, {"message": "id must be unique"})],
    ids=["no-money", "number-taken"],
)
def test_a_refused_second_try_can_mean_that_the_first_arrived(
    broker, place, session_factory, clock, refusal
) -> None:
    """The first order arrives late and ties up the cash, or the number. The lookup lags behind."""
    broker.post = ["late", refusal]
    with pytest.raises(OrderUnclear):
        place()
    clock.ahead = WAIT_BEFORE_SENDING_AGAIN
    real, broker.find = broker.find, lambda params: reply(404, {})
    with pytest.raises(OrderUnclear, match=refusal[1]["message"]):
        place()
    with pytest.raises(OrderUnclear):
        place()
    assert "refused" not in statuses(session_factory)
    broker.land()
    broker.find = real
    assert place().status == "accepted"
    assert (broker.calls.count("POST"), len(broker.orders)) == (2, 1)


def test_a_refused_second_try_is_final_after_another_wait(
    broker, place, session_factory, clock
) -> None:
    broker.post = ["lost", (403, {"message": "insufficient buying power"})]
    with pytest.raises(OrderUnclear):
        place()
    clock.ahead = WAIT_BEFORE_SENDING_AGAIN
    with pytest.raises(OrderUnclear):
        place()
    clock.ahead += WAIT_BEFORE_SENDING_AGAIN
    for _ in range(2):
        with pytest.raises(OrderRefused, match="insufficient buying power"):
            place()
    assert (broker.calls.count("POST"), broker.orders) == (2, [])
    assert statuses(session_factory)[-2:] == ["refusal not confirmed", "refused"]


# Another order


def test_an_order_that_exists_before_ours_was_sent_is_never_adopted(
    broker, place, session_factory
) -> None:
    """The database was restored from a copy, or built anew. The order there looks exactly like
    ours, but this database never sent one."""
    body = {"symbol": "ORCL", "side": "buy", "qty": "3", "type": "limit", "limit_price": "10.50"}
    broker.take({**body, "client_order_id": OUR_ID, "time_in_force": "day"})
    for _ in range(2):
        with pytest.raises(OrderConflict, match="never sent"):
            place()
    assert (broker.calls, len(broker.orders)) == (["GET", "GET"], 1)
    assert statuses(session_factory) == ["intended", "conflict"]
    broker.orders.clear()
    with pytest.raises(OrderConflict):
        place()
    assert "POST" not in broker.calls


def test_an_order_that_vanished_is_not_sent_again(broker, place, clock) -> None:
    """For example because the paper account was reset."""
    place()
    broker.orders.clear()
    clock.ahead = timedelta(days=1)
    with pytest.raises(OrderConflict, match="accepted"):
        place()
    assert broker.orders == []


@pytest.mark.parametrize(
    "changed",
    [
        (DECISION, "JPM", "buy", 3, "limit", Decimal("10.50")),
        (DECISION, "ORCL", "sell", 3, "limit", Decimal("10.50")),
        (DECISION, "ORCL", "buy", 4, "limit", Decimal("10.50")),
        (DECISION, "ORCL", "buy", 3, "limit", Decimal("10.51")),
        (DECISION, "ORCL", "buy", 3, "market"),
    ],
)
def test_one_decision_cannot_have_two_orders(broker, place, changed) -> None:
    place()
    calls = list(broker.calls)
    with pytest.raises(OrderConflict):
        place(*changed)
    assert broker.calls == calls


@pytest.mark.parametrize("name", ["symbol", "side", "qty", "type", "limit_price"])
def test_another_order_under_our_number_is_noticed(broker, place, session_factory, name) -> None:
    other = {"symbol": "JPM", "side": "sell", "qty": "4", "type": "market", "limit_price": "9"}
    broker.post = ["lost"]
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
    assert statuses(session_factory) == ["intended", "sending", "unknown", "conflict"]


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


@pytest.mark.parametrize("trouble", [[], ["answer lost"], ["lost"], ["late"]], ids=str)
def test_a_run_killed_at_any_step_never_leads_to_two_orders(
    broker, place, migrated_engine, clock, trouble
) -> None:
    real, step, killed = broker.request, 0, 0
    while True:
        step += 1
        order = (uuid.uuid4(), *ORDER[1:])
        broker.orders.clear()
        broker.calls.clear()
        broker.post = list(trouble)
        clock.ahead = timedelta(0)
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
        broker.post = []
        sent_before = broker.calls.count("POST")
        # At once: whatever was left behind, nothing is sent if the killed run may have sent.
        try:
            place(*order)
        except OrderUnclear:
            pass
        assert broker.calls.count("POST") <= 1, f"killed at step {step}"
        assert sent_before == 0 or broker.calls.count("POST") == sent_before
        broker.land()
        clock.ahead = 2 * WAIT_BEFORE_SENDING_AGAIN
        assert [place(*order).status for _ in range(2)] == ["accepted", "accepted"], step
        assert len(broker.orders) == 1, f"killed at step {step}"
        if survived:
            break
        killed += 1
    # Four for the two requests, and one for each commit: intended, the lookup, sending, the fetch,
    # the answer, the lock.
    assert killed >= 10


def test_the_wait_starts_anew_after_a_second_kill(broker, place, session_factory, clock) -> None:
    """Both tries die before any answer, so the last row is "sending" twice in a row."""
    real = broker.request

    def request(method, *args, **kwargs):
        if method == "POST":
            broker.calls.append(method)
            raise Killed
        return real(method, *args, **kwargs)

    requests.request = request
    for ahead in (timedelta(0), WAIT_BEFORE_SENDING_AGAIN):
        clock.ahead = ahead
        with pytest.raises(Killed):
            place()
    assert statuses(session_factory) == ["intended", "sending", "sending"]
    clock.ahead += timedelta(minutes=5)
    with pytest.raises(OrderUnclear, match="nothing sent by this call"):
        place()
    assert broker.calls.count("POST") == 2


def test_two_runs_at_once_send_one_order(broker, place) -> None:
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


def end_the_connection_with_the_lock(engine) -> None:
    """What a restart of Postgres does to a run that is waiting for Alpaca."""
    with engine.begin() as connection:
        ended = connection.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_locks WHERE locktype = 'advisory' "
                "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
            )
        ).all()
    assert ended == [(True,)]


@pytest.mark.parametrize("trouble", [None, "late", "lost"])
@pytest.mark.parametrize("seen", ["before the second run", "after the second run"])
def test_a_run_that_lost_its_lock_does_not_send_after_another(
    broker, place, session_factory, migrated_engine, clock, trouble, seen
) -> None:
    broker.post = [trouble]
    real, inside = broker.find, []

    def find(params):
        if inside:
            return real(params)
        inside.append(1)
        early = real(params)
        end_the_connection_with_the_lock(migrated_engine)
        try:
            place()
        except OrderUnclear:
            pass
        return early if seen == "before the second run" else real(params)

    broker.find = find
    with pytest.raises(OrderUnclear):
        place()
    assert broker.calls.count("POST") == 1
    assert "conflict" not in statuses(session_factory)
    broker.land()
    clock.ahead = WAIT_BEFORE_SENDING_AGAIN
    assert place().status == "accepted"
    assert len(broker.orders) == 1


def test_an_answer_from_before_another_run_is_not_used(
    broker, place, session_factory, clock, monkeypatch
) -> None:
    """The computer slept between the question and the sending, longer than the wait. In between
    another run sent the order, so "Alpaca doesn't have it" is out of date."""
    monkeypatch.setattr(PaperOrders, "_one_at_a_time", lambda *_: nullcontext())
    real, inside = broker.find, []

    def find(params):
        early = real(params)
        if not inside:
            inside.append(1)
            place()
            clock.ahead = timedelta(hours=1)
        return early

    broker.find = find
    with pytest.raises(OrderUnclear, match="nothing sent by this call"):
        place()
    assert len(broker.orders) == 1
    assert statuses(session_factory) == ["intended", "sending", "accepted"]


def test_checking_and_noting_a_try_is_one_step(broker, place, monkeypatch) -> None:
    """Two runs without the outer lock, both told "not there" by Alpaca, check at the same time."""
    monkeypatch.setattr(PaperOrders, "_one_at_a_time", lambda *_: nullcontext())
    both_asked, both_checked = threading.Barrier(2), threading.Barrier(2)
    real_find, real_check = broker.find, PaperOrders._check_that_it_may_be_sent
    first_questions = []

    def find(params):
        answer = real_find(params)
        first_questions.append(1)
        if len(first_questions) <= 2:
            both_asked.wait(10)
        return answer

    def check(*args):
        real_check(*args)
        # With the inner lock the other run can't get here, and this one goes on alone.
        with contextlib.suppress(threading.BrokenBarrierError):
            both_checked.wait(0.5)

    broker.find = find
    monkeypatch.setattr(PaperOrders, "_check_that_it_may_be_sent", check)
    results = []

    def run() -> None:
        try:
            results.append(place().status)
        except OrderUnclear:
            results.append("unclear")

    runs = [threading.Thread(target=run) for _ in range(2)]
    for thread in runs:
        thread.start()
    for thread in runs:
        thread.join(15)
    assert (sorted(results), len(broker.orders)) == (["accepted", "unclear"], 1)


# What makes no sense is refused before anything happens


@pytest.mark.parametrize(
    "decision",
    [
        "decision-1",
        1,
        "",
        None,
        str(DECISION),
        uuid.UUID(int=0),
        uuid.uuid5(uuid.NAMESPACE_DNS, "1"),
    ],
    ids=str,
)
def test_only_a_random_uuid_is_a_decision_id(broker, place, decision) -> None:
    """Anything counted or derived starts again with a new database, and finds an old order."""
    with pytest.raises(ValueError, match="UUID"):
        place(decision, *ORDER[1:])
    assert broker.calls == []


@pytest.mark.parametrize(
    "order",
    [
        ("", "buy", 1, "market"),
        ("orcl", "buy", 1, "market"),
        ("ORCL\n", "buy", 1, "market"),
        ("ORCL", "short", 1, "market"),
        ("ORCL", "BUY", 1, "market"),
        ("ORCL", "buy", 0, "market"),
        ("ORCL", "buy", -1, "market"),
        ("ORCL", "buy", Decimal("NaN"), "market"),
        ("ORCL", "buy", Decimal("Infinity"), "market"),
        ("ORCL", "buy", 0.5, "market"),
        ("ORCL", "buy", "1", "market"),
        ("ORCL", "buy", True, "market"),
        ("ORCL", "buy", Decimal("0.0000000001"), "market"),
        ("ORCL", "buy", 10**9, "market"),
        ("ORCL", "buy", 1, "stop", Decimal(1)),
        ("ORCL", "buy", 1, "limit"),
        ("ORCL", "buy", 1, "market", Decimal(1)),
        ("ORCL", "buy", 1, "limit", Decimal(0)),
        ("ORCL", "buy", 1, "limit", Decimal(-1)),
        ("ORCL", "buy", 1, "limit", Decimal("NaN")),
        ("ORCL", "buy", 1, "limit", 10.5),
        ("ORCL", "buy", 1, "limit", Decimal("10.505")),
        ("ORCL", "buy", 1, "limit", Decimal("0.12345")),
    ],
    ids=str,
)
def test_an_order_that_makes_no_sense_is_refused(broker, place, session_factory, order) -> None:
    with pytest.raises(ValueError):
        place(DECISION, *order)
    assert broker.calls == []
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(PaperOrder)) == 0


def test_a_price_below_one_dollar_may_have_four_decimals(broker, place) -> None:
    place(DECISION, "ORCL", "buy", 1, "limit", Decimal("0.1234"))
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
