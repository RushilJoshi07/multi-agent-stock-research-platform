"""Sacred Gate 3: no agent code can reach the module that sends orders, not even through another.

Reads every file under src/ without running any, and looks for three ways to an order: importing the
module, using its classes, and going around it with the shared client or a web library. It can't
prove that nobody hides one on purpose, for example with getattr and a computed name. It catches the
ordinary ways, and refuses an import whose name is computed.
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
ORDER_CLASSES = {"PaperOrders", "_OrderClient"}
CLIENT = "data_sources.client"
WEB_LIBRARIES = {
    *("requests", "httpx", "urllib.request", "http.client", "curl_cffi", "urllib3", "aiohttp"),
}
# The only two modules that talk to the web themselves. Everything else goes through SourceClient,
# or through yfinance.
MAY_USE_THE_WEB = {CLIENT, "data_pipeline.universe_snapshot"}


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


def local_names(tree: ast.AST, module: str, is_package: bool) -> dict[str, str]:
    """What each imported name stands for: {"a": "data_sources.alpaca"}."""
    bound = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            bound |= {a.asname: a.name for a in node.names if a.asname}
        elif isinstance(node, ast.ImportFrom):
            base = absolute(node.module or "", node.level, module, is_package)
            bound |= {a.asname or a.name: f"{base}.{a.name}" for a in node.names}
    return bound


def dotted(node: ast.AST, bound: dict[str, str]) -> str:
    """`a.orders.x` written out. Empty for anything that isn't a plain chain of names."""
    if isinstance(node, ast.Name):
        return bound.get(node.id, node.id)
    if isinstance(node, ast.Attribute):
        before = dotted(node.value, bound)
        return before and f"{before}.{node.attr}"
    return ""


def imports(module: str, path: Path, known: set[str]) -> set[str]:
    is_package = path.name == "__init__.py"
    tree = ast.parse(path.read_text())
    named: set[str] = set()
    importers = {"__import__", "import_module"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in ("importlib", "builtins"):
            importers |= {a.asname for a in node.names if a.name in importers and a.asname}
    bound = local_names(tree, module, is_package)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            named |= {dotted(node, bound).removeprefix("src.")}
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
        ".".join(name.split(".")[:end])
        for name in named - {""}
        for end in range(1, name.count(".") + 2)
    }


def words(path: Path) -> set[str]:
    """Every name, attribute and whole text in a file. Texts, because of getattr(x, "send"). Its own
    definitions don't count."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Name):
            found.add(node.id)
        elif isinstance(node, ast.Attribute):
            found.add(node.attr)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.add(node.value)
        elif isinstance(node, ast.alias):
            found.add(node.name.split(".")[-1])
    return found


def going_around(src: Path, allowed: set[str]) -> dict[str, set[str]]:
    """Every module that uses something it must not: {module: what}."""
    known = modules(src)
    found = {}
    for name, path in known.items():
        used, imported = words(path), imports(name, path, set(known))
        problems = set()
        if name not in allowed | {ORDERS}:
            problems |= used & ORDER_CLASSES
        if name != ORDERS:
            problems |= used & {"send"}
        if name != CLIENT:
            problems |= used & {"_ask"}
        if name not in MAY_USE_THE_WEB:
            # Also `from data_sources.client import requests`.
            problems |= {
                web for web in WEB_LIBRARIES if any(f".{i}".endswith(f".{web}") for i in imported)
            }
        if problems:
            found[name] = problems
    return found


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


def test_nothing_in_src_goes_around_the_orders_module() -> None:
    assert going_around(SRC, ALLOWED) == {}


def test_the_lists_name_modules_that_exist_and_need_it() -> None:
    known = modules(SRC)
    for name in MAY_USE_THE_WEB:
        assert imports(name, known[name], set(known)) & WEB_LIBRARIES, name
    assert ORDER_CLASSES <= words(known[ORDERS]) | {"PaperOrders"}
    assert "_ask" in words(known[CLIENT])
    text = known[ORDERS].read_text()
    assert all(f"class {name}" in text for name in ORDER_CLASSES)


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
        "from data_sources import alpaca\nalpaca.orders.x",
        "from data_sources import alpaca as a\na.orders.x",
        "import data_sources.alpaca\ndata_sources.alpaca.orders.x",
        "import data_sources as d\nd.alpaca.orders",
        "import src.data_sources.alpaca as a\na.orders",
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


@pytest.mark.parametrize(
    ("code", "problem"),
    [
        ("from somewhere import PaperOrders", "PaperOrders"),
        ("from somewhere import PaperOrders as P", "PaperOrders"),
        ("def act(tools):\n    tools.PaperOrders()", "PaperOrders"),
        ("def act(tools):\n    getattr(tools, 'PaperOrders')", "PaperOrders"),
        ("def act(tools):\n    tools._OrderClient()", "_OrderClient"),
        ("def act(client):\n    client.send('/v2/orders', {})", "send"),
        ("def act(client):\n    getattr(client, 'send')('/v2/orders', {})", "send"),
        ("def act(client):\n    client._ask('POST', '/v2/orders', {})", "_ask"),
        ("def act(client):\n    getattr(client, '_ask')", "_ask"),
        ("import requests", "requests"),
        ("from requests import post", "requests"),
        ("import requests.sessions as s", "requests"),
        ("import httpx", "httpx"),
        ("import urllib.request", "urllib.request"),
        ("from urllib import request", "urllib.request"),
        ("from urllib.request import urlopen", "urllib.request"),
        ("import urllib\nurllib.request.urlopen", "urllib.request"),
        ("import http.client", "http.client"),
        ("from http import client", "http.client"),
        ("from curl_cffi import requests as r", "curl_cffi"),
        ("import importlib\nimportlib.import_module('requests')", "requests"),
        ("from data_sources.client import requests", "requests"),
        ("from data_sources import client\nclient.requests.post", "requests"),
    ],
)
def test_an_agent_that_goes_around_it_is_found(made_up, code: str, problem: str) -> None:
    found = going_around(made_up(agents__trader=code), set())
    assert list(found) == ["agents.trader"]
    assert problem in found["agents.trader"]


def test_a_module_on_the_list_may_use_the_orders_but_not_the_client(made_up) -> None:
    src = made_up(agents__trader="x.PaperOrders\nx.send\nx._ask")
    assert going_around(src, {"agents.trader"}) == {"agents.trader": {"send", "_ask"}}


def test_a_harmless_agent_does_not_go_around(made_up) -> None:
    src = made_up(
        agents__trader="from urllib.parse import quote\nfrom data_sources.client import Answer\n"
        "text = 'please send requests'"
    )
    assert going_around(src, set()) == {}
