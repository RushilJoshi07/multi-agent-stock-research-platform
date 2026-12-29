# Phase 1 · Step 11: The nightly price job

Plan step 9 of [the Phase 1 plan](../../../plans/phase-1-import-foundations.md), section 7.

## 1. What this does, and what it doesn't

Prices go out of date every trading day. This job brings them up to date by itself. Each run does
three things, using the pipeline from [step 09](step-09-price-pipeline.md):

1. `ingest`: store every new day, up to the last finished trading day.
2. `check-actions`: look for new splits and dividends, and correct the older prices they change.
3. List every S&P 500 member that still has no price for the last trading day.

**It is written and tested, but not installed.** Nothing runs by itself yet. Installing changes the
Mac's own schedule, so a person does it, with `make nightly-install`.

It doesn't send an alert. A failure is written to a log file and to the exit code. Alerts are
planned for Phase 6.

## 2. The code, explained

### `src/data_pipeline/nightly.py`

```python
ingest = ingest_daily(tickers, now, session_factory)
actions = check_corporate_actions(tickers, now, session_factory)
```

**The order matters.** Say a stock splits 4-for-1 today. The new price, 100, is on the new scale.
Yesterday's stored 400 is on the old one. The second step sees the split and turns 400 into 100.

**Both steps run every time, even when no price is missing.** The first version stopped early if
every stock already had the latest price. The review found the flaw:

- On Friday the new prices arrive, but Yahoo refuses the split check.
- On Saturday every price is there, so the job says "Nothing to do" and reports success.
- The stock shows a fake 75% fall until the next trading day's run.

Now Saturday's run repeats the check and repairs it. The cost is about 500 extra requests on a day
without trading. The plan had asked for the job to do nothing on such days, so this is a deviation.

**The job keeps no "last run" date.** Each stock continues from its own newest stored day. If the
Mac was off for a week, the next run fetches the whole week.

```python
return not (self.ingest.failed or self.ingest.missing_bars or self.actions.failed or self.stale)
```

A run counts as good only if all four are empty. `stale` looks at the result, not at the work: even
if every step claims success, a member without the latest price makes the run fail.

### The command, in `cli.py`

The start time is printed **before** the work starts. The log file collects every night, and a
crash without a time would be hard to place.

### The Makefile targets

| Target | What it does |
| --- | --- |
| `make nightly` | Runs the job now. Safe to repeat |
| `make nightly-plist` | Prints the schedule file with this Mac's paths filled in. Changes nothing |
| `make nightly-install` | Puts that file in place and starts the schedule. Only a person runs this |

`uv run --frozen` stops a scheduled run from changing `uv.lock`, the list of exact library versions.

### `ops/launchd/com.fathom.nightly-prices.plist`

`launchd` is the part of macOS that starts programs on a schedule. The file says: Monday to Saturday
at 19:00, run `make nightly`, and add the output to `~/Library/Logs/fathom/nightly-prices.log`.

- **19:00**, because the market closes at 16:00 in New York and a day counts as finished two hours
  later. The clock is the Mac's. Further west is fine. In London, 19:00 is still early afternoon in
  New York, so each run would store the day before. That is late, but never wrong.
- **Saturday**, to give a failed or missed Friday a second chance.
- **`caffeinate -i`** keeps the Mac from falling asleep by itself during the run. It doesn't help
  when the lid is closed.
- **Full paths** (`/usr/bin/make`), because launchd starts programs with a very short search path.

## 3. Decisions and rejected alternatives

- **launchd, not cron.** By its documentation, launchd runs a missed job when the Mac wakes up. Cron
  skips it. On a laptop that matters.
- **launchd, not a job queue (arq).** The plan uses arq for later scheduled work. Adding it now, for
  one job, means another service that must be running. The job itself is an ordinary command, so
  moving it later means replacing only the schedule file.
- **Report a dead stock every night, for now.** If a company is bought and its shares stop trading,
  the job fails for it every night and ends with exit code 1. Dropping stocks automatically after a
  failure was rejected: a stock with a two-day Yahoo problem would silently vanish. The better
  answer is a mark that a person sets. That is a decision for the user.

## 4. Concepts introduced

- **Idempotent.** Running it twice gives the same result as running it once.
- **Exit code.** The number a program leaves behind: 0 for good, anything else for a problem. It is
  all that launchd knows about a run.

## 5. Verification

The tests run on the real test database with a stand-in for Yahoo. They cover: all stocks brought up
to date, a second run on the same evening, a missed Friday made up on Saturday, a new dividend, a
stock Yahoo has nothing for, a crash, and the printed schedule file.

The important one is `test_a_failed_actions_check_is_not_ok_and_the_next_run_repairs_the_prices`. It
failed on the first version: the prices stayed on two scales, 100 and 99.

**One real run by hand**, on 2026-12-29, took 7 minutes. 512 stocks were already up to date. It recorded the
splits and dividends of six new members. Only the five companies that were bought failed, so the job ended
as failed. That is correct today, and it shows why those stocks need a mark.

**Known problem, to settle before installing: 19:00 is too early for final numbers.** The market closes
at 16:00. The catch-up showed that prices downloaded 2.6 hours after the close were still changed by Yahoo
later: nearly every volume, and some opens, highs and lows ([step 10](step-10-catch-up.md), section 5).
Closing prices weren't. The job never downloads a stored day again, so those early numbers would stay.
Possible fixes: run later in the evening, or download the last few stored days again each night. The second is
better, because it doesn't rely on guessing when Yahoo is finished. It changes the rule that raw prices
are never rewritten, so it is the user's decision.

**What this doesn't prove:**

- That the schedule works. The file is valid, but it has never been installed, so waking from sleep
  and running without a terminal are untested. The gate can't test it, so STATUS.md
  lists it as NOT CHECKED.
- That it survives a restart of the Mac. The database container has no automatic restart. After a
  reboot the job probably fails every night until someone runs `make up`. The next good run then
  fetches the missed days.

**The job runs whatever code is checked out at 19:00.** Install it only after this branch is merged,
from the main folder and not from a worktree.

## 6. Interview defense

**What if a run is missed?** Nothing special. Each stock continues from its newest stored day. There
is one exception: if Yahoo leaves out Tuesday but has Friday, Friday becomes the newest day and Tuesday is
never asked for again. That night fails and names the day. After that, only `refetch` can fill it.

**Why not skip the work when everything is up to date?** I did at first. It hid a failed split check
behind a complete set of prices. "All rows are present" and "all rows are right" are different.

**How do you know tonight's run worked if there is no alert? (hard)** You don't, unless you look at
the log or the exit code. That is an accepted gap until Phase 6. What limits the damage is the gate's
freshness check, which reads the stored prices and not the job's own opinion of itself.

## 7. What comes next

The Phase 1 gate. "The nightly job ran by itself" stays open until the schedule has been installed
and one real night has passed.
