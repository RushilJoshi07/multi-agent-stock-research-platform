# Phase 1 · Step 12: Correcting recent prices, and refusing impossible ones

Part of closing the open points of plan step 9, the [nightly job](step-11-nightly-job.md).
Decision note: [0010](../../decisions/0010-correct-recent-prices.md).

## 1. What this does, and what it doesn't

A price downloaded on the evening of the trading day is a first draft. Yahoo keeps correcting it for
hours. This step makes the nightly job look again:

1. Every night it downloads the last five finished trading days again and corrects what changed.
2. It counts the changed values and keeps every changed close with its old and new value.
3. It refuses prices that can't be real, and names them.

It doesn't decide whether Yahoo is *right*. It makes sure Fathom has Yahoo's latest answer, and that the
answer isn't nonsense.

## 2. The code, explained

### Which days to ask for again (`ingest/runner.py`)

```python
return first, min(newest, max(recheck_from, first))
```

Three dates are involved. `recheck_from` is the fifth-last trading day. `first` is the first day stored
for the stock, `newest` the last one.

- `max(recheck_from, first)`: a company listed two days ago must not be asked for last week.
- `min(newest, ...)`: say the Mac was off for three weeks. The last day stored before that was downloaded
  the same evening, so it is still a first draft. It is far outside the five-day window, and without this
  it would stay a draft for good.

### What counts as a change (`ingest/corrections.py`)

Ask Yahoo twice for the same adjusted price and you may get 86.302749 and 86.302756. That is rounding in
their computer, not news. A difference counts only above 0.00005% of the price. One cent on a
9,000-dollar stock is twice that, so a real change of one cent is never lost.

### The trap: a split changes *all* earlier prices

Say a stock has traded at 100 for years and splits 4-for-1. Yahoo divides its **whole** history by 4.
If the job corrected only the last five days, the stored prices would read:

```
… 100, 100, 100 | 25, 25, 25, 25, 25
```

That is a crash of 75% that never happened, and a backtest would trade on it. The first version had this
bug on a run in the morning of the split. The job then knows of no split yet, because the day isn't over,
but Yahoo has already divided. The review found it.

```python
return differs(as_stored(bars.loc[common[0], "adj_close"]), stored[common[0].date()])
```

This is the check that closes it. It looks at the **oldest** day asked for again. If that day's adjusted
price moved, every day before it moved too, so the whole history is downloaded and rewritten. It doesn't
matter why it moved, which also covers a dividend that Yahoo lists one day and applies the next.

```python
with session.begin_nested():
```

The correction and the rewrite are one unit. If the history can't be rewritten, because Yahoo has lost an
old day, the correction is taken back as well. The stock is named and the night doesn't count as good.

### Impossible prices (`fetch/prices.py`)

A day's open and close are prices somebody paid that day. So they lie between the day's lowest and highest
price. A bar is refused if:

| Rule | Real example |
| --- | --- |
| Open or close outside the day's low and high | PSKY, 22 October 2026: open 9.26, low 9.775 |
| Low above high | made up, for the test |
| The day wasn't asked for | For a dead stock, Yahoo answers any question with its last known quote |
| The exchange was closed | made up, for the test |

A refused day is not stored. It is reported as missing, with the reason. An impossible day that is
**already** stored doesn't block later work: HUBB has one from 2021, and refusing it everywhere would mean
HUBB's prices could never be adjusted for a dividend again.

### The one-time repair

`repair-early-prices` finds the days that were stored too soon. The obvious way is to compare each row's
download time (`fetched_at`) with the close. That finds too few. When a dividend rewrites the adjusted
prices, `fetched_at` moves to that moment, and hides that the raw values are still the first draft. So the
command looks at **when the download runs happened** instead.

## 3. Decisions and rejected alternatives

- **Look again, instead of downloading later.** Nobody publishes when Yahoo is finished. A second look
  needs no guess.
- **Refuse, don't repair.** An open of 9.26 below a low of 9.775 could be "fixed" by lowering the low. Then
  Fathom would hold a number nobody ever reported.
- **No tolerance for "nearly possible" prices.** On 8 September, 28 stocks had an open or close slightly
  outside their range. A tolerance would have let those in. The cost is honest: such a stock has no price that
  evening, and gets one on a later run.
- **Keep the changed closes only, not every version of every value.** Closes are what decisions and returns
  use. The rest is counted.

## 4. Concepts introduced

- **Savepoint.** A bookmark inside a database transaction. Everything after it can be undone without losing
  what came before.
- **Provisional data.** Numbers published before they are final. Economic statistics work the same way.

## 5. Verification

**The one-time repair on the real prices**, 2026-12-29, took 8 minutes for 512 stocks:

| | |
| --- | --- |
| Days stored too soon | 2026-08-17, 2026-09-08, 2026-12-28 |
| Values corrected | 1,472 |
| Closes among them | 34 |
| Impossible bars before / after | 32 / 2 |

- 32 of the 34 closes belong to two stocks that split later, Corteva and Sandisk. Sandisk's 1,737.99 from 8
  September is now 217.25, because one old share became eight in November.
- The other two moved by half a cent: PTC and United Airlines.
- The two impossible bars left are Hubbell's from 2021, which Yahoo still gives that way, and PSKY's from 22
  October. The PSKY one was deleted afterwards ([step 13](step-13-stopped-stocks.md)), so one is left.

**Tests** on the real test database cover each rule above, among them: a split seen on its own morning, a
dividend applied late, a history that can't be rewritten, a failed rewrite that must not be forgotten, and a
one-cent change on an expensive stock. Twelve rules of steps 12 and 13 were also
broken on purpose, one at a time; a test failed for each.

**What this doesn't prove:**

- That Yahoo is finished after five trading days. Nobody publishes that.
- How many stocks will have an impossible price at 23:30 or at 07:30, when the job runs now. On 8 September it was
  28 of 516, 2.6 hours after the close. On 29 December it was 16 of 512 at 19:00 and none at 21:37
  ([step 11](step-11-nightly-job.md), section 5). Such a stock is reported as missing, and the next run asks again.

## 6. Interview defense

**Why not just run the job late and skip the second look?** Yahoo might still change something, and nobody
publishes when it is finished. A second look works at any hour. The two don't exclude each other: since 30 December the
job runs at 23:30 and again at 07:30, which should avoid most refused prices, and the second look stayed.

**Doesn't rewriting stored prices break reproducibility? (hard)** Yes, for the price table alone. A decision made
last Tuesday may have seen a volume that has changed since. That is why every changed close is logged, and why
the decision log in Phase 3 will store the prices each decision really used.

**What if the correction itself is wrong?** Then the next night corrects it back, for five sessions. A close that
jumps back and forth is visible in `close_changes`.

## 7. What comes next

[Step 13](step-13-stopped-stocks.md): stocks that will never have a new price.
