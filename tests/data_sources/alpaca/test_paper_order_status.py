"""Asking how an order stands. Only made-up brokers here, and none of them ever gets a POST."""

import ast
import importlib.util
import json
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
import requests
from sqlalchemy import select

from data_sources.alpaca import order_status
from data_sources.alpaca.connection import NotPaper
from data_sources.alpaca.order_status import OrderConflict, UnknownOrder, check_order
from data_sources.alpaca.orders import PaperOrders, client_order_id
from data_sources.client import NotFound, SourceUnavailable
from data_sources.models import PaperOrder

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "paper_order_status.py"
spec = importlib.util.spec_from_file_location("paper_order_status", SCRIPT)
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)

DECISION = uuid.UUID("6f1c2f0e-8d3b-4c53-9a57-3f4f3f6d1a01")
OURS = client_order_id(DECISION)


class Broker:
    """Has one order. `answer` replaces what it says about it."""

    def __init__(self) -> None:
        self.order: dict | None = None
        self.answer: tuple[int, object] | None = None
        self.asked: list[tuple[str, str]] = []

    def request(self, method: str, url: str, **kwargs) -> requests.Response:
        self.asked.append((method, url.removeprefix("https://paper-api.alpaca.markets")))
        if method == "POST":
            self.order = {
                **kwargs["json"],
                "id": "broker-1",
                "status": "pending_new",
                "filled_qty": "0",
                "filled_avg_price": None,
            }
        status, data = self.answer or ((200, self.order) if self.order else (404, {}))
        made = requests.Response()
        made.status_code, made._content = status, json.dumps(data).encode()
        return made


@pytest.fixture
def broker(settings, session_factory, monkeypatch, sleeps) -> Broker:
    """With one order, stored as intended, sending and pending_new."""
    made = Broker()
    monkeypatch.setattr(requests, "request", made.request)
    PaperOrders(settings, session_factory).place(DECISION, "ORCL", "buy", 1, "limit", Decimal(50))
    made.asked.clear()
    return made


@pytest.fixture
def check(settings, session_factory):
    return lambda number=OURS: check_order(settings, session_factory, number)


def rows(session_factory) -> list[PaperOrder]:
    with session_factory() as session:
        return list(session.scalars(select(PaperOrder).order_by(PaperOrder.id)))


def test_a_new_status_is_stored_as_a_new_row(broker, check, session_factory) -> None:
    broker.order["status"] = "expired"
    found = check()
    assert (found.row.status, found.is_new) == ("expired", True)
    stored = rows(session_factory)
    assert [row.status for row in stored] == ["intended", "sending", "pending_new", "expired"]
    assert (stored[-1].broker_order_id, stored[-1].ticker) == ("broker-1", "ORCL")
    assert stored[-1].fetch_id > stored[-2].fetch_id


def test_the_same_status_adds_nothing(broker, check, session_factory) -> None:
    found = check()
    assert (found.row.status, found.is_new, len(rows(session_factory))) == ("pending_new", False, 3)


def test_more_shares_filled_is_a_change(broker, check, session_factory) -> None:
    broker.order |= {"status": "filled", "filled_qty": "1", "filled_avg_price": "49.5"}
    row = check().row
    assert (row.status, row.filled_quantity, row.filled_average_price) == (
        "filled",
        1,
        Decimal("49.5"),
    )


@pytest.mark.parametrize(
    "answer", [None, (404, {}), (500, {}), (200, []), (200, {"status": "new"}), (403, {})]
)
def test_it_only_ever_reads(broker, check, answer) -> None:
    broker.answer = answer
    try:
        check()
    except SourceUnavailable:
        assert answer
    assert set(broker.asked) == {("GET", "/v2/orders:by_client_order_id")}


def test_it_has_no_way_to_change_anything_at_alpaca() -> None:
    """The client it uses refuses to send, and the module never names the one that can."""
    tree = ast.parse(Path(order_status.__file__).read_text())
    named = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    named |= {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    named |= {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    assert "PaperClient" in named
    assert not named & {"send", "_ask", "SourceClient", "_OrderClient", "PaperOrders", "requests"}
    texts = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)]
    assert not {"POST", "PATCH", "PUT", "DELETE", "/v2/orders"} & set(map(str, texts))


def test_an_order_this_database_never_had_is_not_asked_about(broker, check) -> None:
    with pytest.raises(UnknownOrder):
        check(client_order_id(uuid.uuid4()))
    assert broker.asked == []


def test_an_order_alpaca_does_not_have_changes_nothing(broker, check, session_factory) -> None:
    broker.answer = (404, {})
    with pytest.raises(NotFound, match="Alpaca has no order with this number"):
        check()
    assert len(rows(session_factory)) == 3


def test_an_answer_that_is_no_order_is_unavailable(broker, check, session_factory) -> None:
    broker.answer = (200, {"status": "new"})
    with pytest.raises(SourceUnavailable, match="not an order"):
        check()
    assert len(rows(session_factory)) == 3


def test_another_order_under_our_number_is_a_conflict(broker, check, session_factory) -> None:
    broker.order["qty"] = "100"
    with pytest.raises(OrderConflict, match="quantity"):
        check()
    assert rows(session_factory)[-1].status == "conflict"


def test_only_the_paper_account(broker, settings, session_factory) -> None:
    live = settings.model_copy(update={"alpaca_paper": "false"})
    with pytest.raises(NotPaper):
        check_order(live, session_factory, OURS)
    assert broker.asked == []


# The command


def run(settings, session_factory, capsys, number=OURS) -> tuple[int, str]:
    code = script.main([number], settings, session_factory)
    return code, capsys.readouterr().out


def test_the_command_shows_the_change(broker, settings, session_factory, capsys) -> None:
    broker.order["status"] = "expired"
    code, printed = run(settings, session_factory, capsys)
    assert code == 0
    assert "pending_new" in printed and "expired" in printed and "Stored as a new row" in printed
    code, printed = run(settings, session_factory, capsys)
    assert code == 0
    assert "Nothing new" in printed


@pytest.mark.parametrize(
    ("answer", "text"),
    [
        ((404, {}), "Alpaca has no order with this number"),
        ((503, {}), "alpaca is unavailable: HTTP 503"),
    ],
)
def test_the_command_says_what_went_wrong(
    broker, settings, session_factory, capsys, answer, text
) -> None:
    broker.answer = answer
    code, printed = run(settings, session_factory, capsys)
    assert code == 1
    assert text in printed


def test_the_command_says_that_a_conflict_was_stored(
    broker, settings, session_factory, capsys
) -> None:
    broker.order["qty"] = "100"
    code, printed = run(settings, session_factory, capsys)
    assert code == 1
    assert "Stored as a conflict" in printed and "No new status" not in printed


def test_the_command_does_not_know_a_strange_number(
    broker, settings, session_factory, capsys
) -> None:
    code, printed = run(settings, session_factory, capsys, "fathom-x")
    assert (code, broker.asked) == (1, [])
    assert "no order fathom-x" in printed


def test_the_command_only_uses_the_database_of_phase_2(settings) -> None:
    for name in ("fathom", "fathom_test"):
        url = f"postgresql://someone:secret@localhost:5433/{name}"
        used = script.sessions(settings.model_copy(update={"database_url": url}))
        assert used.kw["bind"].url.database == "fathom_phase2"
