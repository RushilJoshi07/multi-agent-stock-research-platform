"""The command a person runs to send the first paper order. Only made-up brokers here."""

import importlib.util
import json
from decimal import Decimal
from pathlib import Path

import pytest
import requests
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from data_sources.models import PaperOrder

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "first_paper_order.py"
spec = importlib.util.spec_from_file_location("first_paper_order", SCRIPT)
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


class Broker:
    """Remembers what it was asked. `strict`: refuses an order number it knows."""

    def __init__(self, strict: bool = True) -> None:
        self.strict = strict
        self.orders: list[dict] = []
        self.calls: list[tuple[str, str]] = []
        self.down = False
        self.no_money = False

    def request(self, method: str, url: str, **kwargs) -> requests.Response:
        assert url.startswith("https://paper-api.alpaca.markets/v2/orders")
        content = kwargs["json"] or kwargs["params"]
        self.calls.append((method, content["client_order_id"]))
        if self.down:
            raise requests.ConnectionError("down")
        known = [o for o in self.orders if o["client_order_id"] == content["client_order_id"]]
        if method == "GET":
            return reply(200, known[0]) if known else reply(404, {"message": "order not found"})
        if self.no_money:
            return reply(403, {"message": "insufficient buying power"})
        if known and self.strict:
            return reply(422, {"message": "client_order_id must be unique"})
        self.orders.append(
            {
                **content,
                "id": f"broker-{len(self.orders) + 1}",
                "status": "accepted",
                "filled_qty": "0",
                "filled_avg_price": None,
            }
        )
        return reply(200, self.orders[-1])


def reply(status: int, data: dict) -> requests.Response:
    made = requests.Response()
    made.status_code = status
    made._content = json.dumps(data).encode()
    return made


@pytest.fixture
def run(settings, session_factory, monkeypatch, sleeps, capsys):
    """Run the command against a broker, with a person who types `answer`."""

    def go(broker: Broker, answer: str = "yes") -> tuple[int, str]:
        monkeypatch.setattr(requests, "request", broker.request)
        code = script.main(settings, session_factory, ask=lambda prompt: answer)
        return code, capsys.readouterr().out

    return go


def rows(session_factory) -> list[PaperOrder]:
    with session_factory() as session:
        return list(session.scalars(select(PaperOrder).order_by(PaperOrder.id)))


@pytest.mark.parametrize("answer", ["", "no", "y", "YES", "yes ", "yes please"])
def test_nothing_happens_without_exactly_yes(run, session_factory, answer) -> None:
    broker = Broker()
    code, printed = run(broker, answer)
    assert (code, broker.calls, rows(session_factory)) == (1, [], [])
    assert "Nothing was sent" in printed


def test_the_order_is_one_oracle_share_at_fifty_dollars(run, session_factory) -> None:
    broker = Broker()
    code, printed = run(broker)
    assert code == 0
    [order] = broker.orders
    sent = {k: order[k] for k in ("symbol", "side", "qty", "type", "limit_price", "time_in_force")}
    assert sent == {
        "symbol": "ORCL",
        "side": "buy",
        "qty": "1",
        "type": "limit",
        "limit_price": "50",
        "time_in_force": "day",
    }
    stored = rows(session_factory)
    assert [row.status for row in stored] == ["intended", "sending", "accepted"]
    assert (stored[-1].broker_order_id, stored[-1].limit_price) == ("broker-1", Decimal(50))
    for text in ("intended", "sending", "accepted", "broker-1", order["client_order_id"]):
        assert text in printed


def test_an_order_alpaca_does_not_have_is_not_called_unavailable(run, caplog) -> None:
    code, printed = run(Broker())
    assert code == 0
    assert caplog.text.count("Alpaca has no order with this number") == 2
    assert "unavailable" not in caplog.text + printed


def test_the_same_number_is_sent_once_more_and_then_an_unknown_one_is_looked_up(run) -> None:
    broker = Broker()
    _, printed = run(broker)
    number = broker.orders[0]["client_order_id"]
    # Look, send, send again, look up another one.
    assert [method for method, _ in broker.calls] == ["GET", "POST", "POST", "GET"]
    assert [asked == number for _, asked in broker.calls] == [True, True, True, False]
    assert "refused the repeated number: HTTP 422" in printed
    assert "client_order_id must be unique" in printed
    assert "answered 404" in printed


def test_a_broker_that_takes_the_number_twice_is_said_loudly(run) -> None:
    broker = Broker(strict=False)
    code, printed = run(broker)
    assert (code, len(broker.orders)) == (1, 2)
    assert "TWO ORDERS" in printed
    assert "broker-2" in printed


def test_no_second_try_if_the_first_one_was_refused(run) -> None:
    broker = Broker()
    broker.no_money = True
    code, printed = run(broker)
    assert (code, broker.orders) == (1, [])
    assert [method for method, _ in broker.calls].count("POST") == 1
    assert "insufficient buying power" in printed


def test_no_second_try_if_nobody_knows_whether_the_first_arrived(run) -> None:
    broker = Broker()
    broker.down = True
    code, printed = run(broker)
    assert code == 1
    assert "POST" not in {method for method, _ in broker.calls}  # the look before it failed
    assert "nothing sent by this call" in printed


def test_a_refusal_for_another_reason_proves_nothing_about_the_number(run) -> None:
    broker = Broker()
    normal = broker.request

    def poor(method, url, **kwargs):
        broker.no_money = method == "POST" and bool(broker.orders)
        return normal(method, url, **kwargs)

    broker.request = poor
    code, printed = run(broker)
    assert code == 1
    assert "refused the repeated number" not in printed
    assert "insufficient buying power" in printed


@pytest.mark.parametrize("fails_at", ["after the order", "after the second try"])
def test_a_database_that_fails_does_not_hide_that_there_may_be_an_order(
    run, monkeypatch, session_factory, fails_at
) -> None:
    broker = Broker(strict=False)
    normal, last = broker.request, 1 if fails_at == "after the order" else 2

    def broken(*args, **kwargs):
        raise OperationalError("select", {}, Exception("gone"))

    def request(method, url, **kwargs):
        answer = normal(method, url, **kwargs)
        if len(broker.orders) == last:
            monkeypatch.setattr(Session, "execute", broken)
            monkeypatch.setattr(Session, "flush", broken)
            monkeypatch.setattr(Session, "scalars", broken)
        return answer

    broker.request = request
    code, printed = run(broker)
    monkeypatch.undo()
    assert (code, len(broker.orders)) == (1, last)
    assert "Look at the orders on Alpaca's website" in printed


def test_no_answer_to_the_second_try_is_not_a_refusal(run, monkeypatch) -> None:
    broker = Broker()
    normal = broker.request

    def lost(method, url, **kwargs):
        if method == "POST" and broker.orders:
            raise requests.Timeout("slow")
        return normal(method, url, **kwargs)

    broker.request = lost
    code, printed = run(broker)
    assert code == 1
    assert "refused the repeated number" not in printed
    assert "NOT CLEAR" in printed


def test_a_live_account_is_refused_before_the_question(settings, session_factory) -> None:
    live = settings.model_copy(update={"alpaca_trading_url": "https://api.alpaca.markets"})

    def ask(prompt: str) -> str:
        raise AssertionError("asked")

    assert script.main(live, session_factory, ask=ask) == 1


def test_a_program_cannot_answer_for_the_person(monkeypatch) -> None:
    """Text piped into the command isn't a person who types."""
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")
    assert script.typed("? ") == ""


def test_it_only_uses_the_database_of_phase_2(settings) -> None:
    """Whatever database the settings name."""
    for name in ("fathom", "fathom_test"):
        url = f"postgresql://someone:secret@localhost:5433/{name}"
        used = script.sessions(settings.model_copy(update={"database_url": url}))
        assert used.kw["bind"].url.database == "fathom_phase2"
