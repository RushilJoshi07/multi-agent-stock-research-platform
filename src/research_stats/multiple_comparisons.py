"""Multiple-comparisons correction, in two forms.

Test enough ideas and one passes by chance. Two deterministic corrections:

- correct_p_values (Benjamini-Hochberg) needs the full list of p-values, so it
  fits a batch of tests that are all finished.
- corrected_threshold (Bonferroni) needs only the count so far, so it fits
  tests judged one at a time.

Neither counts anything. The caller must track how many tests were run and
pass the real number; no code in Fathom does that yet.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel
from scipy.stats import false_discovery_control

BASE_ALPHA = 0.05


class MultipleComparisonsResult(BaseModel):
    p_values: list[float]
    adjusted_p_values: list[float]
    method: str


def correct_p_values(p_values: Sequence[float], method: str = "bh") -> MultipleComparisonsResult:
    """Adjust a list of p-values for multiple comparisons.

    method="bh" (Benjamini-Hochberg, controls false discovery rate) is the
    only method exposed for now — scipy.stats.false_discovery_control also
    supports "by" (Benjamini-Yekutieli, valid under arbitrary dependence
    between tests, more conservative); not exposed here because nothing in
    this project's design has established the tests it corrects are
    dependent in the way "by" exists to handle.
    """
    adjusted = false_discovery_control(list(p_values), method=method)
    return MultipleComparisonsResult(
        p_values=list(p_values),
        adjusted_p_values=adjusted.tolist(),
        method=method,
    )


def corrected_threshold(n_tests: int) -> float:
    """The p-value a test must be below to count as significant, when it is the
    n_tests-th one run: 0.05 shared equally between all of them (Bonferroni).

    For tests judged one at a time, where correct_p_values can't be used yet: a
    test that hasn't run has no p-value to put in the list. n_tests counts every
    test run so far, including this one and the ones that failed; 0 is treated as 1.
    Earlier tests were judged against looser thresholds, so the 5% holds for this
    test's count, not for the whole sequence of decisions.

    The old project also divided by a "search burden" of 1, 2 or 10, depending on
    how well a hypothesis was backed by literature. Dropped on import:
    docs/decisions/0009-corrected-threshold.md.
    """
    return BASE_ALPHA / max(1, n_tests)
