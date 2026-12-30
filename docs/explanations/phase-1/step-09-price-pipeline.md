# Phase 1 · Step 09: The price pipeline

Plan steps 5a, 6a and 7a of [the Phase 1 plan](../../../plans/phase-1-import-foundations.md):
downloading and storing prices, the S&P 500 list, and the market calendar with its guard against
unfinished days. Imported from the old project's `src/data_pipeline/` and
`scripts/expand_universe_sp500.py`, commit `49cc803`. The calendar is new.

## 1. What this does, and what it doesn't

Four commands, each run as `python -m data_pipeline.cli <command>`:

| Command | What it does |
| --- | --- |
| `ingest` | Stores each stock's new daily prices, up to the last finished trading day |
| `check-actions` | Looks for new splits and dividends, and rewrites the adjusted prices they change |
| `refetch` | Downloads the whole history again and rewrites all adjusted prices |
| `universe-snapshot` | Stores today's list of S&P 500 members |

Every command prints each stock that failed, by name, and then ends with exit code 1. `ingest` and
`refetch` also end with 1 if any trading day is missing, even when everything else was stored.

**No real download was planned in this step**, and all tests use made-up answers. One small one
happened by mistake (section 5). The first intended run is the catch-up, plan step 8. The nightly
schedule is plan step 9.

## 2. The code, explained

### `core/market_calendar.py`: which day is finished?

At 14:00 on a Tuesday, Yahoo already has a row for Tuesday. Its "close" is only the latest trade.
Storing it would be storing a wrong number.

```python
latest_close = pd.Timestamp(now.astimezone(UTC) - AVAILABILITY_BUFFER)
completed = int(calendar.closes.searchsorted(latest_close, side="right"))
```

A day counts as finished two hours after the market closes. The calendar library knows the holidays
and the days that close at 13:00. So on Friday 27 November 2026, a short day, the answer changes at
15:00, not 18:00. The two hours are an assumption about how fast Yahoo settles, not a measured fact.

The loaded calendar ends about a year after the program starts. Asked about a later day, a simple
version would quietly answer with the calendar's last day. This one raises an error.

### `fetch/client.py`: how Fathom treats Yahoo

```python
yf.config.debug.hide_exceptions = False
```

This is the most important line of the import. By default the yfinance library **hides errors**. If
the network is down it logs a message and returns an empty table. The old pipeline read an empty
table as "nothing new", so a night with no network was recorded as "success, 0 rows", and the retry
code never ran. The setting is changed only around Fathom's own price requests.

The file also sets the pace: half a second between stocks, 4 seconds before a retry, and 1, 2, then
4 minutes when Yahoo says "too many requests". If three stocks in a row are given up for that
reason, the run stops asking and lists the rest as "not tried". Without that stop, 500 stocks at 7
minutes each would take more than two days. Yahoo publishes no limits, so these numbers are guesses.

### `fetch/prices.py`: only complete days

```python
complete = (self.priced[["raw_volume", "adj_volume"]] > 0).all(axis=1)
```

`priced` holds the days with every price. `bars` holds those that also have a volume and whose prices
are possible ([step 12](step-12-price-corrections.md)). Only `bars` may be stored as new days. Any
other trading day is reported by date. Two details:

- **Zero counts as missing.** When Yahoo has no volume for a day, yfinance writes 0. A real zero and
  a filled-in zero look the same, so neither is trusted.
- **`keepna=True`.** Without it, yfinance silently removes a day that has no values at all.

`fetch_prices(ticker, start, last_day)` has no default for `last_day`. A new caller can't forget
the guard. Days outside the requested range are refused by name, in case Yahoo sends them anyway.

### `ingest/upsert.py`: what may be rewritten

When a split or dividend rewrites a stored day, only the `adj_` columns and `fetched_at` change. The
`raw_` columns change only in the nightly correction of the last few days
([step 12](step-12-price-corrections.md)).

`raw_` needs care. It is Yahoo's price without the dividend adjustment. It is **not** always the
price people paid, because Yahoo has already corrected it for every split before the download. Rows
stored before a later split keep their old scale, so `raw_` can jump at that split.
[Step 05](step-05-database-tables.md) has an Apple example. Nothing in this pipeline compares `raw_`
values with each other.

### `ingest/corporate_actions.py`: splits and dividends

Say a stock closed at 400 and then splits 4-for-1. Every older adjusted price must become a quarter
of what it was. So a new split or dividend triggers a download of the full history.

```python
kept = rewrite_stored_days(session, ticker, fetched).kept_volumes
```

Suppose Yahoo's new answer lacks one of the stored days. Rewriting the others would leave that day
at 400 between days at 100: a fake 300% jump. So either every stored day is rewritten, or nothing
changes and the stock is reported as failed. The split is also not logged then, because a logged
split is never looked at again.

Four more rules came out of the review:

- **A missing volume doesn't block a rewrite.** The restored history has days with volume 0, for 24
  stocks, one of them on 2,409 days. Their prices are fine. The first version refused all 24, so
  their adjusted prices could never have been repaired. Now only the prices must be complete. If a
  real volume is stored and Yahoo now has none, the stored one is kept and the day is reported.
- **`check-actions` never adds a day.** `ingest` starts from the newest stored day. If
  `check-actions` stored Monday while Friday was missing, `ingest` would never ask for Friday.
- **No database connection is held during a download**, which can take minutes with its waits. The
  stored days are read again just before writing, in case another run added one.
- **A split must be visible in the prices before it is logged.** Yahoo might list a split before it
  has adjusted its history. For a split of 3-for-2 or larger, `require_split_applied` compares the
  adjusted close before and after the day. If it still jumps by the split's ratio, within 15%,
  nothing is logged and the next run tries again. Smaller splits aren't checked, because an
  ordinary bad day can look the same. Nobody has seen Yahoo do this; the check is a precaution.

**What about volume after a split?** yfinance never adjusts it: its raw and adjusted volumes are the
same number from Yahoo. As far as I know, Yahoo itself restates old volumes for splits, as it does
prices, so 1,000 old shares become 4,000 after a 4-for-1. `adj_volume` therefore takes Yahoo's
current number, and `raw_volume` keeps the one from the last correction. A volume that was *kept*
because Yahoo no longer has one stays on the old scale. That is why those days are reported.

### `ingest/runner.py`: one stock at a time

- With `ingest`, a stock that is already up to date causes no request at all. The nightly job asks
  again on purpose, to correct the last few days.
- Any error, even a bug, fails that one stock. The run goes on and is marked finished. The old code
  caught only one kind of error, so a surprise left the run "in progress" forever.
- If only the last day is missing, the other new days are stored, and the stock still counts as
  failed. The next run asks for the missing day again.
- If only the sector lookup fails, the prices are kept. The old code threw both away.
- A sector lookup is really two requests, and yfinance hides it when one fails. A stored sector,
  industry or status is never replaced by a missing one, and the incomplete lookup is reported.

Every function takes `now` and a database session factory. Tests can set the clock, and no code
here picks a database by itself. Only `cli.py` does, through `core.db.get_engine`, which has the
[step 01](step-01-database-guard.md) guard.

### `universe_snapshot.py` and `universe.py`: which stocks

The member list comes from Wikipedia. It is compared with the holdings that State Street publishes
for SPY, a fund that tracks the index. Differences are printed. They are not settled automatically.

Each run adds a new snapshot and leaves the old ones alone, so "who was a member in September?"
stays answerable. If a page is damaged, or the list has fewer than 500 members, nothing is stored.

`all_tickers` returns everything already tracked **plus** the newest snapshot's members. So a new
member is downloaded from 2010 on the next `ingest`. A company that leaves the index keeps getting
prices, as does SPY, which was never a member.

## 3. Decisions and rejected alternatives

- **Report a missing day, don't fill it.** Copying the day before is common, and it invents a price.
  A backtest would then trade at a number that never existed.
- **The calendar decides the last day, not the data.** The alternative was "the newest date in our
  table". If the download stopped working, that date would stop too, and all would look fine.
- **A guard with two halves.** Asking Yahoo for the right days would normally be enough. yfinance's
  own source has a workaround for Yahoo sending the latest price past the requested end, but it
  removes only one row. Fathom checks every row.
- **Fail the stock instead of rewriting part of it.** The cost: if Yahoo permanently loses one old
  day, that stock fails at every new split or dividend until someone looks. That is loud, and the
  alternative is a silent error in the prices.
- **Wikipedia for the list, SPY as a check.** SPY's file has no official sector names, and it also
  contains cash and merger leftovers. S&P's own list isn't freely available.
- **What it costs to change later:** replacing Yahoo means rewriting `fetch/` only. The rest works
  on the table that `fetch_prices` returns.

## 4. Concepts introduced

- **Partial bar.** A day's row from before the day is over. It looks exactly like a finished one.
- **Corporate action.** A split or dividend. It changes the adjusted prices of all earlier days.
- **Rate limit.** A service refusing requests because there were too many. Waiting longer each time
  is called backoff.
- **Survivorship bias.** The list is today's members. Companies that failed before they were ever
  added are missing, so results on this list look better than history was.

## 5. Verification

Run on 2026-12-28. The tests are all offline:

- The old project had 14 tests here. Six belong to the stock screener, which was left behind. The
  other 8 came over: 7 run normally, and one calls the real Yahoo and is switched off.
- Each new behaviour had a failing test first, run against the old logic. For example, the test for
  "network down" showed the old code reporting success with 0 rows.
- Most tests use a stand-in for yfinance. A second set runs **the real yfinance code** on hand-made
  answers, to check that the stand-in behaves the same way.
- Five parts of the code were broken on purpose, such as removing the check for later days. Each
  time at least one test failed.
- A review then found six problems, described above. Fifteen tests were written or changed for them
  and failed first. After the fixes, eight parts were broken on purpose. Two breaks weren't noticed
  by any test, so tests were added for them and for one similar case. Now each break is caught.
- `make test`: 308 passed. Lint clean.

**One real download, by mistake.** After the last test run, `ingest` was started by hand on the test
database, in the belief that it was empty. The last test had left two tickers in it, so Yahoo was
really called: a few requests, nothing written outside the test database. SPY came back with 4,272
complete days, 4 January 2010 to 28 December 2026, and no trading day missing. The made-up ticker
MEMBER was reported as failed, and the exit code was 1. The prices themselves weren't checked
against another source.

What this doesn't prove:

- That Yahoo answers this way for 500 stocks in a row, or that `check-actions` works against the
  real service.
- That Yahoo restates old volumes after a split. This is from general knowledge, not checked here.
- That Wikipedia or State Street answer today in the format the code expects. Their test files are
  hand-made copies of the layout the old code read, not saved real pages.
- That two hours after the close is enough, or that the waiting times satisfy Yahoo.
- That the prices are right. The one test with a known price (Apple, 2 January 2024, 185.64) comes
  from the old project **without a recorded source**. It must be checked against a named source
  before a pass means much.

## 6. Interview defense

**How do you avoid storing half a trading day?** The calendar gives the last finished session. Every
request stops there, and any later row is dropped before it reaches the database.

**Your nightly job says success. How do you know it worked? (hard)** "Success" means each stock has a
complete price for the day the calendar says is due. The old version said success when it had
received nothing. There are weak spots. A gap in the middle of the history makes that night's command end with 1. The
nightly job asks for the day again for five sessions, and after that only a refetch does. A dividend whose amount Yahoo corrects later isn't noticed,
because actions are recognised by type and date.

**Between `ingest` and `check-actions`, are the adjusted prices consistent?** Not always. If a stock
split since the last run, its new days are on the new scale and its old days aren't until
`check-actions` finishes without a failure for it. The two must run together, in that order, before
anything reads the prices. Failures of `check-actions` are printed but not stored in the database,
so a later program can't look up which stocks are in that state. That is known and left for later.

**Why didn't you just use yfinance's bulk download?** It fetches many stocks at once and is faster.
It also makes it harder to say which stock failed and why, and it sends Yahoo a burst of requests.
For 500 stocks once a night, slower and clearer wins.

## 7. What comes next

The catch-up (plan step 8) runs these commands on the real database. The first `check-actions` will
be slow: the old project logged splits and dividends for only 52 stocks, so most of the other
tracked stocks will have "new" ones and get their full history downloaded again. After that, the
nightly job (plan step 9) runs the same functions after every trading day.
