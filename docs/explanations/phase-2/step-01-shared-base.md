# Phase 2 · Step 1: The shared base for the three sources

Plan steps 1 and 2 of [the Phase 2 proposal](../../../plans/phase-2-data-sources-proposal.md), section 4.
Decision notes: [0011](../../decisions/0011-phase-2-starts-early.md),
[0012](../../decisions/0012-prices-as-of.md).

## 1. What this does, and what it doesn't

Three programs will soon fetch filings, news and quotes. Before that, they need the same answers to three
questions:

1. **What was known when?** (`as_of.py`)
2. **Where is it stored?** (`models.py`, ten new tables)
3. **How do we ask a source politely, and what if it doesn't answer?** (`client.py`)

This step fetches nothing itself. It is the ground the three stand on.

## 2. The code, explained

### What was known when (`as_of.py`)

Oracle's quarter ended on 31 August. The report was filed on 11 September. On 5 September, nobody outside
Oracle knew the numbers. A test that uses them on 5 September is cheating, and its result is worthless.

So every row has three times:

| Column | Meaning | Oracle example |
| --- | --- | --- |
| `available_at` | when the world could know it | 11 September 2026 |
| `fetched_at` | when the SEC gave it to Fathom | 29 December 2026, 09:00 |
| `stored_at` | when it was written to the database | 29 December 2026, 15:00 |

The last two are usually a moment apart. Not if a run crashes after fetching, and is repeated in the
afternoon with the answer from the cache. A decision at noon didn't have the figure, so it must not see it.

And there are two ways to ask:

| Function | Shows a row if |
| --- | --- |
| `live_rows(model, at)` | all three times are at or before `at` |
| `backtest_rows(model, at)` | `available_at` is at or before `at` |

- `live_rows` shows what Fathom really had. For 5 October it shows nothing about Oracle, because Fathom
  fetched the report only in December. That is the honest answer for a real decision.
- `backtest_rows` asks what Fathom *could* have had. Without it, no past date could ever be tested. It
  carries a label, because the source may have changed the row since.

Why not one function with a switch? Because a forgotten switch gives a wrong answer that looks right.

**Joined tables are filtered too.** Say an article about JPMorgan was stored on 1 November, and only on 10
December did Finnhub list it for Oracle as well. "Oracle's news on 29 November" joins the article to its
links. If only the article were filtered, it would appear, because the *article* is old enough. The *link*
isn't. So both functions return a table with the later rows already gone, and a query is built from those:

```python
article, link = live_rows(NewsArticle, at), live_rows(NewsArticleTicker, at)
select(article).join(link, link.article_id == article.article_id)
```

An earlier version added the filter to the query from the outside, with a database-library option. It looked
safer, because nobody had to remember it. The review showed that it silently vanished as soon as the query
was put inside another one, for example to count the rows. A filter you can see beats one you have to trust.

**Three months or the year so far.** One report gives both, and both end on the same day. `newest_facts`
keeps them apart by the start of the period. Mixing them up would triple the revenue.

**Restated figures.** Companies correct old numbers. If Oracle files a new figure for the same quarter in
December, that is a **new row**. A question about October still gets the old figure, because that is what
people believed in October.

**Only a date, no time.** The item becomes visible at the **end** of that day in New York. If it really came
out at 08:00, a decision at noon misses it. That is a small loss. The other way round it would be cheating.

**The decision time has no default and needs a time zone.** "12:00" is a different moment in New York and in
London. And a default of "now" would make a forgotten argument look into the future.

### Asking a source (`client.py`)

`SourceClient.get()` does the same for all three:

| Problem | What it does |
| --- | --- |
| Too many requests get us blocked | Waits between requests. The limit is lower than the source's own |
| The same question twice | Answers from a stored copy, with the time it was **really** fetched |
| A short failure | Tries again after 2, 4 and 8 seconds, or as long as the source asks |
| A lasting failure | Raises `SourceUnavailable`. Never an empty list |
| A wrong key | Doesn't try again. A wrong key stays wrong |
| An order (`send`) | Sent once, never repeated. After a timeout nobody knows whether it arrived |

Every question is written down in `source_fetches`, with one of four results:

| Result | Example |
| --- | --- |
| `ok` | Ten articles |
| `empty` | The source answered: no articles |
| `unavailable` | The source didn't answer |
| `not_covered` | The source can't know: news from three years ago |

If the last three were all stored as "no news", an analyst would read silence as calm.

**Keys** are sent in the request's header and appear nowhere else. A test puts a fake key in, makes requests
fail, and then searches the log, the database, the cache and the error text for it.

## 3. Decisions and rejected alternatives

- **Rows are added, not overwritten.** Overwriting would be simpler, and would lose what was known earlier.
- **The cache is files, not a table.** One answer from the SEC can be 4 MB and is read once. The folder is
  outside git, because news and quotes may not be republished.
- **No redirects are followed.** A redirect could send the key to another address.

## 4. Concepts introduced

- **Lookahead.** Using information that didn't exist yet at the moment of the decision.
- **Point-in-time data.** Data that remembers what was known on each day, corrections included.
- **Backoff.** Waiting longer after each failure, so a struggling server isn't hit harder.

## 5. Verification

The tests run on real Postgres. For every table they plant an older row that must come back and a newer one
that must not, for both functions. They also cover a restatement, a quarter filed late, and prices around the
close, a shortened trading day included.

**Do the tests notice a missing rule?** Each of twelve rules was broken in a throwaway copy, one at a time.
The first round found a hole: without the `available_at` filter in `live_rows`, all tests still passed. The
missing case was an item with only a date, fetched at noon of that day. With a test for it, all twelve are
caught.

**The code review** found three ways around the first version: rows stored late from the cache, joined
tables, and the mix-up of three months with the year so far. The second review found two ways around the first
fix. Each now has a test, and one test uses the filtered tables in seven kinds of query.

**What this doesn't prove:** that each source's own time is right. That is checked in the next steps.

## 6. Interview defense

**Why isn't `fetched_at` enough on its own?** You can store something before it counts as public, if the
source gives only a date.

**Why do prices work differently? (hard)** A stored price is replaced when Yahoo corrects it, and its
`fetched_at` moves too. Filtering on that would hide most of the history. So a price counts as known two hours
after its close, and the decision log will keep the prices each decision really used. Until that log exists,
an old decision can't be reproduced exactly.

## 7. What comes next

The three clients: company filings, news, and quotes with positions and paper orders.
