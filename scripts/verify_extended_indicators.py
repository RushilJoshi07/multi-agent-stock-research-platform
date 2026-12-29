"""Execute-and-check verification for extended-tier indicator candidates.

Everything scripts/generate_extended_indicators.py wrote is verified=False and
untrusted until this script runs it for real. Five checks per entry:

1. Executes at declared min and max bounds without raising; DataFrame outputs
   match their column_prefix to exactly 1 column at both endpoints.
2. Per-parameter sensitivity: each declared param, varied alone, must actually
   change the output (the bbands `std` lesson -- pandas-ta silently accepts a
   dead param without raising).
3. Cross-check claims (e.g. "fast < slow") are execution-verified too, not taken
   on the LLM's word: violating the ordering must either fail or produce
   genuinely different output from satisfying it.
4. Non-NaN values exist in the tail after warmup, at both bounds.
5. No lookahead: a bar's value stays the same when later bars are added. Added in Fathom; the
   old project's four checks passed five indicators that fail this one.

Entries passing all five flip to verified=True; everything else stays
verified=False, which schema.py's IndicatorTerm validator already refuses to use
-- no new logic needed for "unverified means unusable."

Run: uv run python scripts/verify_extended_indicators.py, then
uv run ruff format src/backtester/extended_indicators.py (the renderer writes unformatted code).
"""

from __future__ import annotations

import sys
from dataclasses import replace
from datetime import date
from importlib.metadata import version
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _extended_codegen import (  # noqa: E402
    make_synthetic_ohlcv,
    param_midpoint,
    render_extended_indicators_module,
)

from backtester.extended_indicators import EXTENDED_INDICATORS  # noqa: E402
from backtester.indicators import (  # noqa: E402
    _NON_TUNABLE_PARAMS,
    IndicatorSpec,
    normalize_params,
    select_output_column,
)

LIB_VERSION = version("pandas_ta")
WARMUP_TAIL = 50

# Bars of history kept by the lookahead check (of make_synthetic_ohlcv's 1500). Spread out, and not
# all on the same weekday; the last one drops a single bar. Few are enough, because each one
# compares every earlier bar too, not only the last.
LOOKAHEAD_CUTS = (601, 1290, 1397, 1499)
# Short histories, inside the warm-up of most indicators, where a value may only be missing. Half of
# each parameter is added per setting (see _short_cuts). An indicator that fills its early bars from
# later ones is finished by bar 601, so only these can show it.
SHORT_LOOKAHEAD_CUTS = (2, 5, 20, 60, 200)
# Bars left alone when the rest of the history is replaced: with higher prices and wide daily
# ranges, or with lower prices and narrow ones.
CHANGED_FUTURES = ((2, "higher"), (60, "higher"), (60, "lower"))
# Each setting must give values at this many cuts, so skipped cuts can't make a check pass empty.
MIN_COMPARED_CUTS = 3


# ---------------------------------------------------------------------------
# Low-level comparisons shared by the sensitivity and cross-check tests
# ---------------------------------------------------------------------------


def _outputs_differ(a: pd.Series, b: pd.Series, atol: float = 1e-9, rtol: float = 1e-6) -> bool:
    """True if two outputs are meaningfully different. NaN-vs-NaN at the same
    position counts as agreement (both sides simply lack a value there, e.g.
    during warmup), not a difference -- otherwise every comparison involving
    warmup NaNs would trivially read as "different" regardless of the real values."""
    arr_a = np.asarray(a, dtype=float)
    arr_b = np.asarray(b, dtype=float)
    if arr_a.shape != arr_b.shape:
        return True
    return not np.allclose(arr_a, arr_b, atol=atol, rtol=rtol, equal_nan=True)


def _has_non_nan_after_warmup(series: pd.Series, tail: int = WARMUP_TAIL) -> bool:
    arr = np.asarray(series, dtype=float)
    tail_vals = arr[-tail:] if len(arr) >= tail else arr
    return bool(np.isfinite(tail_vals).any())


def _run(spec: IndicatorSpec, data: pd.DataFrame, params: dict[str, float]) -> pd.Series:
    args = [data[field] for field in spec.inputs]
    result = spec.fn(*args, **normalize_params(params))
    if result is None:
        raise ValueError("returned None")
    if not isinstance(result, (pd.Series, pd.DataFrame)):
        # Defense in depth: generation already excludes non-Series/DataFrame
        # returns (e.g. ichimoku's tuple[DataFrame, DataFrame]), but a spec could
        # in principle behave differently at a param combination generation never
        # sampled -- fail this as a normal rejection, not an unhandled crash.
        raise ValueError(
            f"unsupported return type {type(result).__name__} (expected Series or DataFrame)"
        )
    return select_output_column(result, spec.column_prefix)


# ---------------------------------------------------------------------------
# Check 3 support: constructing a genuine satisfied/violated pair of orderings
# ---------------------------------------------------------------------------


def _cross_check_orderings(
    cross_check: dict, params: dict[str, tuple[float, float]]
) -> tuple[dict[str, float], dict[str, float] | None]:
    """(satisfied_values, violated_values) for the cross_check's two params, or
    (satisfied_values, None) if no violating combination exists within the
    declared bounds -- meaning the constraint is structurally guaranteed by the
    bounds themselves (e.g. left's whole range sits below right's whole range),
    which is a stronger guarantee than an execution test could give anyway."""
    left, right = cross_check["left"], cross_check["right"]
    left_lo, left_hi = params[left]
    right_lo, right_hi = params[right]
    t = cross_check["type"]

    if t == "less_than":
        satisfied = {left: left_lo, right: right_hi}
        violated = {left: left_hi, right: right_lo} if left_hi >= right_lo else None
    elif t == "greater_than":
        satisfied = {left: left_hi, right: right_lo}
        violated = {left: left_lo, right: right_hi} if left_lo <= right_hi else None
    else:  # not_equal
        satisfied = (
            {left: left_lo, right: right_hi}
            if left_lo != right_hi
            else {left: left_lo, right: right_lo}
        )
        overlap_lo, overlap_hi = max(left_lo, right_lo), min(left_hi, right_hi)
        violated = {left: overlap_lo, right: overlap_lo} if overlap_lo <= overlap_hi else None

    return satisfied, violated


# ---------------------------------------------------------------------------
# The five checks
# ---------------------------------------------------------------------------


def verify_execution_and_shape(
    spec: IndicatorSpec, data: pd.DataFrame
) -> tuple[pd.Series, pd.Series]:
    min_params = {p: lo for p, (lo, hi) in spec.params.items()}
    max_params = {p: hi for p, (lo, hi) in spec.params.items()}
    return _run(spec, data, min_params), _run(spec, data, max_params)


def verify_non_nan(series_min: pd.Series, series_max: pd.Series) -> tuple[bool, str | None]:
    if not (_has_non_nan_after_warmup(series_min) and _has_non_nan_after_warmup(series_max)):
        return (
            False,
            f"no non-NaN values in the last {WARMUP_TAIL} bars at declared min or max bounds",
        )
    return True, None


def verify_sensitivity(spec: IndicatorSpec, data: pd.DataFrame) -> tuple[bool, str | None]:
    if not spec.params:
        return True, None
    baseline = {p: param_midpoint(b) for p, b in spec.params.items()}
    for pname, (lo, hi) in spec.params.items():
        try:
            series_lo = _run(spec, data, {**baseline, pname: lo})
            series_hi = _run(spec, data, {**baseline, pname: hi})
        except Exception as e:  # probing execution, any failure is a real verification result
            return False, f"execution failed while varying {pname!r} ({lo} vs {hi}): {e!r}"
        if not _outputs_differ(series_lo, series_hi):
            return (
                False,
                f"varying {pname!r} between {lo} and {hi} produced no change in output "
                "(dead param)",
            )
    return True, None


def verify_cross_check(spec: IndicatorSpec, data: pd.DataFrame) -> tuple[bool, str | None]:
    if spec.cross_check is None:
        return True, None
    satisfied, violated = _cross_check_orderings(spec.cross_check, spec.params)
    if violated is None:
        return True, None  # structurally guaranteed by the bounds themselves

    baseline = {p: param_midpoint(b) for p, b in spec.params.items()}
    try:
        series_satisfied = _run(spec, data, {**baseline, **satisfied})
    except Exception as e:
        return (
            False,
            f"cross_check {spec.cross_check!r}: execution at the satisfied ordering raised: {e!r}",
        )

    try:
        series_violated = _run(spec, data, {**baseline, **violated})
    except Exception:  # violating the ordering breaking the function IS the constraint being real
        return True, None

    if not _outputs_differ(series_satisfied, series_violated):
        return False, (
            f"cross_check {spec.cross_check!r} unverified: violating the ordering executed "
            f"cleanly and produced output indistinguishable from the satisfied ordering -- the "
            f"claimed constraint isn't load-bearing"
        )
    return True, None


def lookahead_settings(spec: IndicatorSpec) -> list[dict[str, float]]:
    """The parameter sets to try for lookahead, which can depend on a parameter: the library's
    defaults (a rule may leave every param out); all params at min, middle and max; and each param
    at its min and max with the others in the middle.

    Rules can't use a set that breaks the spec's cross_check (fast < slow), so there the param that
    must be larger is raised to just above the other one.
    """
    low = {p: lo for p, (lo, hi) in spec.params.items()}
    high = {p: hi for p, (lo, hi) in spec.params.items()}
    middle = {}
    for p, (lo, hi) in spec.params.items():
        mid = param_midpoint((lo, hi))  # a whole number, so outside narrow bounds like (0.01, 0.1)
        middle[p] = mid if lo <= mid <= hi else (lo + hi) / 2

    candidates = [{}, low, middle, high]
    for p in spec.params:
        candidates += [{**middle, p: low[p]}, {**middle, p: high[p]}]

    settings: list[dict[str, float]] = []
    for params in candidates:
        if spec.cross_check and params:
            params = _respect_cross_check(spec, params)
        if params not in settings:
            settings.append(params)
    return settings


def _respect_cross_check(spec: IndicatorSpec, params: dict[str, float]) -> dict[str, float]:
    left, right = spec.cross_check["left"], spec.cross_check["right"]
    smaller, larger = (right, left) if spec.cross_check["type"] == "greater_than" else (left, right)
    if spec.cross_check["type"] == "not_equal":
        broken = params[left] == params[right]
    else:
        broken = params[smaller] >= params[larger]
    if not broken:
        return params
    return {**params, larger: min(params[smaller] + 1, spec.params[larger][1])}


def _short_cuts(params: dict[str, float]) -> set[int]:
    return {*SHORT_LOOKAHEAD_CUTS, *(int(value // 2) for value in params.values() if value >= 4)}


def _with_changed_future(data: pd.DataFrame, cut: int, kind: str) -> pd.DataFrame:
    """The same first `cut` bars, then very different ones."""
    changed = data.copy()
    later = changed.index[cut:]
    if kind == "higher":  # double the price, a range that contains every earlier bar, busy
        changed.loc[later, ["open", "close"]] *= 2
        changed.loc[later, "high"] *= 3
        changed.loc[later, "low"] /= 3
        changed.loc[later, "volume"] *= 7
    else:  # a tenth of the price, almost no range, quiet
        close = changed.loc[later, "close"] / 10
        changed.loc[later, "open"] = close
        changed.loc[later, "close"] = close
        changed.loc[later, "high"] = close * 1.0001
        changed.loc[later, "low"] = close * 0.9999
        changed.loc[later, "volume"] /= 7
    return changed


def verify_no_lookahead(spec: IndicatorSpec, data: pd.DataFrame) -> tuple[bool, str | None]:
    """A bar's value must not depend on later bars (Sacred Gate 1).

    Indicators are computed over the whole history before a backtest replays it, so one that uses
    later bars hands a rule the future. Two comparisons with the full-history values, on every bar
    they share. NaN must match NaN: a zigzag's pivot is NaN until later bars confirm it.

    1. Later bars removed, at each cut. A cut with too little history to compute is skipped.
    2. Later bars replaced, once with higher prices and once with lower. The length stays the same,
       so nothing is skipped. It also depends less on luck: CDL_INSIDE compares its first bar with
       the last one, and on this data removing bars almost never changed the answer. Both
       directions are needed, because "the last price is higher" stays true if prices only rise.

    This samples prices and settings, so a pass is strong evidence, not proof. HT_TRENDLINE passed
    on this data with a setting that looked ahead on other prices (see _NON_TUNABLE_PARAMS).
    """
    changed = [(cut, _with_changed_future(data, cut, kind)) for cut, kind in CHANGED_FUTURES]
    for params in lookahead_settings(spec):
        try:
            full = np.asarray(_run(spec, data, params), dtype=float)
            replaced = [(cut, _run(spec, future, params)) for cut, future in changed]
        except Exception as e:
            return False, f"lookahead not checked: execution with params {params} raised: {e!r}"

        removed = []
        for cut in sorted({*LOOKAHEAD_CUTS, *_short_cuts(params)}):
            try:
                removed.append((cut, _run(spec, data.iloc[:cut], params)))
            except Exception:  # too little history for these params
                continue
        with_values = sum(bool(np.isfinite(np.asarray(v, float)).any()) for _, v in removed)

        # Float noise only. On the machine this was written on, honest indicators match exactly;
        # the slack is for CPUs that add the same numbers in another order. The smallest real
        # lookahead found (VHM) is off by far more than this.
        noise = 1e-12 * np.max(np.abs(full[np.isfinite(full)]), initial=0.0)
        for how, pairs in (("removed", removed), ("replaced", replaced)):
            for cut, values in pairs:
                early = np.asarray(values, dtype=float)[:cut]
                same = np.isclose(early, full[:cut], rtol=1e-9, atol=noise, equal_nan=True)
                if not same.all():
                    bar = int(np.flatnonzero(~same)[-1])
                    return False, (
                        f"lookahead: with params {params}, bar {bar} is {full[bar]}, but "
                        f"{early[bar]} when the bars after bar {cut - 1} are {how}"
                    )
        if with_values < MIN_COMPARED_CUTS:
            return False, (
                f"lookahead not checked: with params {params}, only {with_values} cuts gave values"
            )
    return True, None


def verify_one(spec: IndicatorSpec, data: pd.DataFrame) -> tuple[bool, str | None]:
    fixed = sorted(_NON_TUNABLE_PARAMS & spec.params.keys())
    if fixed:
        return False, f"lets a rule set {fixed}, which must stay at the library's default"

    try:
        series_min, series_max = verify_execution_and_shape(spec, data)
    except Exception as e:  # noqa: BLE001
        return False, f"execution at declared bounds raised: {e!r}"

    for check in (
        lambda: verify_non_nan(series_min, series_max),
        lambda: verify_sensitivity(spec, data),
        lambda: verify_cross_check(spec, data),
        lambda: verify_no_lookahead(spec, data),
    ):
        ok, reason = check()
        if not ok:
            return False, reason

    return True, None


def main() -> None:
    data = make_synthetic_ohlcv()

    updated: dict[str, IndicatorSpec] = {}
    rejected: dict[str, str] = {}
    verified_count = 0
    already_verified_count = 0

    for name, spec in EXTENDED_INDICATORS.items():
        if spec.verified:
            updated[name] = spec
            already_verified_count += 1
            continue

        try:
            ok, reason = verify_one(spec, data)
        except Exception as e:  # noqa: BLE001 -- one entry's unexpected failure must not abort the whole run
            ok, reason = False, f"verification raised an unexpected exception: {e!r}"

        if ok:
            updated[name] = replace(
                spec,
                verified=True,
                verified_on=date.today(),
                lib_version=LIB_VERSION,
                lookahead=False,
            )
            verified_count += 1
        else:
            updated[name] = spec
            rejected[name] = reason or "unknown"

    out_path = (
        Path(__file__).resolve().parent.parent / "src" / "backtester" / "extended_indicators.py"
    )
    out_path.write_text(render_extended_indicators_module(updated))

    total = len(EXTENDED_INDICATORS)
    print(f"Verified this run: {verified_count}/{total - already_verified_count} candidates")
    if already_verified_count:
        print(f"Already verified from a previous run (left unchanged): {already_verified_count}")
    print(f"Rejected: {len(rejected)}")
    for name, reason in sorted(rejected.items()):
        print(f"  {name}: {reason}")
    print(f"\nRewrote {out_path}")


if __name__ == "__main__":
    main()
