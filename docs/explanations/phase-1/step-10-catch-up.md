# Phase 1 · Step 10: The catch-up

Plan step 8 of [the Phase 1 plan](../../../plans/phase-1-import-foundations.md), section 2. No new
code: this is the first real run of the [price pipeline](step-09-price-pipeline.md).

## 1. What this does, and what it doesn't

The restored prices stopped on 8 September 2026 (on 17 August for SPY, BROS and CROX, which the old
project had updated less often). This step brings them up to 28 December 2026, the
last finished trading day, and updates the list of S&P 500 members.

It doesn't repair what Yahoo doesn't have. Five companies were bought in between, and Yahoo no longer
has their daily prices. Those days stay missing (section 5).

## 2. The commands, explained

They ran in this order, after a full backup of the database:

| Step | Command | What happened |
| --- | --- | --- |
| 1 | `ingest` | New days for the 506 stocks already tracked. 501 complete, 5 failed. 7 minutes |
| 2 | `check-actions` | 461 stocks had splits or dividends not seen before. 1 failed. 13 minutes |
| 3 | `universe-snapshot` | Stored 503 members. Wikipedia and the SPY fund's list agreed fully |
| 4 | `ingest` again | Full history for the 11 companies that joined. 20 seconds. One day was incomplete and not stored: 6 October 2015 for P, the day before its first full day |

**Why `check-actions` right after `ingest`?** A split changes the scale of prices. SanDisk (SNDK)
split 8-for-1 on 20 November. Its stored price for 8 September was 1,737.99. The downloaded price for
9 September was 220.52, because Yahoo had already divided by 8. Between steps 1 and 2 that looked like
a fall of 87% in one day. After step 2 the adjusted price for 8 September is 217.25, and the fake fall
is gone.

**Why 461 stocks?** The old project had recorded splits and dividends for only 52 stocks. For
the others this was the first check, so every old dividend counted as new.

**Why the list after the prices, and then prices again?** The user's order. It means a problem with
the list can't delay prices for the stocks already tracked.

## 3. Decisions and rejected alternatives

- **Missing days stay missing.** Copying AES's last price forward would make every stock look
  complete, and a backtest would then "trade" a stock that nobody could buy.
- **Companies that left the index are kept.** Deleting them would make old results look better than
  they were, because the failures would vanish. This is survivorship bias.
- **The odd single prices were not deleted.** See section 5. Removing data needs the user's approval.

## 4. Concepts introduced

- **Spin-off.** A company gives part of itself to its shareholders as a new company. Corteva (CTVA)
  did this on 1 October 2026; the new company is Vylor (VYLR). Yahoo records it like a split, with the
  ratio 6.665. Corteva's price fell because part of the company left, not because anyone lost money.
- **Ticker change.** Paramount bought Warner Bros. Discovery on 6 October 2026, and its ticker changed
  from PSKY to SKYD. Yahoo moved the whole history to the new name.

## 5. Verification

Run on 2026-12-29:

| | Before | After |
| --- | --- | --- |
| Price rows | 1,987,174 | 2,052,687 |
| Stocks | 506 | 517 |
| Newest day | 2026-09-08 | 2026-12-28 |
| S&P 500 members with that day's price | 0 of 503 | 503 of 503 |

- The rows add up: 38,626 from the first run and 26,887 from the second.
- **No current member lacks a trading day** since 9 September, compared with the market calendar. Vylor
  starts on 1 October, its first day.
- **The original prices weren't touched.** The raw prices of all 506 restored stocks still have the same
  fingerprints as in the old database.
- **No unexplained change of scale.** Where the ratio of adjusted to raw price changed around
  8 September, a recorded split or spin-off explains it (SNDK, CTVA).
- **Large jumps are real where checked.** NVDA rose 31.5% on 23 November. News reports give the same
  close, 165.05.

**The five that failed.** All were bought, and none is in the index any more:

| Stock | What happened, from news reports | Last regular day stored | Also stored |
| --- | --- | --- | --- |
| WBD | Bought by Paramount, 6 October | 2026-09-08 | nothing |
| PSKY | Became SKYD, 6 October | 2026-09-08 | one price on 2026-10-22 |
| KVUE | Bought by Kimberly-Clark; stopped trading 2 November | 2026-09-08 | one price on 2026-10-30 |
| TECH | Bought by Merck KGaA; stopped trading 2 December | 2026-09-08 | one price on 2026-12-01 |
| AES | Taken private; reports say 2 December | 2026-09-08 | one price on 2026-12-04 |

So real trading days are missing too. WBD traded for 19 more days after 8 September, and Yahoo no longer
gives them.

**The four single prices are Yahoo's last known quote, not a normal daily price.** Asked again for days
*after* 4 December, Yahoo sent AES's 4 December row once more.

- KVUE and TECH: the date is their real last trading day, so the price is probably right.
- AES: the date is two days after the reported end. Unclear.
- **PSKY: wrong.** It is from more than two weeks after PSKY ended, and the open (9.26) is below the day's
  low (9.775). SKYD, the same company, closed at 7.79 that day.

They were stored because the pipeline asks only whether a day is complete, not whether it makes sense. The
adjusted prices of these five also date from September, and PSKY's couldn't be updated.

**The last restored day isn't final.** The old project downloaded 8 September 2.6 hours after the close.
Tonight's download shows what Yahoo changed later:

| 8 September, stocks downloaded again | Changed since |
| --- | --- |
| Volume | 457 of 460, typically by 1% |
| Open, high, low | 34, 40 and 29 of 472, by up to 1.4% for the open |
| Close | none found (limit: 0.05%) |

For 4 September, an older day, no price had changed. The adjusted columns now hold the final values.
The raw columns kept the early ones, because at the time they were never rewritten.
[Step 12](step-12-price-corrections.md) changed that.

**What this doesn't prove:**

- That all of Yahoo's prices are right. NVDA's was compared with another source, and three closes for
  28 December were verified against outside sources: AAPL 343.76, JPM 311.42, ORCL 117.71.
- That PSKY and SKYD are treated as one company. Both histories are stored, so a study across all stocks
  counts Paramount twice before October 2026.
- The exact last trading days in the table above. They come from search summaries of news reports.

## 6. Interview defense

**Why did five stocks fail, and why is that fine?** The companies were bought and their shares stopped
trading. The failure is the system saying so by name. A pipeline that reported 100% here would have invented prices.

**You found suspicious prices and left them in? (hard)** Yes. They are in stocks outside the index, they
are listed here, and deleting data needs the user's decision. The real gap is that the pipeline has no
way to mark a stock as no longer trading: there is a status column, but the code only ever writes "active". That is the first thing to decide before the nightly job is
installed.

**How would you notice a wrong scale without knowing about the split?** The ratio of adjusted to raw
price may change only on a day with a recorded split or dividend. A query looked for any other change.

## 7. What comes next

[Step 11](step-11-nightly-job.md) does steps 1 and 2 after every trading day. Since [step 13](step-13-stopped-stocks.md) it
also refreshes the member list.
