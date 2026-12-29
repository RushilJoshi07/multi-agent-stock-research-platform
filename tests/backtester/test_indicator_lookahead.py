"""Sacred Gate 1 for indicators: no indicator a rule can use may look at later bars.

Indicators are computed over the whole history before the replay starts, and the replay then shows
the rule values up to the current bar. That is only safe if a bar's value doesn't depend on bars
after it. The old project never checked this, and five of its "verified" indicators failed.
"""

import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pandas_ta as ta
import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from _extended_codegen import (  # noqa: E402
    make_synthetic_ohlcv,
    render_extended_indicators_module,
)
from verify_extended_indicators import (  # noqa: E402
    lookahead_settings,
    verify_no_lookahead,
    verify_one,
)

from backtester.indicators import (  # noqa: E402
    _NON_TUNABLE_PARAMS,
    IndicatorSpec,
    _numeric_tunable_params,
)
from backtester.registry import ALL_INDICATORS  # noqa: E402
from backtester.schema import IndicatorTerm, StrategyRule  # noqa: E402

# One entry per output column a rule can select.
USABLE = sorted(name for name, spec in ALL_INDICATORS.items() if spec.verified)

# Verified in the old project, blocked in Fathom.
BLOCKED = ["CDL_INSIDE", "VHM", "ZIGZAGD", "ZIGZAGS", "ZIGZAGV"]


@pytest.fixture(scope="module")
def ohlcv() -> pd.DataFrame:
    return make_synthetic_ohlcv()


@pytest.mark.parametrize("name", USABLE)
def test_usable_indicator_does_not_look_ahead(name, ohlcv):
    ok, reason = verify_no_lookahead(ALL_INDICATORS[name], ohlcv)
    assert ok, f"{name}: {reason}"


@pytest.mark.parametrize("name", USABLE)
def test_every_setting_checked_is_one_a_rule_may_use(name):
    """Otherwise the check above could spend itself on settings the schema refuses."""
    spec = ALL_INDICATORS[name]
    settings = lookahead_settings(spec)
    for params in settings:
        IndicatorTerm(name=name, params=params)
    for param, bounds in spec.params.items():
        values = {params[param] for params in settings if params}
        assert bounds[1] in values, f"{param} never tried at its maximum"
        if not (spec.cross_check and param in spec.cross_check.values()):
            assert bounds[0] in values, f"{param} never tried at its minimum"


def test_the_blocked_list_is_exactly_these_five():
    assert sorted(name for name, spec in ALL_INDICATORS.items() if spec.lookahead) == BLOCKED


@pytest.mark.parametrize("name", BLOCKED)
def test_a_rule_using_a_blocked_indicator_is_refused(name):
    """Through the whole rule, as JSON, which is how a proposed rule would arrive."""
    rule = {
        "name": "peek",
        "description": "uses an indicator that sees later prices",
        "entry": {
            "kind": "leaf",
            "comparison": {
                "left": {"kind": "indicator", "name": name},
                "op": "gt",
                "right": {"kind": "constant", "value": 0},
            },
        },
        "exit_after_bars": 5,
    }
    with pytest.raises(ValidationError, match=f"'{name}' is blocked.*lookahead"):
        StrategyRule.model_validate(rule)
    rule["entry"]["comparison"]["left"]["name"] = "OBV"  # the rule is otherwise fine
    StrategyRule.model_validate(rule)


@pytest.mark.parametrize("name", BLOCKED)
def test_the_verify_script_cannot_reverify_a_blocked_indicator(name, ohlcv):
    ok, reason = verify_one(ALL_INDICATORS[name], ohlcv)
    assert ok is False
    assert reason.startswith("lookahead: ")


def test_rewriting_the_generated_file_keeps_the_block():
    source = render_extended_indicators_module({"VHM": ALL_INDICATORS["VHM"]})
    assert "verified=False" in source
    assert "lookahead=True" in source


def test_ht_trendline_does_not_look_ahead_on_steadily_rising_prices(ohlcv):
    """Its early bars average up to 50 prices back, past the start of the history, where the library
    reads from the end instead. On the usual test prices that doesn't happen; on these it does.
    The library's default hides those bars (prenan=63), and a rule must not be able to show them."""
    rising = ohlcv.copy()
    for column in ("open", "high", "low", "close"):
        rising[column] = 100.0 + np.arange(len(rising))
    ok, reason = verify_no_lookahead(ALL_INDICATORS["HT_TRENDLINE"], rising)
    assert ok, reason


def test_a_rule_cannot_uncover_the_bars_ht_trendline_hides():
    IndicatorTerm(name="HT_TRENDLINE")
    with pytest.raises(ValidationError, match="'prenan'.*future prices"):
        IndicatorTerm(name="HT_TRENDLINE", params={"prenan": 1})


def test_regenerating_never_offers_a_param_that_shows_the_future(ohlcv):
    """The generator asks _numeric_tunable_params which params a rule may set, and the verify script
    refuses a spec that offers one of the fixed params anyway."""
    assert "prenan" not in _numeric_tunable_params(ta.ht_trendline)
    old_spec = replace(ALL_INDICATORS["HT_TRENDLINE"], params={"prenan": (0.0, 1.0)})
    ok, reason = verify_one(old_spec, ohlcv)
    assert ok is False
    assert "prenan" in reason
    for name in USABLE:
        assert not _NON_TUNABLE_PARAMS & ALL_INDICATORS[name].params.keys(), name


# The check itself must be able to fail, for each way of peeking.


def _next_close(close, length=5):
    return close.shift(-1)


def _centered_average(close, length=5):
    return close.rolling(5, center=True).mean()


def _compared_with_all_history(close, length=5):
    return (close - close.mean()) / close.std()


def _peeks_only_at_the_longest_setting(close, length=5):
    return close.shift(-1) if length == 100 else close.rolling(length).mean()


def _peeks_only_in_the_middle(close, length=5):
    return close.shift(-1) if length == 51 else close.rolling(length).mean()


def _fills_early_bars_from_later_ones(close, length=5):
    return close.rolling(length).mean().bfill()


def _fills_early_bars_but_refuses_short_data(close, length=5):
    """Returns None on a short history, as pandas-ta does, so cutting the data shows nothing."""
    return None if len(close) < length else close.rolling(length).mean().bfill()


def _compares_the_first_bar_with_the_last(close, length=5):
    """np.roll wraps around: bar 0's "previous bar" is the last one. CDL_INSIDE does this."""
    return pd.Series(np.where(close < np.roll(close, 1), 1.0, 0.0), index=close.index)


def _four_times_the_previous_bar(close, length=5):
    """Also wraps around, but here the first bar's answer changes only if the last price is much
    lower."""
    return pd.Series(np.where(np.roll(close, 1) * 4 < close, 1.0, 0.0), index=close.index)


def _honest_average(close, length=5):
    return close.rolling(length).mean()


def _spec(fn) -> IndicatorSpec:
    return IndicatorSpec(fn=fn, inputs=("close",), params={"length": (2.0, 100.0)})


@pytest.mark.parametrize(
    "fn",
    [
        _next_close,
        _centered_average,
        _compared_with_all_history,
        _peeks_only_at_the_longest_setting,
        _peeks_only_in_the_middle,
        _fills_early_bars_from_later_ones,
        _fills_early_bars_but_refuses_short_data,
        _compares_the_first_bar_with_the_last,
        _four_times_the_previous_bar,
    ],
)
def test_the_check_catches_planted_lookahead(fn, ohlcv):
    ok, reason = verify_no_lookahead(_spec(fn), ohlcv)
    assert ok is False
    assert reason.startswith("lookahead: ")


def test_the_check_accepts_an_honest_indicator(ohlcv):
    assert verify_no_lookahead(_spec(_honest_average), ohlcv) == (True, None)


def test_an_indicator_that_could_not_be_checked_is_not_accepted(ohlcv):
    def always_nan(close, length=5):
        return pd.Series(np.nan, index=close.index)

    ok, reason = verify_no_lookahead(_spec(always_nan), ohlcv)
    assert ok is False
    assert "not checked" in reason


def test_an_indicator_compared_at_too_few_cuts_is_not_accepted(ohlcv):
    """Cuts with too little history are skipped. Skipping nearly all of them must not pass."""

    def needs_almost_everything(close, length=5):
        return close.rolling(5).mean() if len(close) > 1300 else None

    ok, reason = verify_no_lookahead(_spec(needs_almost_everything), ohlcv)
    assert ok is False
    assert "only 2 cuts gave values" in reason
