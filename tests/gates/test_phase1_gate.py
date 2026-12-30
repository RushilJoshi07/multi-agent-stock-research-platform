"""Phase 1 gate (docs/plan.md, Phase 1 "Done when"):
1. all imported tests pass;
2. every S&P 500 ticker's latest price is from the last trading day;
3. a backtest with zero trades returns a clean result.

Run with `make gate PHASE=1`. Condition 2 reads the real `fathom` database, read-only. On a trading
day it needs that day's prices from two hours after the close, so in the evening run `make nightly`
first. Not here:
- "the nightly job ran by itself", which only a real night can show. Either scheduled run counts,
  23:30 or 07:30, if it exits 0 with every active stock up to date (docs/decisions/0010);
- the one imported test that calls Yahoo. The gate checks only that it still exists.
"""

import ast
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from backtester.engine import run_backtest
from backtester.result import BacktestResult
from backtester.schema import (
    KNOWN_STRATEGIES,
    Comparison,
    Condition,
    ConstantTerm,
    IndicatorTerm,
    StrategyRule,
)
from backtester.strategies.rule_strategy import make_rule_strategy
from core.db import get_engine
from core.market_calendar import last_completed_session
from data_pipeline.db.models import PriceBar, UniverseSnapshot
from data_pipeline.freshness import stale_members
from data_pipeline.universe import stopped_tickers
from data_pipeline.universe_snapshot import newest_members
from research_stats.significance import test_significance as run_significance_test

pytestmark = pytest.mark.gate

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = json.loads((Path(__file__).parent / "phase1_imported_tests.json").read_text())


# 1. All imported tests pass.


def missing_or_not_passed(report: ET.Element, folder: str, names: list[str]) -> list[str]:
    """Names of `folder`'s tests that didn't run, or had any case that didn't pass."""
    results: dict[str, bool] = {}
    for case in report.iter("testcase"):
        if case.get("classname", "").startswith(f"tests.{folder}."):
            name = case.get("name", "").split("[")[0]
            bad = any(case.find(tag) is not None for tag in ("failure", "error", "skipped"))
            results[name] = results.get(name, True) and not bad
    return [name for name in names if not results.get(name)]


@pytest.fixture(scope="module")
def suite(tmp_path_factory) -> tuple[subprocess.CompletedProcess, ET.Element]:
    """The default test suite (what `make test` runs), in a process of its own."""
    xml = tmp_path_factory.mktemp("gate") / "suite.xml"
    env = {k: v for k, v in os.environ.items() if k not in ("FATHOM_GATE", "FATHOM_ALLOW_LIVE")}
    command = [sys.executable, "-m", "pytest", "-q", f"--junitxml={xml}"]
    result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
    print(result.stdout[-2000:])
    return result, ET.parse(xml).getroot()


def test_the_default_suite_passes_with_nothing_skipped(suite) -> None:
    result, report = suite
    assert result.returncode == 0, result.stdout[-3000:]
    totals = report.find("testsuite").attrib
    assert (totals["failures"], totals["errors"], totals["skipped"]) == ("0", "0", "0")


@pytest.mark.parametrize("folder", list(MANIFEST["offline"]))
def test_every_imported_test_ran_and_passed(suite, folder: str) -> None:
    names = MANIFEST["offline"][folder]
    assert missing_or_not_passed(suite[1], folder, names) == []
    print(f"{folder}: {len(names)} imported tests ran and passed")


def test_the_imported_test_check_can_fail(suite) -> None:
    """A deleted, skipped or partly failing test is reported, not overlooked."""
    report = ET.fromstring(
        '<testsuites><testsuite><testcase classname="tests.x.test_a" name="test_ok"/>'
        '<testcase classname="tests.x.test_a" name="test_skipped"><skipped/></testcase>'
        '<testcase classname="tests.x.test_a" name="test_part[1]"/>'
        '<testcase classname="tests.x.test_a" name="test_part[2]"><failure/></testcase>'
        '<testcase classname="tests.y.test_a" name="test_elsewhere"/></testsuite></testsuites>'
    )
    names = ["test_ok", "test_skipped", "test_part", "test_elsewhere", "test_deleted"]
    assert missing_or_not_passed(report, "x", names) == names[1:]


def test_the_imported_live_test_still_exists() -> None:
    """It calls Yahoo, so the gate doesn't run it; it only checks that it wasn't dropped."""
    [(folder, names)] = MANIFEST["live"].items()
    found = {}
    for path in (ROOT / "tests" / folder).glob("test_*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.FunctionDef):
                found[node.name] = " ".join(ast.unparse(d) for d in node.decorator_list)
    for name in names:
        assert re.search(r"\bmark\.live\b", found[name])


# 2. Every S&P 500 ticker's latest price is from the last trading day.

# With an older member list, a company that joined since would be missing and nobody would notice.
MAX_SNAPSHOT_AGE = timedelta(days=7)


def is_recent(snapshot_at: datetime, now: datetime) -> bool:
    return now - snapshot_at < MAX_SNAPSHOT_AGE


def test_an_old_member_list_is_refused() -> None:
    stored = datetime(2026, 12, 22, 0, 0, tzinfo=UTC)
    assert is_recent(stored, datetime(2026, 12, 28, 23, 59, tzinfo=UTC))
    assert not is_recent(stored, datetime(2026, 12, 29, 0, 0, tzinfo=UTC))


def test_every_sp500_member_has_a_price_for_the_last_completed_session() -> None:
    through = last_completed_session(datetime.now(UTC))
    with Session(get_engine()) as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        database = session.scalar(text("SELECT current_database()"))
        newest = session.query(UniverseSnapshot.snapshot_at).order_by(
            UniverseSnapshot.snapshot_at.desc()
        )
        snapshot_at = newest.limit(1).scalar()
        members = session.query(UniverseSnapshot).filter_by(snapshot_at=snapshot_at).count()
        stale = stale_members(session, through)
        stopped = [
            row.ticker
            for row in stopped_tickers(session)
            if row.last_trading_day < through and row.ticker in newest_members(session)
        ]
    print(
        f"{database}: {members} members in the snapshot of {snapshot_at}; last completed session "
        f"{through}; {members - len(stale) - len(stopped)} up to date, {len(stopped)} no longer "
        f"trading {stopped}, {len(stale)} not up to date: "
        f"{ {ticker: str(day) for ticker, day in stale.items()} }"
    )
    assert database == "fathom"
    assert members > 490, "not a full S&P 500 list"
    assert is_recent(snapshot_at, datetime.now(UTC)), (
        "the member list is old: run universe-snapshot, then ingest"
    )
    assert stale == {}, "after the market's close plus two hours, `make nightly` must run first"


def test_the_freshness_check_can_fail(db_session: Session) -> None:
    """The same function on the test database, with one planted stale ticker."""
    through = last_completed_session(datetime.now(UTC))
    now = datetime.now(UTC)
    prices = {f"{k}_{p}": 1 for k in ("raw", "adj") for p in ("open", "high", "low", "close")}
    days: dict[str, date] = {"FRESH": through, "PLANTED": through - timedelta(days=5)}
    for ticker, day in days.items():
        db_session.add(UniverseSnapshot(snapshot_at=now, ticker=ticker, security_name=ticker))
        db_session.add(
            PriceBar(ticker=ticker, date=day, raw_volume=1, adj_volume=1, fetched_at=now, **prices)
        )
    assert stale_members(db_session, through) == {"PLANTED": days["PLANTED"]}


# 3. A backtest with zero trades returns a clean result.

# RSI is always between 0 and 100, so this can never buy.
IMPOSSIBLE = StrategyRule(
    name="impossible",
    description="buy when RSI(14) is below -100",
    entry=Condition(
        kind="leaf",
        comparison=Comparison(
            left=IndicatorTerm(name="RSI", params={"length": 14}),
            op="lt",
            right=ConstantTerm(value=-100),
        ),
    ),
    exit_after_bars=5,
)


def test_a_backtest_with_zero_trades_is_a_clean_result(synthetic_data) -> None:
    result = run_backtest(synthetic_data, make_rule_strategy(IMPOSSIBLE), ticker="SYNTHETIC")
    assert (result.no_trades, result.num_trades) == (True, 0)
    assert (result.win_rate_pct, result.sharpe_ratio) == (None, None)
    assert BacktestResult.model_validate_json(result.model_dump_json()) == result

    significance = run_significance_test(synthetic_data, IMPOSSIBLE, n_resamples=20)
    assert (significance.no_trades, significance.p_value) == (True, None)
    print(result.model_dump_json())


def test_a_backtest_that_trades_is_not_reported_as_no_trades(synthetic_data) -> None:
    strategy = make_rule_strategy(KNOWN_STRATEGIES["sma_10_30_crossover"])
    result = run_backtest(synthetic_data, strategy, ticker="SYNTHETIC")
    assert result.no_trades is False and result.num_trades > 0
    assert isinstance(result.win_rate_pct, float) and isinstance(result.sharpe_ratio, float)
