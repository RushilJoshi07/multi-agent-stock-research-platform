"""A backtest with no trades is a result, not a crash.

backtesting.py gives NaN for the win rate and Sharpe ratio when nothing traded. JSON has no NaN,
so the old engine's result turned into nulls that its own model then refused to read back.
"""

import math

import pandas as pd
import pytest
from backtesting import Backtest
from pydantic import ValidationError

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

METRICS = (
    "sharpe_ratio",
    "max_drawdown_pct",
    "annual_return_pct",
    "total_return_pct",
    "win_rate_pct",
)

# RSI is always between 0 and 100, so this entry can never fire.
IMPOSSIBLE_RULE = StrategyRule(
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


@pytest.fixture
def no_trade_result(synthetic_data) -> BacktestResult:
    return run_backtest(synthetic_data, make_rule_strategy(IMPOSSIBLE_RULE), ticker="SYNTHETIC")


@pytest.fixture
def trading_stats(synthetic_data) -> pd.Series:
    """backtesting.py's own output for a rule that trades."""
    strategy = make_rule_strategy(KNOWN_STRATEGIES["sma_10_30_crossover"])
    return Backtest(synthetic_data, strategy, commission=0.001, finalize_trades=True).run()


def parse(stats: pd.Series) -> BacktestResult:
    return BacktestResult.from_stats(
        stats, ticker="X", commission=0.001, indicators_used=[], extended_indicators_used=[]
    )


def test_an_impossible_rule_gives_a_clean_no_trades_result(no_trade_result):
    assert no_trade_result.no_trades is True
    assert no_trade_result.num_trades == 0
    assert no_trade_result.trade_returns == []
    assert no_trade_result.exit_bars == []
    # Undefined without trades, so missing, never 0.
    assert no_trade_result.win_rate_pct is None
    assert no_trade_result.sharpe_ratio is None
    # Really zero: the cash never moved.
    assert no_trade_result.total_return_pct == 0
    assert no_trade_result.max_drawdown_pct == 0


def test_a_no_trades_result_survives_a_json_round_trip(no_trade_result):
    restored = BacktestResult.model_validate_json(no_trade_result.model_dump_json())
    assert restored == no_trade_result
    assert restored.no_trades is True


def test_a_rule_that_trades_has_no_trades_false_and_numeric_metrics(synthetic_data):
    """The other direction: the clean result isn't hard-coded."""
    strategy = make_rule_strategy(KNOWN_STRATEGIES["sma_10_30_crossover"])
    result = run_backtest(synthetic_data, strategy, ticker="SYNTHETIC")
    assert result.no_trades is False
    assert result.num_trades > 0
    for name in METRICS:
        value = getattr(result, name)
        assert isinstance(value, float) and math.isfinite(value), f"{name} is {value!r}"
    assert BacktestResult.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_an_undefined_metric_becomes_none_even_with_trades(trading_stats, bad):
    trading_stats["Return (Ann.) [%]"] = bad
    result = parse(trading_stats)
    assert result.annual_return_pct is None
    assert result.sharpe_ratio is not None
    assert result.no_trades is False


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_the_model_refuses_nan_and_infinity(no_trade_result, bad):
    fields = no_trade_result.model_dump()
    with pytest.raises(ValidationError, match="finite number"):
        BacktestResult(**{**fields, "sharpe_ratio": bad})
    with pytest.raises(ValidationError, match="finite number"):
        BacktestResult(**{**fields, "trade_returns": [bad]})


def test_a_missing_trade_count_is_an_error_not_zero_trades(trading_stats):
    with pytest.raises(KeyError, match="# Trades"):
        parse(trading_stats.drop("# Trades"))
