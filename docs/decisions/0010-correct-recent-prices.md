# 0010 · Recent prices are downloaded again and corrected, raw values included

Date: 2026-12-29 · Status: approved, start times changed on 2026-12-30 (last section) · Changes: the rule that raw
prices are never rewritten

## Context
Yahoo keeps changing a day's numbers for hours after the market closes. The old project downloaded
8 September 2026 at 18:37 New York time, 2.6 hours after the close. Compared with a later download:

- 457 of 460 volumes had changed, typically by 1%;
- the open, high or low had changed for dozens of stocks, by up to 1.4%;
- 21 stocks had an open outside their own high and low, which can't happen;
- no close had changed.

The nightly job ran at 19:00, three hours after the close, so it met the same early numbers. It
never asked for a stored day again, so they would have stayed for good.

## Decision
1. **Every night the last five completed sessions are downloaded again** and written over the stored
   values, raw and adjusted. The newest stored day is always included too, however old it is. After a
   long pause that day may still hold early values, because no later run has seen it.
2. Each run stores how many values changed (`ingestion_runs.values_changed`). Every changed close is
   kept with its old and new value (`close_changes`).
3. A difference below 0.00005% is rounding and isn't counted. Asked twice, Yahoo gives 86.302749 and
   86.302756 for the same adjusted price. One cent on a 9,000-dollar stock is above the limit.
4. **One repair for the past**, `repair-early-prices`: it finds every session downloaded less than 24
   hours after its close and downloads everything since the first one again.
5. Older days stay as they are. Only a new split or dividend rewrites them, and then only the
   adjusted prices, as before.

6. **If the oldest re-downloaded day has a different adjusted close, the whole adjusted history is
   rewritten the same night.** A split or dividend moves every earlier price, so correcting only five
   days would show a fall or rise that never happened. If the history can't be rewritten, no stored
   day is corrected, the stock is named and the run isn't good. Every later run tries again until it
   works.

A correction always covers every day from its first day to the newest. The reason is splits. SanDisk
(SNDK) split 8-for-1 on 20 November, and Yahoo now divides all its earlier prices by 8. Correcting
only 17 August would leave 223 between neighbours near 1,780. Correcting everything since then keeps
one single change of scale.

## Options rejected
- **Only run the job later in the evening, without a second look.** It means guessing when Yahoo is
  finished, and nobody publishes that time. A second look the next day doesn't depend on a guess.
  (A later start *as well as* the second look was chosen on 2026-12-30, below.)
- **Correct only the adjusted prices.** Raw high and low would stay wrong for good.
- **Keep every version of every price.** Exact, but it multiplies two million rows. The changed
  closes are the part worth keeping, and they are logged.
- **Rewrite the whole raw history after a split**, so that raw prices never change scale. Tidier, but
  it goes further than what was approved. The adjusted prices are the ones to use for returns.

## Consequences
- `price_bars` can't show what Fathom had at an earlier moment, because a correction replaces the
  value and its `fetched_at`. The decision log has to store the exact prices each decision used.
- An impossible price is refused, even for an evening ([step 12](../explanations/phase-1/step-12-price-corrections.md)).
  That stock then has no price for the day until Yahoo sends a possible one, and the run says so.
- If a stock splits and Yahoo has no usable price for one of the re-downloaded days that night, that
  day's raw price stays on the old scale. The output names the day.
- A dividend that Yahoo applies four or more sessions late isn't noticed, because by then the
  re-downloaded days no longer show it.
- Each night asks Yahoo about every stock, also when nothing is missing. That costs about as long as a
  normal evening with a new day.

## Measured afterwards (2026-12-29)
The option "run the job later in the evening" was rejected because nobody publishes when Yahoo is finished.
There is now one measured evening. At 19:00, 16 of 512 stocks had an impossible open. All 16 were corrected
between 21:22 and 21:37. A run at 21:37 changed 1,936 values, three of them raw closes, each by half a cent.
So "no close had changed" above doesn't hold for every evening.

## Changed on 2026-12-30: two start times instead of 19:00
Decided by the user, after that evening. The job now runs twice for each trading day, New York time:

| Run | Days | Why |
| --- | --- | --- |
| 23:30 | Monday to Friday | Two hours after the one evening on which the correction was timed |
| 07:30 | Tuesday to Saturday | Picks up what Yahoo corrected overnight, before the next market day opens |

- Both runs are the same job. The morning run's last finished trading day is normally the day before, so it repeats the
  evening's work and stores what was refused then.
- Points 1 to 6 above stay as they are. The five days are still downloaded again in every run.
- **"The nightly job ran by itself"** (Phase 1 gate) is met by either run, if it started from the schedule, ended
  with exit code 0 and left every active stock up to date. A failed evening followed by a good morning counts.
- Rejected: **only 23:30.** It rests on one measured evening, and a later correction would leave a stock without
  its price for a whole day. Rejected: **only 07:30.** The day's prices would be missing all evening, and a failed
  run would have no second chance before the market opens.
- Cost: Yahoo is asked about every stock twice per trading day. It's free, and takes 9 to 15 minutes each time.
- The S&P 500 list is now refreshed at 4 days instead of 6, because nothing runs between Saturday 07:30 and Monday
  23:30, and the gate refuses a list of 7 days.
- The schedule follows the Mac's own clock. It is New York time only as long as the Mac is set to it.
