# Phase 1 · Step 06: The price restore

Plan step 3 of [the Phase 1 plan](../../../plans/phase-1-import-foundations.md), section 2.
Decision note: [0002 selective restore](../../decisions/0002-postgres-16-debian-selective-restore.md).

## 1. What this does, and what it doesn't

The old project spent weeks collecting prices: 506 stocks, every trading day from 4 January 2010 to
8 September 2026, about two million rows. This step copies that history into Fathom's database and
proves the copy is exact.

It copies only the six tables about prices and the S&P 500 list. The old project's research notes
and AI results stay behind.

It doesn't add anything newer than 8 September 2026. That is the catch-up, step 10. It also copies
the old data's limits: the list is today's S&P 500, not each year's (section 4).

## 2. The commands, explained

### Taking the copy

```
PGOPTIONS='-c default_transaction_read_only=on' pg_dump -h localhost -p 5432 \
  -d strategy_research --data-only -Fc -t public.price_bars ... -f data/dumps/<name>.dump
```

- **`default_transaction_read_only=on`** makes the old server refuse any write from this
  connection. `pg_dump` only reads anyway. The setting means a typing mistake can't matter.
- **`--data-only`** takes the rows without the table definitions. Fathom's tables were already
  built by migration 0001 ([step 05](step-05-database-tables.md)). If the dump created them
  instead, the migration history wouldn't match the real tables.
- **`-t` six times** names exactly the tables to take.
- **`-Fc`** is Postgres's compressed format. The 321 MB of tables became a 72 MB file.

The file's table of contents was checked before using it: six tables, plus two "sequences". A
sequence is the counter that hands out the next row id. Without it, the first new row would ask for
id 1, which is taken, and fail.

### Putting it in

```
pg_restore -h localhost -p 5433 -U fathom -d fathom --data-only --single-transaction --exit-on-error
```

- Before this, all six tables were confirmed empty. Restoring on top of rows would mix two sets.
- **`--single-transaction`** means all or nothing. If row 1,500,000 failed, the database would go
  back to empty rather than keep three quarters of a history that looks complete.

### `scripts/restore/compare.sql`: proving it

Counting rows isn't enough. Two tables can both have 1,987,174 rows and differ in one price. The
script prints a **fingerprint** (section 4) for each stock's whole history and each small table. It
runs on both databases, and the two outputs are compared line by line.

One fingerprint per stock, instead of one for everything, so a difference names the stock. "ORCL
differs" can be investigated. "Something among two million rows differs" can't.

The `COLLATE "C"` in the script fixes the sort order. The two servers run on different systems and
might sort text differently. The same rows in another order would give a different fingerprint and
a false alarm.

## 3. Decisions and rejected alternatives

- **Copy the old data, don't download it again.** Yahoo recalculates old adjusted prices whenever a
  dividend is paid, so a fresh download would give slightly different numbers. Nothing could then
  be compared with the old project's results. A copy can be proved exact.
- **`pg_dump`, not a Python script.** A script would read values into Python and write them out
  again, and each conversion is a chance to round something. It would also need Python to connect to
  the old database, which [step 01](step-01-database-guard.md) blocks on purpose.
- **Six tables, not the whole database.** The old database needs an extension (pgvector) that
  Fathom doesn't have, and its other tables belong to a design Fathom replaced.
- **The dump file isn't in git.** At 72 MB it would fit under GitHub's 100 MB limit, though the
  plan had expected about 320 MB. It still stays out: the repo is public, and this is Yahoo's
  data, whose redistribution terms we haven't checked. It is kept in `data/dumps/` on this Mac.

## 4. Concepts introduced

- **Fingerprint (hash).** A short code calculated from data. Change anything and the code changes.
  Adding 0.000001 to one ORCL price changed ORCL's fingerprint from `19c5…` to `7ad0…`.
- **Survivorship bias.** The 503 members are the companies in the index on 8 September 2026.
  Companies that failed or were removed since 2010 are missing. Example: testing "buy big
  companies in 2010" on this list looks better than reality, because every company on it is known
  to have survived. The restore doesn't fix this. Results that use the list must say so.

## 5. Verification

Run on 2026-12-28:

| Table | Old | Fathom |
| --- | --- | --- |
| price_bars | 1,987,174 | 1,987,174 |
| corporate_actions_log | 7,686 | 7,686 |
| universe_snapshots | 503 | 503 |
| ticker_metadata | 506 | 506 |
| ingestion_runs | 4 | 4 |
| ingestion_run_tickers | 557 | 557 |

- The full comparison is 525 lines: counts, date range, five table fingerprints, two sequence
  checks and 506 per-stock fingerprints. The two sides are **identical**.
- The check was tested too. One ORCL price was changed by 0.000001 inside a transaction that was
  then undone. The comparison reported ORCL and nothing else.

What this proves: Fathom's copy equals the old database. **What it doesn't prove: that the old
database was right.** If the old project stored a wrong Yahoo price, Fathom now has the same wrong
price. The old project tested its own pipeline, and the catch-up step compares three closes by hand,
but nobody has checked two million prices against another source.

## 6. Interview defense

**How do you know the copy is correct?** Every column of every row went into a fingerprint, on both
databases, and all 506 matched. I also broke one value on purpose to show the check notices.

**Why keep the old database if you have a copy?** It is the only thing the copy can be checked
against. The next step changes the timestamp columns, and the same check runs again afterwards.

**Your history has survivorship bias. Doesn't that make every backtest on it wrong? (hard)** It
makes long-only results on this list too optimistic, and we say so where it's used. The luck test
in step 08 helps partly, because it compares a rule against random entries on the same stock, so
both sides share the bias. It doesn't remove it. Fixing it needs historical index membership,
which the free sources used here don't give.

## 7. What comes next

[Step 07](step-07-time-zones.md) gives the timestamps their time zone, which this copy still lacks.
