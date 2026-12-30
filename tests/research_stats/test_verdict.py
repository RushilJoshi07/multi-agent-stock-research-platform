"""The verdict of the luck test: what it says must have been possible to say.

The p-value can't be smaller than 1 / (runs + 1). With 300 random runs that is 0.0033, and from the
16th rule on the threshold is lower than that: no rule could pass, however good. Calling such a rule
"not significant" would be a statement about the test, dressed up as one about the rule.
"""

import pytest

from backtester.schema import KNOWN_STRATEGIES
from research_stats import significance
from research_stats.multiple_comparisons import corrected_threshold
from research_stats.significance import resamples_for, verdict
from research_stats.significance import test_significance as run_significance_test

RULE = KNOWN_STRATEGIES["sma_10_30_crossover"]


@pytest.mark.parametrize("n_tests", [1, 2, 15, 16, 100, 1000])
def test_the_chosen_number_of_runs_always_allows_a_pass(n_tests: int) -> None:
    threshold = corrected_threshold(n_tests)
    n = resamples_for(threshold)
    assert verdict(1 / (n + 1), n, threshold) == "significant"


def test_the_first_rule_still_gets_300_runs() -> None:
    assert resamples_for(corrected_threshold(1)) == 300
    assert resamples_for(corrected_threshold(16)) == 4800


@pytest.mark.parametrize("p_value", [1 / 301, 0.02, 0.9])
def test_too_few_runs_is_said_so_whatever_the_p_value(p_value: float) -> None:
    assert verdict(p_value, 300, corrected_threshold(16)) == "not enough random runs to judge"


def test_a_pass_that_is_only_just_impossible() -> None:
    """The p-value must be below the threshold. With 19 runs the best one is 1/20, exactly 0.05."""
    assert verdict(1 / 20, 19, 0.05) == "not enough random runs to judge"
    assert verdict(1 / 21, 20, 0.05) == "significant"
    assert verdict(2 / 21, 20, 0.05) == "not significant"


def test_no_p_value_is_not_a_judgement(synthetic_data) -> None:
    assert verdict(None, 0, 0.05) == "nothing to judge"


def test_the_result_carries_the_threshold_and_the_verdict(synthetic_data) -> None:
    result = run_significance_test(synthetic_data, RULE, n_resamples=20, n_tests=16)
    assert result.threshold == corrected_threshold(16)
    assert result.verdict == "not enough random runs to judge"
    result = run_significance_test(synthetic_data, RULE, n_resamples=20)
    assert (result.threshold, result.verdict) == (0.05, verdict(result.p_value, 20, 0.05))


def test_the_number_of_runs_follows_the_number_of_rules(synthetic_data, monkeypatch) -> None:
    monkeypatch.setattr(significance, "RUNS_PER_TEST", 25)
    assert run_significance_test(synthetic_data, RULE, n_tests=2).n_resamples == 50
