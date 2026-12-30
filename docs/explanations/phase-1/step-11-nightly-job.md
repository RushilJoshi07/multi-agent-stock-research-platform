# Phase 1 · Step 11: The nightly price job

Plan step 9 of [the Phase 1 plan](../../../plans/phase-1-import-foundations.md), section 7.

## 1. What this does, and what it doesn't

Prices go out of date every trading day. This job brings them up to date by itself. Each run does
four things, using the pipeline from [step 09](step-09-price-pipeline.md):

1. Refresh the S&P 500 list, if it is four days old ([step 13](step-13-stopped-stocks.md)).
2. `ingest`: store every new day, up to the last finished trading day, and correct the last five
   ([step 12](step-12-price-corrections.md)).
3. `check-actions`: look for new splits and dividends, and correct the older prices they change.
4. List every S&P 500 member that still has no price for the last trading day.

**It runs twice for each trading day**, New York time: at 23:30 from Monday to Friday, and at 07:30 the
morning after, Tuesday to Saturday. It was first installed on 2026-12-29 for 19:00, and installed again with
these two times on 2026-12-30. Installing changes the Mac's own schedule, so it happens only when a person says so.

To remove it:

```
launchctl bootout gui/$(id -u)/com.fathom.nightly-prices
rm ~/Library/LaunchAgents/com.fathom.nightly-prices.plist
```

It doesn't send an alert. A failure is written to a log file and to the exit code. Alerts are
planned for Phase 6.

## 2. The code, explained

### `src/data_pipeline/nightly.py`

```python
ingest = ingest_daily(tickers, now, session_factory, recheck_from=...)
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
return self.ingest.ok and not (self.actions.failed or self.stale)
```

A run counts as good only if nothing failed, no bar is missing and every correction worked. `stale` looks at the result, not at the work: even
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

`launchd` is the part of macOS that starts programs on a schedule. The file says: Monday to Friday at
23:30, and Tuesday to Saturday at 07:30, run `make nightly`, and add the output to `~/Library/Logs/fathom/nightly-prices.log`.

- **23:30**, because Yahoo's first numbers aren't final. On the one evening it was measured, the last
  corrections came between 21:22 and 21:37 (section 5).
- **07:30 the next morning**, for whatever Yahoo corrects after 23:30. The market opens at 09:30, so the last
  finished trading day is still an earlier one, normally the day before, and the run repeats the evening's work. Example: Merck is refused
  on Monday at 23:30 because its open is impossible. On Tuesday at 07:30 the open is right, and Monday's price
  is stored.
- **Saturday but not Monday morning.** Saturday's run belongs to Friday. On Monday morning there is nothing
  new since then.
- **The clock is the Mac's.** launchd can't be told a time zone. This Mac is set to New York. Somewhere else the
  job would still store only finished days, but at other hours.
- **`caffeinate -i`** keeps the Mac from falling asleep by itself during the run. It doesn't help
  when the lid is closed.
- **Full paths** (`/usr/bin/make`), because launchd starts programs with a very short search path.

## 3. Decisions and rejected alternatives

- **launchd, not cron.** By its documentation, launchd runs a missed job when the Mac wakes up. Cron
  skips it. On a laptop that matters.
- **launchd, not a job queue (arq).** The plan uses arq for later scheduled work. Adding it now, for
  one job, means another service that must be running. The job itself is an ordinary command, so
  moving it later means replacing only the schedule file.
- **A person marks a dead stock, the job doesn't.** Dropping stocks automatically after a failure was
  rejected: a stock with a two-day Yahoo problem would silently vanish. The mark came later, in
  [step 13](step-13-stopped-stocks.md).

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

**Two real runs by hand**, on 2026-12-29:

- The first took 7 minutes. 512 stocks were already up to date. Only the five companies that were bought
  failed, so the job ended as failed. That showed why those stocks need a mark.
- The second, with the corrections of steps 12 and 13, took about 15 minutes, because it downloads five days for
  every stock again. No failure, no missing day, no value changed: the repair had just run. Exit code 0.

**19:00 was too early for final numbers.** Prices downloaded 2.6 hours after the
close were still changed by Yahoo later ([step 10](step-10-catch-up.md), section 5). The job now downloads
the last five sessions again each night ([step 12](step-12-price-corrections.md)).

**The first scheduled run**, 2026-12-29, still at 19:00. It started by itself at 19:00:07 and took 9 minutes, but it wasn't a
good run:

- 496 of 512 prices were stored. The other 16 were refused, because Yahoo's opening price was outside the
  day's own range. Example: Merck opened at 137.50, but the lowest price of the day was given as 137.54.
- So the job ended as failed and named all 16. That is what it should do: a missing price is reported, not hidden.
- I then asked Yahoo for those 16 every 15 minutes, without storing anything. They stayed wrong until 21:22 and
  were all right at 21:37. Merck's low was now 137.50.
- A run by hand at 21:37 stored the 16 and changed 1,936 values that were already stored. Two new dividends
  account for some of them. Three raw closes moved by half a cent.

So the schedule worked, but 19:00 was too early for a complete run. That is why the job now has its two times.
The change and the alternatives are in [decision 0010](../../decisions/0010-correct-recent-prices.md).

**Two tests cover the new times.** One reads the printed schedule file and checks all ten entries. The other has
a stock refused at 23:30 and shows that the run at 07:30 stores it and is a good run.

**When does "it ran by itself" count?** When one of the two runs started from the schedule, ended with exit code
0 and left every active stock up to date. Either one is enough. To check:

- `~/Library/Logs/fathom/nightly-prices.log` has every run with its start time. A failed run ends with a line
  from `make` that contains `Error`.
- `launchctl print gui/$(id -u)/com.fathom.nightly-prices` shows how often it ran and the last exit code. That is
  only the latest run: after a good evening and a bad morning it shows the bad one.
- `ingestion_runs` in the database has the start time and status. Its status covers the prices, not the split
  check, so the exit code decides.

**What this doesn't prove:**

- That a scheduled run can finish without a failure. None has yet. Starting the job by hand says nothing about that,
  so STATUS.md keeps this condition NOT CHECKED.
- That Yahoo is always finished by 23:30, or by 07:30. The correction was timed on one evening only.
- That it survives a restart of the Mac. The containers now have a restart policy
  (`unless-stopped`), but that works only once Docker Desktop itself is running, and whether it starts
  at login is unchecked. The next good run fetches the missed days.

**The job runs whatever code is checked out in the main folder** at 23:30 and 07:30. `make nightly-install` refuses
to run in a worktree.

## 6. Interview defense

**What if a run is missed?** Nothing special. Each stock continues from its newest stored day. If
Yahoo leaves out Tuesday but has Friday, that night fails and names Tuesday. Tuesday is asked for again as long as it is
one of the last five sessions. After that, only `refetch` can fill it.

**Why not skip the work when everything is up to date?** I did at first. It hid a failed split check
behind a complete set of prices. "All rows are present" and "all rows are right" are different.

**How do you know tonight's run worked if there is no alert? (hard)** You don't, unless you look at
the log or the exit code. That is an accepted gap until Phase 6. What limits the damage is the gate's
freshness check, which reads the stored prices and not the job's own opinion of itself.

## 7. What comes next

[Step 12](step-12-price-corrections.md): correcting prices that were downloaded too early.
