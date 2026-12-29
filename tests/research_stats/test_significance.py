"""Tests for research_stats/significance.py -- the Monte Carlo significance
test against a randomized-entry control.

Component 8 (Stage 4) formal coverage for Component 6.
"""

import math

import numpy as np
import pandas as pd

from backtester.engine import run_backtest
from backtester.schema import (
    KNOWN_STRATEGIES,
    Comparison,
    Condition,
    ConstantTerm,
    IndicatorTerm,
    StrategyRule,
)
from research_stats.significance import SignificanceResult
from research_stats.significance import test_significance as run_significance_test

STATISTICS = (
    "observed_sharpe",
    "p_value",
    "null_mean_sharpe",
    "null_std_sharpe",
    "null_mean_trades",
    "null_std_trades",
)

_N_RESAMPLES = 20  # small on purpose -- these are correctness checks, not precision checks


def test_p_value_is_a_valid_probability(synthetic_data):
    result = run_significance_test(
        synthetic_data,
        KNOWN_STRATEGIES["sma_10_30_crossover"],
        ticker="SYNTHETIC",
        n_resamples=_N_RESAMPLES,
        seed=0,
    )
    assert 0.0 <= result.p_value <= 1.0
    assert result.observed_num_trades > 0
    assert result.n_resamples == _N_RESAMPLES


def test_real_scipy_rvs_tuple_shaped_size_is_handled(synthetic_data):
    """Regression test for a real bug: scipy.stats.monte_carlo_test calls rvs
    with size as a TUPLE (e.g. (20, 1)), not a plain int -- confirmed by
    direct testing during Component 6's build, after an offline toy check
    (which used numpy's tuple-tolerant `size=` parameter) failed to catch it.
    This isn't a mock or a reimplementation of the fix in isolation -- it's a
    real call to test_significance, which is the only way rvs's handling of
    scipy's actual size argument shape is genuinely exercised. If the
    isinstance(size, tuple) handling in significance.py's rvs regressed back
    to assuming size is always a plain int, this call would fail immediately
    with "'tuple' object cannot be interpreted as an integer" -- it doesn't."""
    result = run_significance_test(
        synthetic_data,
        KNOWN_STRATEGIES["sma_10_30_crossover"],
        ticker="SYNTHETIC",
        n_resamples=_N_RESAMPLES,
        seed=0,
    )
    assert result.n_resamples == _N_RESAMPLES


def test_same_seed_gives_identical_p_value(synthetic_data):
    rule = KNOWN_STRATEGIES["sma_10_30_crossover"]
    a = run_significance_test(
        synthetic_data, rule, ticker="SYNTHETIC", n_resamples=_N_RESAMPLES, seed=5
    )
    b = run_significance_test(
        synthetic_data, rule, ticker="SYNTHETIC", n_resamples=_N_RESAMPLES, seed=5
    )
    assert a.p_value == b.p_value
    assert a.null_mean_sharpe == b.null_mean_sharpe


def test_zero_real_trades_gives_a_clean_no_trades_result(monkeypatch):
    """A rule whose entry condition can structurally never fire (RSI is
    bounded [0,100]; crosses_below -100 is unreachable) must be reported as
    "no trades" before any random control is attempted -- there's no "same
    trade frequency" to compare against when the real frequency is zero.

    The old project's version of this test expected a ValueError here. Phase 1
    step 6b changed that on purpose: no trades is a result, not a crash."""
    rule = StrategyRule(
        name="impossible",
        description="RSI can never cross below -100",
        entry=Condition(
            kind="leaf",
            comparison=Comparison(
                left=IndicatorTerm(name="RSI", params={"length": 14}),
                op="crosses_below",
                right=ConstantTerm(value=-100),
            ),
        ),
        exit_after_bars=5,
    )
    rng = np.random.default_rng(1)
    n = 300
    close = 100.0 * np.exp(np.cumsum(rng.normal(0.0003, 0.01, n)))
    df = pd.DataFrame(
        {
            "Open": close,
            "High": close * 1.01,
            "Low": close * 0.99,
            "Close": close,
            "Volume": 1_000_000.0,
        },
        index=pd.bdate_range("2020-01-01", periods=n, name="Date"),
    )
    runs = []

    def counting_run_backtest(*args, **kwargs):
        runs.append(1)
        return run_backtest(*args, **kwargs)

    monkeypatch.setattr("research_stats.significance.run_backtest", counting_run_backtest)
    result = run_significance_test(df, rule, ticker="SYNTHETIC", n_resamples=_N_RESAMPLES, seed=0)

    assert len(runs) == 1, "only the rule itself should have run, no random controls"
    assert result.no_trades is True
    assert result.observed_num_trades == 0
    assert result.n_resamples == 0
    for name in STATISTICS:
        assert getattr(result, name) is None, name
    assert SignificanceResult.model_validate_json(result.model_dump_json()) == result


def test_a_rule_that_trades_has_no_trades_false_and_numeric_statistics(synthetic_data):
    result = run_significance_test(
        synthetic_data, KNOWN_STRATEGIES["sma_10_30_crossover"], n_resamples=_N_RESAMPLES
    )
    assert result.no_trades is False
    for name in STATISTICS:
        assert math.isfinite(getattr(result, name)), name
    assert SignificanceResult.model_validate_json(result.model_dump_json()) == result


def _run_backtest_losing_the_sharpe_of(call_number, monkeypatch):
    """Make one run_backtest call (0 = the rule itself, 1 = the first control) report a Sharpe
    ratio that couldn't be computed, although it traded."""
    calls = []

    def fake(*args, **kwargs):
        result = run_backtest(*args, **kwargs)
        calls.append(1)
        if len(calls) - 1 == call_number:
            assert result.num_trades > 0
            return result.model_copy(update={"sharpe_ratio": None})
        return result

    monkeypatch.setattr("research_stats.significance.run_backtest", fake)
    return calls


def test_an_undefined_observed_sharpe_gives_no_p_value(synthetic_data, monkeypatch):
    """The old code passed NaN on. No control is ever >= NaN, so it scored the best p-value
    there is: missing data reported as strong evidence."""
    calls = _run_backtest_losing_the_sharpe_of(0, monkeypatch)
    result = run_significance_test(
        synthetic_data, KNOWN_STRATEGIES["sma_10_30_crossover"], n_resamples=_N_RESAMPLES
    )
    assert len(calls) == 1
    assert result.no_trades is False
    assert result.observed_num_trades > 0
    assert result.p_value is None
    assert result.observed_sharpe is None


def test_a_control_with_an_undefined_sharpe_is_redrawn(synthetic_data, monkeypatch):
    calls = _run_backtest_losing_the_sharpe_of(1, monkeypatch)
    result = run_significance_test(
        synthetic_data, KNOWN_STRATEGIES["sma_10_30_crossover"], n_resamples=_N_RESAMPLES
    )
    assert len(calls) == 1 + _N_RESAMPLES + 1  # the rule, the controls, one redraw
    assert math.isfinite(result.null_mean_sharpe)
