# Phase 1 · Step 05: The database tables

Plan step 2 of [the Phase 1 plan](../../../plans/phase-1-import-foundations.md), plus item 2 of its
"Changes from review" (separate test databases). Imported from the old project's
`src/data_pipeline/db/models.py`, commit `49cc803`.

## 1. What this does, and what it doesn't

Fathom's database had no tables. This step creates the six that hold prices and the S&P 500 list,
in exactly the shape the old project had them:

| Table | One row is | Example |
| --- | --- | --- |
| `price_bars` | one stock on one trading day | AAPL, 2026-09-08, open, high, low, close, volume |
| `corporate_actions_log` | one split or dividend | a 4-for-1 split on a date |
| `universe_snapshots` | one S&P 500 member at one moment | "on 8 September, ORCL was a member" |
| `ticker_metadata` | one stock's sector and industry | ORCL, Technology |
| `ingestion_runs` | one download job | started, finished, success |
| `ingestion_run_tickers` | one stock within one job | 4 rows written, or the error |

It also sets up **migrations** (section 4), two extra test databases, and shared test fixtures.

It puts no data in the tables. That is [step 06](step-06-price-restore.md). It doesn't download
anything either; the download code comes later, in step 09.

## 2. The code, explained

### `src/data_pipeline/db/models.py`: the tables as Python classes

```python
class PriceBar(Base):
    ticker: Mapped[str] = mapped_column(String(16), primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    raw_close: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    adj_close: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    fetched_at: Mapped[datetime] = mapped_column()
```

- **Two key columns.** The primary key is ticker plus date, so the database itself refuses a second
  AAPL row for the same day. Running the same download twice can't create duplicates.
- **`Numeric(18, 6)`, not a float.** A float can't hold 0.1 exactly. Numeric stores the decimal
  digits as written, which matters when a later check asks "does this number equal the stored one?"
- **`raw_` and `adj_` side by side.** `adj_` is corrected for splits and dividends, so a 4-for-1
  split doesn't look like a 75% crash. `raw_` is not corrected for dividends. **`raw_` is not always
  the price people paid, though.** Yahoo's "raw" history is already corrected for every split that
  happened before the download. Example from the restored data: Apple's `raw_close` for 6 June 2014
  is 23.06. It traded near 645 that day, before a 7-for-1 and a 4-for-1 split (23.056 × 28 ≈ 645.6).
  Splits after a row was stored don't change its `raw_` values, so those rows do keep the price as
  traded. Never compare `raw_` values across a split without checking the splits in
  `corporate_actions_log`.
- **`fetched_at`.** When Fathom learned this row. Sacred Gate 1 (no lookahead) needs it.

### `migrations/env.py`: how Alembic reaches the database

```python
engine = make_engine(context.config.attributes.get("url") or get_settings().database_url)
```

Alembic's own template builds its own connection. That would walk around the guard from
[step 01](step-01-database-guard.md). Using `make_engine` means a wrong `DATABASE_URL` that points
at the old project is refused here too. A test runs the real `alembic` command against the old
address and checks that it is refused.

Offline mode, which prints SQL without connecting, is switched off, because it never opens the
connection the guard checks.

### `migrations/versions/0001_price_and_universe_tables.py`

Creates the six tables. Two choices matter:

- **It keeps the old, flawed timestamp type.** The old columns don't record a time zone. That is a
  real problem ([step 07](step-07-time-zones.md) fixes it), but the restore has to be checked
  against the old database first, and that check is only simple when both sides have the same type.
- **It can't be undone by command.** `downgrade()` raises an error. The automatic undo of "create
  these tables" is "delete these tables", and that would delete 16 years of prices.

### `tests/conftest.py` and `tests/support.py`: the shared fixtures

```python
TEST_DB_NAME = re.compile(r"\Afathom_test(_[a-z]+)?\Z")
```

Tests empty the tables before they run. Pointed at the wrong database, that would wipe the price
history. So the name must be `fathom_test`, or `fathom_test_` plus lowercase letters. `fathom` is
refused. The name is checked in the setting, again after connecting, and once more immediately
before the statement that empties the tables.

`\Z` instead of the more common `$`: in Python, `$` also matches just before a trailing newline, so
`"fathom_test\n"` would pass.

A test that needs no database asks for no fixture and connects to nothing. In the old project,
every test needed a database, even pure arithmetic.

## 3. Decisions and rejected alternatives

- **Migrations, not `create_all()`.** SQLAlchemy can create missing tables from the classes in one
  call. It can't change a table that already exists. The next step changes column types on a table
  with two million rows, which needs a migration. Mixing the two would leave nobody sure which one
  made the current tables.
- **One test database per worktree.** Two AI sessions run tests at the same time tonight. With one
  shared database, session A would empty the tables in the middle of session B's test, and B would
  fail for no reason in its own code. The alternative, one schema per session inside one database,
  would need every query to carry the schema name.
- **The tables were not improved on the way in.** For example, `status` could be an enum. Every
  improvement would make "is this the same as the old database?" harder to answer.
- **What it costs to change later:** little. A new migration changes a column. Renaming
  `price_bars` would be costlier, because every later step reads it.

## 4. Concepts introduced

- **Migration.** A numbered script that changes the database's shape. The database remembers the
  last number applied, in a small table called `alembic_version`. Running `make migrate` applies
  only the missing ones. Without this, two copies of the database drift apart and nobody knows how.
- **Schema drift.** The Python classes say one thing and the real tables another. A test compares
  the two and fails on any difference.
- **Fixture.** Setup code that pytest runs for the tests that ask for it by name.

## 5. Verification

Run on 2026-12-28:

- The tests were written first and failed, because the code didn't exist.
- `make migrate` built the tables in `fathom`. (Since [step 07](step-07-time-zones.md) the command needs the
  database's name.) A dump of the table definitions from the old
  database and from Fathom's was compared: 85 lines each, **identical**.
- `make test`: 167 passed. Lint clean.
- The review found that the first version of two tests couldn't fail. One checked that the tables
  start empty, but nothing had ever filled them. Another checked a database that was already
  migrated, so a mistake in the migration script would have gone unseen. Now one plants rows first,
  and the other builds everything from an empty schema on every run. Both were then proved by
  breaking the code on purpose: removing the emptying step, and changing a column in the migration.
  Each break made exactly the right test fail.
- The tests that use tables also pass on `fathom_test_a` and `fathom_test_b`, run at the same time.
- A test run deliberately pointed at `fathom` stopped before running anything.

What this doesn't prove: that the test databases would catch a problem that only appears with two
million rows. Tests use small tables.

## 6. Interview defense

**Why copy a schema you know has a flaw?** To separate two questions. "Did the copy work?" is
answered with an exact comparison. "Is the time zone right?" is answered afterwards, with its own
evidence. Doing both at once means that if a value differs, you can't tell which step caused it.

**What stops a test from deleting your real data? (hard)** Three name checks: the setting, the
connected database, and the line before the delete. Underneath those, the step 01 guard blocks the
old project's server. The honest weakness: all of this lives in Python. Someone typing `psql` by
hand is not protected.

**Why didn't you just use SQLite for tests?** The code uses Postgres features, such as "insert or
update on conflict", and Postgres rules for time zones. SQLite would pass tests that Postgres
fails.

## 7. What comes next

[Step 06](step-06-price-restore.md) fills these tables with the old project's price history.
