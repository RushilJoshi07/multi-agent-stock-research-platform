"""The safety switch for tests that call real external services (tests/conftest.py).

Runs pytest itself on a throwaway file that uses the real conftest hooks, once per value of
FATHOM_ALLOW_LIVE, and reads each sample test's outcome.
"""

import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parents[1]
ROOT = TESTS.parent

SAMPLE = """
import pytest

@pytest.mark.live
def test_live(): pass

@pytest.mark.live
@pytest.mark.enable_socket
def test_live_with_network(): pass

@pytest.mark.enable_socket
def test_marker_only(): pass

@pytest.mark.allow_hosts(["1.1.1.1"])
def test_hosts_only(): pass

def test_fixture_only(socket_enabled): pass

def test_ordinary(): pass
"""
LIVE = ["test_live", "test_live_with_network"]
NETWORK_NOT_LIVE = ["test_marker_only", "test_hosts_only", "test_fixture_only"]
OFF_VALUES = [None, "", "0", "true"]


def outcomes(folder: Path, allow: str | None, *args: str) -> dict[str, str]:
    (folder / "test_sample.py").write_text(SAMPLE)
    env = {k: v for k, v in os.environ.items() if k != "FATHOM_ALLOW_LIVE"}
    if allow is not None:
        env["FATHOM_ALLOW_LIVE"] = allow
    env["PYTHONPATH"] = f"{TESTS}{os.pathsep}{ROOT / 'src'}"
    command = [sys.executable, "-m", "pytest", "-p", "conftest", "-c", str(ROOT / "pyproject.toml")]
    command += ["--rootdir", str(folder), "-v", *args, str(folder / "test_sample.py")]
    out = subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True).stdout
    return dict(re.findall(r"::(\w+) (PASSED|SKIPPED|ERROR|FAILED)", out))


@pytest.fixture(scope="module")
def all_tests_selected(tmp_path_factory) -> dict[str | None, dict[str, str]]:
    """Outcomes per switch value, with `-m ''` so no marker filter hides a test."""
    values = [*OFF_VALUES, "1"]
    folders = [tmp_path_factory.mktemp("switch") for _ in values]
    with ThreadPoolExecutor() as pool:
        results = pool.map(
            lambda pair: outcomes(*pair, "-m", ""), zip(folders, values, strict=True)
        )
        return dict(zip(values, results, strict=True))


@pytest.mark.parametrize("allow", OFF_VALUES)
def test_live_tests_skip_unless_switched_on(all_tests_selected, allow: str | None) -> None:
    assert {name: all_tests_selected[allow].get(name) for name in LIVE} == dict.fromkeys(
        LIVE, "SKIPPED"
    )


def test_live_tests_run_when_switched_on(all_tests_selected) -> None:
    assert {name: all_tests_selected["1"].get(name) for name in LIVE} == dict.fromkeys(
        LIVE, "PASSED"
    )


@pytest.mark.parametrize("allow", [None, "1"])
def test_opening_the_network_needs_the_live_marker(all_tests_selected, allow: str | None) -> None:
    got = {name: all_tests_selected[allow].get(name) for name in NETWORK_NOT_LIVE}
    assert got == dict.fromkeys(NETWORK_NOT_LIVE, "ERROR")
    assert all_tests_selected[allow]["test_ordinary"] == "PASSED"


def test_the_default_run_leaves_live_tests_out_even_when_switched_on(tmp_path: Path) -> None:
    assert not set(LIVE) & set(outcomes(tmp_path, "1"))
