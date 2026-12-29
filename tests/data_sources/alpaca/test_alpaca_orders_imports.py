"""Sacred Gate 3: no agent code can reach the module that sends orders, not even through another.

Reads the imports of every file under src/ without running any. It can't prove that nobody hides an
import on purpose; it catches every ordinary way, and refuses an import whose name is computed.
"""

import ast
from collections import deque
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[3] / "src"
ORDERS = "data_sources.alpaca.orders"
# The modules that may import it. The portfolio manager (Phase 4) will be the first.
ALLOWED: set[str] = set()
COMPUTED = "<a name that is computed>"


def modules(src: Path) -> dict[str, Path]:
    found = {}
    for path in src.rglob("*.py"):
        parts = path.relative_to(src).with_suffix("").parts
        found[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = path
    return found


def absolute(name: str, level: int, module: str, is_package: bool) -> str:
    """What `from ..name import` means inside `module`."""
    if level:
        parts = module.split(".")
        parts = parts[: len(parts) - level + is_package]
        name = ".".join([*parts, name] if name else parts)
    return name.removeprefix("src.")


def imports(module: str, path: Path, known: set[str]) -> set[str]:
    is_package = path.name == "__init__.py"
    tree = ast.parse(path.read_text())
    named: set[str] = set()
    importers = {"__import__", "import_module"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in ("importlib", "builtins"):
            importers |= {a.asname for a in node.names if a.name in importers and a.asname}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            named |= {absolute(a.name, 0, module, is_package) for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = absolute(node.module or "", node.level, module, is_package)
            named |= {base, *(f"{base}.{a.name}" for a in node.names)}
            if any(a.name == "*" for a in node.names):
                named |= {name for name in known if name.startswith(f"{base}.")}
        elif isinstance(node, ast.Call):
            function = node.func
            called = getattr(function, "attr", None) or getattr(function, "id", None)
            if called in importers:
                text = node.args[0] if node.args else None
                if isinstance(text, ast.Constant) and isinstance(text.value, str):
                    name = text.value.lstrip(".")
                    level = len(text.value) - len(name)
                    named.add(absolute(name, level, module, is_package))
                    # The second argument can name another package to start from.
                    named |= {n for n in known if level and n.endswith(f".{name}")}
                else:
                    named.add(COMPUTED)
        # Its name as a text, for whatever loads it in some other way.
        elif isinstance(node, ast.Constant) and node.value in (ORDERS, f"src.{ORDERS}"):
            named.add(ORDERS)
    # Importing a.b.c also runs a and a.b.
    return {
        ".".join(name.split(".")[:end]) for name in named for end in range(1, name.count(".") + 2)
    }


def reaching_orders(src: Path, allowed: set[str]) -> dict[str, list[str]]:
    """Every module that can reach `orders`, with the way there."""
    known = modules(src)
    graph = {name: imports(name, path, set(known)) for name, path in known.items()}
    found = {}
    for start in graph.keys() - allowed - {ORDERS}:
        ways, seen = deque([[start]]), {start}
        while ways:
            way = ways.popleft()
            if way[-1] in (ORDERS, COMPUTED):
                found[start] = way
                break
            for name in graph.get(way[-1], set()) - seen:
                seen.add(name)
                ways.append([*way, name])
    return found


def test_nothing_in_src_can_reach_the_orders_module() -> None:
    assert ORDERS in modules(SRC), "the module moved, and this test would check nothing"
    assert len(modules(SRC)) > 40
    assert reaching_orders(SRC, ALLOWED) == {}


def test_only_the_orders_module_sends() -> None:
    """The other way to an order would be the shared client."""
    senders = {
        name
        for name, path in modules(SRC).items()
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.Attribute) and node.attr == "send"
    }
    assert senders == {ORDERS}


@pytest.fixture
def made_up(tmp_path: Path):
    """A small src/ with an agent in it."""

    def write(**files: str) -> Path:
        for package in ("data_sources", "data_sources/alpaca", "agents"):
            (tmp_path / package).mkdir(exist_ok=True)
            (tmp_path / package / "__init__.py").touch()
        (tmp_path / "data_sources/alpaca/orders.py").touch()
        (tmp_path / "data_sources/alpaca/quotes.py").touch()
        for name, text in files.items():
            (tmp_path / f"{name.replace('__', '/')}.py").write_text(text)
        return tmp_path

    return write


@pytest.mark.parametrize(
    "code",
    [
        "import data_sources.alpaca.orders",
        "import data_sources.alpaca.orders as harmless",
        "import src.data_sources.alpaca.orders",
        "from data_sources.alpaca import orders",
        "from data_sources.alpaca import quotes, orders as q",
        "from data_sources.alpaca import *",
        "from data_sources.alpaca.orders import PaperOrders",
        "from ..data_sources.alpaca import orders",
        "from ..data_sources.alpaca.orders import PaperOrders",
        "def later():\n    from data_sources.alpaca import orders",
        "import importlib\nimportlib.import_module('data_sources.alpaca.orders')",
        "import importlib as i\ni.import_module('data_sources.alpaca.orders')",
        "import importlib\nimportlib.import_module('.orders', 'data_sources.alpaca')",
        "from importlib import import_module as load\nload('data_sources.alpaca.orders')",
        "import importlib\nimportlib.import_module('data_sources.alpaca.' + 'orders')",
        "__import__('data_sources.alpaca.orders')",
        "import runpy\nrunpy.run_module('data_sources.alpaca.orders')",
    ],
)
def test_an_agent_that_imports_it_is_found(made_up, code: str) -> None:
    src = made_up(agents__trader=code)
    assert list(reaching_orders(src, set())) == ["agents.trader"]


def test_an_agent_that_reaches_it_through_others_is_found(made_up) -> None:
    src = made_up(
        agents__trader="from agents import helper",
        agents__helper="from .deeper import x",
        agents__deeper="from data_sources.alpaca import orders",
    )
    ways = reaching_orders(src, {"agents.deeper"})
    # The allow list is for one module. Whoever imports that module can still reach the orders.
    assert ways["agents.trader"] == ["agents.trader", "agents.helper", "agents.deeper", ORDERS]
    assert set(ways) == {"agents.trader", "agents.helper"}


def test_a_package_that_imports_it_taints_its_modules(made_up) -> None:
    src = made_up(agents__trader="", other="import agents.trader")
    (src / "agents/__init__.py").write_text("from data_sources.alpaca import orders")
    assert "other" in reaching_orders(src, set())


def test_a_harmless_agent_is_not_accused(made_up) -> None:
    src = made_up(
        agents__trader="import json\nfrom data_sources.alpaca import quotes\n'orders are fun'"
    )
    assert reaching_orders(src, set()) == {}
