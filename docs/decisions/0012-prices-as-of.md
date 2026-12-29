# 0012: What "as of" means for source data and for prices

Date: 2026-12-29 · Status: accepted by the user

## Decision
**Source data** (filings, news, quotes, positions, orders) has these times on every row: `available_at`,
when the world could know it; `fetched_at`, when the source gave it to Fathom; and `stored_at`, when it was
written to the database. There are two separate functions:

| Function | Shows a row if | For |
| --- | --- | --- |
| `live_rows` | all three are at or before the decision | real decisions |
| `backtest_rows` | `available_at` is at or before the decision | testing the past with data downloaded today |

Everything read through `backtest_rows` carries a label that says so.

- Both return the table with the later rows already gone. The condition is inside that table, so it holds
  in joins, counts and queries inside queries. A query that names the model class itself is not filtered.
- The decision time is always required and must have a time zone.
- An item with only a date becomes visible at the end of that day in New York.
- **Exception, company numbers.** The SEC's list of tickers has no dates. A backtest may use a row found
  later to learn which company a ticker *means*. It says nothing about how the company did.

**Prices** use only "when could it be known": a day's bar becomes visible two hours after its close. Their
`fetched_at` is not used. Fathom does not keep every version of every price. Instead, the decision log
(Phase 3) will store the exact prices each decision used.

## Why
- Example: the quarter that ends on 31 August is reported on 9 December. A decision on 1 December must not
  see it. Filtering on the end of the quarter would show it ten weeks early.
- Two functions, not one with a switch: a forgotten switch would weaken a real decision without a trace.
- A price row is replaced when Yahoo corrects it (decision 0010) and after every dividend, and its
  `fetched_at` moves along. Filtering on it would make most of the history vanish.

- `stored_at` was added after the code review. The user's rule named two times. But an answer can come
  from the cache with its old `fetched_at` and be stored hours later. Without the third time, it would
  appear in a decision made before it was there. The third time only makes the rule stricter.

## Rejected
- **Keeping every version of every price.** Each dividend rewrites a stock's whole history, about 4,000
  rows. What has to be reproducible is a decision, and storing the prices it used does that.
- **A default of "now" for the decision time.** Code that forgets the time would silently look ahead.

## Consequences
- A price query for last month shows today's version of those prices. The close rarely changes after a
  correction, but an adjusted price has a different level after each later dividend. Returns stay right.
- Until the decision log exists, no past decision can be reproduced exactly.
