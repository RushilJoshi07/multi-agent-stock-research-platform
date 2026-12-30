# Phase 1 · Step 13: Stopped stocks, and a fresh S&P 500 list every week

Part of closing the open points of plan step 9, the [nightly job](step-11-nightly-job.md).

## 1. What this does, and what it doesn't

Two things made the nightly job fail for reasons that weren't failures:

1. **Companies that no longer trade.** AES was bought. No new price will ever come, so the job failed for it
   every night. Now a person records its last trading day, and the job leaves it out.
2. **An ageing member list.** The Phase 1 gate refuses an S&P 500 list older than 7 days, and nothing
   refreshed it. Now the job does, when the list is 4 days old.

It never decides **by itself** that a company is gone. And marking a stock deletes nothing.

## 2. The code, explained

### Marking a stock (`universe.py`, `mark_stopped`)

```
python -m data_pipeline.cli mark-stopped AES --last-day 2026-12-01 --reason "..." --source https://...
```

The reason and the web page are required. In a year, "why do we have no price for AES?" has to have an
answer that can be checked.

The mark is refused if a price is stored **after** the last day, because one of the two must be wrong.
AES and PSKY really have such a price: Yahoo's last quote, shaped like a day of trading. With
`--keep-later-prices` the mark is accepted, and every night the job prints:

```
DOUBTFUL price stored after its last trading day: 2026-12-04
```

Both prices were deleted later the same day, after a backup, so the job no longer prints this for them.

### Renamed is not the same as bought

| Case | Example | Effect |
| --- | --- | --- |
| Bought by another company | KVUE by KMB | Two companies, two histories |
| Same company, new ticker | PSKY is now SKYD | `--same-company`: a study across all stocks counts it once |

`one_ticker_per_company` does the second part. Without it, a study would count PSKY's history and SKYD's
copy of it as two pieces of evidence.

### The gaps are said out loud (`why_stopped`)

A marked stock isn't checked any more, so nobody would hear of its missing days again. AES lacks 59 trading
days, from 9 September to 1 December 2026, and Yahoo no longer has them. That is printed when the stock is
marked, and again every night.

### The weekly list (`nightly.py`)

```python
except Exception as exc:
```

Catching every error is normally bad style, because it hides bugs. Here it is on purpose. The list is an
extra, the prices are the job. The first version caught only download errors, and an empty Wikipedia page
raised a different kind, which would have cost that night's prices. The error is still printed as a
WARNING, together with the list's age.

The list comes from two sources, Wikipedia and the holdings of the SPY fund. A person can look at a
difference; a job at night can't. So the job stores a new list only if both agree, and otherwise keeps the
old one and warns.

## 3. Decisions and rejected alternatives

- **A person marks a stock, not code.** "No price for three days" also describes a Yahoo problem. A stock
  that drops out silently is worse than a job that complains.
- **4 days, not 6 or 7.** The gate refuses a list that is 7 days old, and nothing runs between Saturday 07:30 and
  Monday 23:30. It was 6 at first. Then a list stored on a Monday night was due on Sunday, when nothing runs, and was
  renewed on the next Monday night at the very moment it expired. If the Mac was asleep then, the gate failed. With 4, every
  list is renewed at least a day before that. A test walks through all ten run times of a week.
- **A stopped stock that is still in the newest list is a warning, not a failure.** The index provider can
  be a few days late, or another company may have been given the ticker.

## 4. Concepts introduced

- **Corporate action.** Something a company does that changes its shares: a split, a dividend, a merger.
- **Survivorship bias.** Studying only companies that still exist makes the past look better than it was.
  That is why marked stocks keep their prices.

## 5. Verification

Tests on the real test database cover: the job leaves out a marked stock, a wrong date is refused, missing
days and doubtful prices are named every night, a renamed company counts once, sources that disagree, and
three ways the list can break without stopping the prices.

On 2026-12-29 the five real stocks were marked:

| Ticker | Last trading day | How sure | Missing days before it |
| --- | --- | --- | --- |
| AES | 2026-12-01 | company filing | 59 |
| KVUE | 2026-10-30 | inferred: trading ceased on 2 November | 37 |
| TECH | 2026-12-01 | one website | 58 |
| WBD | 2026-10-05 | inferred: SKYD began on 6 October | 19 |
| PSKY | 2026-10-05 | inferred: SKYD began on 6 October | 19 |

**What this doesn't prove:** the missing days are gone for good with Yahoo. Another source would have to
fill them.

## 6. Interview defense

**Why not delete stocks that stopped trading?** A backtest over 2020 must include the companies that
existed in 2020. Removing the ones that were bought or failed later would be looking into the future.

**What if the mark is wrong? (hard)** `mark-active` takes it back, and the next run fetches what is missing.
Two things point at a wrong mark: a stored price after the last day, and the ticker in a newer index list.

## 7. What comes next

The schedule gets installed, and one night has to pass by itself.
