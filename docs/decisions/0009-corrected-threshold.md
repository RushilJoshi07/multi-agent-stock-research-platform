# 0009 · The corrected threshold counts tests only; the per-tier multiplier is dropped

Date: 2026-12-28 · Status: approved (dropping the multiplier: Phase 1 plan review, 2026-10-28)

## Context
Test enough trading ideas and some will look good by luck. At the usual cut-off of p < 0.05, about
one worthless idea in twenty passes. So the cut-off has to get stricter as more ideas are tested.

The old project did this in `corrected_threshold` (`src/agentic_core/verdict.py`, at `73ae58e`),
with two factors:

    threshold = 0.05 / (max(1, hypothesis_count) * TIER_SEARCH_BURDEN[grounding_tier])

`hypothesis_count` is how many ideas had been tested. The second factor made the cut-off stricter
for ideas with weaker backing in the research literature:

| Grounding tier | Multiplier | Meaning in the old project |
| --- | --- | --- |
| `local_corpus` | 1.0 | came from a paper in its curated collection |
| `whitelist_search` | 2.0 | a paper was found by live search, not curated |
| `none` | 10.0 | no paper behind it |

The old code calls these numbers provisional, "not a measurement". Fathom doesn't import the paper
collection or the literature search, so no idea in Fathom has a grounding tier.

## Decision
`research_stats.multiple_comparisons.corrected_threshold(n_tests)` returns `0.05 / max(1, n_tests)`.
The tier argument and the multiplier table are gone.

- `n_tests` is every test run so far, including this one and the ones that failed.
- A result counts as significant when its p-value is **below** the threshold, as in the old project.

## What this changes in reported significance
The new threshold equals the old one for `local_corpus`. For the other tiers it is 2 or 10 times
looser:

| Tests so far | New | Old `local_corpus` | Old `whitelist_search` | Old `none` |
| --- | --- | --- | --- | --- |
| 1 | 0.05 | 0.05 | 0.025 | 0.005 |
| 2 | 0.025 | 0.025 | 0.0125 | 0.0025 |
| 5 | 0.01 | 0.01 | 0.005 | 0.001 |
| 10 | 0.005 | 0.005 | 0.0025 | 0.0005 |

A worked example: the fifth idea tested comes back with p = 0.008.

- New: the threshold is 0.05 / 5 = 0.01. 0.008 is below it, so it is **significant**.
- Old, `local_corpus`: 0.05 / (5 × 1) = 0.01. **Significant.**
- Old, `whitelist_search`: 0.05 / (5 × 2) = 0.005. **Not significant.**
- Old, `none`: 0.05 / (5 × 10) = 0.001. **Not significant.**

So Fathom will report some results as significant that the old project would have rejected. No
p-value changes; only the line it is compared with. Results from the two projects can't be compared
by their significant / not significant label, only by p-value and test count.

## Options rejected
- **Keep the multiplier and always pass `local_corpus`.** The same numbers as now, but the code
  would claim every idea came from a curated paper, which is false.
- **Always pass `none` (10×), to be strict.** A chart pattern isn't "an idea with no paper" in the
  sense the 10 was made up for, and 10 was never measured. The threshold for the second test would
  be 0.0025, below the smallest p-value the luck test can give with its default 300 random runs
  (1/301 ≈ 0.0033). Nothing after the first test could ever pass.
- **Benjamini-Hochberg instead** (`correct_p_values`, also imported). It is less strict and suits a
  finished batch, but it needs every p-value at once. An idea judged today can't wait for tests
  that haven't run. It stays available for batches, such as scanning many patterns in one go.
- **No correction, only disclose the count.** The backtesting rules require both.

## Consequences
- The count is now the only protection against testing too much, so it must be the real one. Nothing
  in Fathom counts tests yet. Whatever runs them (the backtest lab, the pattern detectors) must
  store the count and show it next to the result.
- The luck test's default of 300 random runs can't give a p-value below 1/301. From the 16th test on
  the threshold is 0.003125, so nothing can pass, however good it is. A caller with 16 or more tests
  must raise `n_resamples` to at least `n_tests / 0.05` runs. This limit existed in the old
  project too, and arrived sooner there for the weaker tiers.
- The correction is not a guarantee over a whole sequence. The first idea is judged at 0.05, the
  second at 0.025, and so on. Over ten worthless ideas those chances add up to as much as 14.6%, not
  5%. Judging all ten together, with either method, avoids that.
- If ideas later get a measured quality score, a factor can come back, in a new decision note with
  the measurement behind it.
