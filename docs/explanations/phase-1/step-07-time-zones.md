# Phase 1 · Step 07: Time zones on the timestamps

Plan step 4 of [the Phase 1 plan](../../../plans/phase-1-import-foundations.md), with item 1 of its
"Changes from review" (evidence for every column).

## 1. What this does, and what it doesn't

Every price row records when it was downloaded. The restored rows said things like
`2026-09-08 18:44:15`, without saying **where** it was 18:44. New York and London are five hours
apart, so that is not a moment in time. It is a guess.

This step works out which zone the old values used, proves it for each of the six columns, and
converts them. Now the row says `2026-09-08 22:44:15+00`: 22:44 in UTC, a single exact moment.

It changes no price. It also doesn't use the timestamps yet; the "what did we know at time T?"
queries come in Phase 2.

## 2. How the old values went wrong

The old Python code was correct. It wrote the time in UTC, and said so. But the column's type was
`timestamp without time zone`, and the old server was set to New York. For that combination
Postgres converts the value to its own zone and then drops the label. Tested on Fathom's test
database:

| Written | Server zone | Stored |
| --- | --- | --- |
| 22:44:15 UTC | New York | 18:44:15 |
| 22:44:15 UTC | UTC | 22:44:15 |

Fathom's server runs in UTC. So without this step the same column would have held old rows in New
York time and new rows in UTC, with nothing to tell them apart. A row could look four or five hours
older than it is. For Sacred Gate 1 (never use data from after the decision), that is the
difference between "known before the decision" and "known after it".

## 3. The evidence, column by column

The plan required evidence for each column, and a stop if any lacked it. None did.

| Column | Old code that wrote it | Written as |
| --- | --- | --- |
| `price_bars.fetched_at` | `src/data_pipeline/fetch/prices.py:52` | `datetime.now(tz=timezone.utc)` |
| `ticker_metadata.updated_at` | `src/data_pipeline/ingest/upsert.py:66` | the same |
| `corporate_actions_log.detected_at` | `src/data_pipeline/ingest/corporate_actions.py:55` | the same |
| `ingestion_runs.started_at` | `src/data_pipeline/ingest/runner.py:25` | the same |
| `ingestion_runs.finished_at` | `src/data_pipeline/ingest/runner.py:46` | the same |
| `universe_snapshots.snapshot_at` | `scripts/expand_universe_sp500.py:109` | the same |

- Git history shows these lines never changed after they were first written.
- The old server's zone is New York, set in a settings file last changed on 21 July 2026, five days
  before the first row. No user or database overrides it.

That explains the mechanism. An independent check comes from **the files on disk**. Postgres keeps
each table in a file, and the Mac records when a file was last written, on its own clock:

| Table | Latest value stored | File last written (New York time) |
| --- | --- | --- |
| `universe_snapshots` | 8 Sep, 18:30:38 | 8 Sep, 18:31:15 |
| `corporate_actions_log` | 17 Aug, 20:26:59 | 17 Aug, 20:38:41 |

The stored values are seconds to minutes before the file times, as they should be: Postgres writes
to disk a little after the change. If the values were UTC, the files would have been written around
14:30 and 16:30.

`fetched_at` and `updated_at` have no file of their own to check, because those tables were touched
again later. They fall inside the start and finish times of the download runs. That is weaker
evidence, because the run times come from the same code. The run times themselves are backed by the
plan's check against the old project's commit times, and all six columns share one mechanism.

One trap was ruled out. When clocks go back in November, 01:30 happens twice, and no conversion can
tell which was meant. No stored value falls on a clock-change day.

## 4. The code, explained

```python
f"ALTER TABLE {table} ALTER COLUMN {column} TYPE timestamptz "
f"USING {column} AT TIME ZONE '{zone}'"
```

`AT TIME ZONE 'America/New_York'` means "read this clock time as New York time". Without it,
Postgres would use whatever zone the connection happened to have. On Fathom that is UTC, so every
value would have been quietly wrong by four hours. Using the zone's name, not a fixed "minus four",
matters too: New York is four hours behind UTC in summer and five in winter.

```python
type_annotation_map = {datetime: DateTime(timezone=True)}
```

This line in `models.py` makes every datetime column time-zone aware, including ones nobody has
written yet. Fixing six columns repairs the past. This prevents the seventh.

## 5. Decisions and rejected alternatives

- **Store exact instants, not "UTC by agreement".** Many projects keep columns without a zone and
  agree that everything is UTC. The old project shows how that fails: the code did use UTC, and the
  database changed it silently.
- **Convert the old rows, don't just switch new ones.** The alternative was to leave old rows alone
  and note the date the rule changed. Every future query would then need to know that date.
- **One zone per column in the script**, though all six are the same. Each was checked on its own,
  so each is stated on its own.
- **What it would cost to change later:** the conversion is reversible with the migration's
  downgrade, as long as no value falls in the repeated November hour.

## 6. Verification

Run on 2026-12-28:

- The tests were written first. They failed by showing the bug: the same instant was stored as
  22:44:15 or 18:44:15 depending on the server's setting.
- One test builds the old tables, inserts a summer and a winter row in all six columns, migrates,
  and checks the exact UTC result. Another fails if any table ever has a timestamp without a zone.
- `make test`: 171 passed. Lint clean.
- After the migration the old database, read as New York time, was compared with Fathom's: all 520
  data lines are **identical**, including all 506 per-stock fingerprints. So nothing else moved.

**What went wrong on the way.** Before the real migration I meant to rehearse it inside a
transaction that would be undone. Instead the change was really applied, outside Alembic and before
the review had finished.

The cause was one line in a script I wrote for the occasion. It built the SQL file like this:

```sh
echo "\timing on"; echo "BEGIN;"; ...the six ALTER statements...; echo "ROLLBACK;"
```

`\timing on` is a command for `psql`, the Postgres command line. But the shell on this Mac, zsh, reads
`\t` inside `echo` as a tab. The file therefore began with a tab and `iming on`, followed by `BEGIN;` on
the next line. To `psql` that is one statement, `iming on BEGIN;`, and it is nonsense. It printed an
error and **went on**, because by default it doesn't stop at errors. No transaction had started, so
each `ALTER` took effect at once, and the `ROLLBACK` at the end had nothing to undo. Repeated on an
empty test database, the same few lines leave a table behind after their `ROLLBACK`.

Three things had to go wrong together: a lost character, a tool that continues after an error, and a
script that never asked which database it was in. The last one is the one to fix, because the next
script will have a different bug.

The data came out
correct. But Alembic's record still said "not migrated", and running the migration on top would
have shifted every time by hours. I reversed the change in one transaction, proved the tables were
again identical to the old database in content and definition, waited for the review, and then ran
the migration normally. A backup from before all of this is in `data/dumps/`.

**What changed because of it** (`src/data_pipeline/db/target.py`):

- A migration must name its database and say whether it is a rehearsal:
  `make migrate DB=fathom_test MODE=apply`. Before, it used the setting, which is the real one.
- The real database must be named twice: `make migrate DB=fathom CONFIRM=fathom MODE=apply`.
- A rehearsal is now built in, `MODE=rehearse`. The transaction is opened in Python before
  Alembic starts, so Alembic can't commit it. Nobody has to write a rehearsal script again.
- The mode has no default. In the first version a rehearsal was an extra word, `REHEARSE=yes`. The
  review pointed out that `make` ignores words it doesn't know, so `REHEARSAL=yes` would have run the
  migration for real: the same accident again.
- Migrations started from Python, which means from tests, can never reach `fathom`.

What this doesn't prove: that the old computer's clock was right.

## 7. Interview defense

**How do you know the old times were New York and not UTC?** Three separate sources agree: the code
and server setting, an experiment that reproduces it, and the operating system's file times.

**Why does four hours matter for daily prices? (hard)** Because decisions happen at a moment. The
market closes at 16:00 in New York. A price downloaded at 18:44 New York time, misread as 18:44
UTC, looks like it was known at 14:44, before the close. A backtest or agent would be allowed to
use a closing price before it existed.

**Why didn't you just set Fathom's server to New York as well?** The stored values would still be
ambiguous every November, and the first server with another setting would bring the problem back.
Inside Docker the default is UTC, so that would happen easily.

## 8. What comes next

The price pipeline (step 09) writes to these columns. The as-of queries that rely on them arrive in
Phase 2.
