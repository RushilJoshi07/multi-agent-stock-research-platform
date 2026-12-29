# Phase 1 · Step 04: The packages

Plan step 1 of [the Phase 1 plan](../../../plans/phase-1-import-foundations.md), section 5.
Decision notes: [0003 uv and the lockfile](../../decisions/0003-uv-lockfile.md),
[0007 the 14-day rule](../../decisions/0007-dependency-age-14-days.md).

## 1. What this does, and what it doesn't

The old project's code does not run on Python alone. It needs libraries: pandas for tables of
prices, yfinance to download them, backtesting.py to simulate trades, and so on. This step installs
every library Phase 1 will need, in one go, before any old code arrives.

It adds twelve packages by name. Those twelve pull in others, so the lockfile goes to 77 packages.

It doesn't use any of them yet. Nothing in `src/` imports pandas after this step. The only claim is
"the exact set installs and loads on Python 3.13.16, on this Mac and inside the API's Linux image".

## 2. What changed, line by line

### `pyproject.toml`: the twelve pins

| Package | Version | What Fathom uses it for |
| --- | --- | --- |
| yfinance | 1.5.1 | downloads daily prices, splits and dividends from Yahoo |
| pandas | 3.0.3 | tables of prices |
| numpy | 2.2.6 | the arrays under pandas |
| scipy | 1.18.0 | the statistics behind the significance test |
| backtesting | 0.6.6 | the engine that simulates trades bar by bar |
| pandas-ta | 0.4.71b0 | indicators such as RSI and moving averages |
| tenacity | 9.1.4 | retries a failed download after a wait |
| alembic | 1.19.1 | versioned changes to the database tables |
| requests | 2.34.2 | plain web downloads (the S&P 500 list) |
| lxml | 6.1.2 | reads the HTML table on the Wikipedia page |
| openpyxl | 3.1.5 | reads State Street's Excel file of index members |
| exchange-calendars | 4.13.2 | knows which days the New York exchange was open |

Each is pinned with `==`. Example of what that prevents: with `pandas>=3.0`, a fresh install next
month could bring a pandas whose rounding or missing-value behaviour differs, and a backtest would
give a different answer with no change in our code.

The first eleven versions are the ones the old project ran. That matters because the old tests
passed on those versions. If an imported test fails in Fathom, the cause is our import, not a new
library version. exchange-calendars is the one package the old project didn't have.

That promise covers the twelve we name, not everything beneath them. About twenty of the packages
they pull in are newer than in the old project, three by a major version: python-dateutil (2.9 to
3.0), pillow (12 to 13) and soupsieve (2 to 3). If a number ever differs from the old project, this
is one of the places to look.

### `exclude-newer` and `before=`: the cutoff date

```toml
exclude-newer = "2026-12-14T23:59:59Z"
```

This is the 14-day rule. It tells uv to pretend nothing published after 14 December 2026 exists.
The install date was 28 December, and 28 − 14 = 14. `web/.npmrc` carries the same date for the web
packages. Harmful releases of popular packages are usually discovered and pulled within days, so
waiting two weeks lets other people find them first.

### `uv.lock`: one thing that surprised us

After the date moved, `uv lock` said everything was fine and **left the old date inside the
lockfile**. The packages were all older than both dates, so uv saw nothing to do. The two files then
disagreed about the cutoff. Running `uv lock --upgrade-package fathom` forced a fresh resolution:
the date was rewritten and a comparison showed no package version moved.

## 3. Decisions and rejected alternatives

- **All packages in one step, not one per import.** Two worktrees import code in parallel later. If
  each added its own package, both would edit `uv.lock` and the merge would conflict in a
  generated file nobody can sensibly merge by hand.
- **Old versions, not the newest.** Newer releases exist. Taking them would change the library and
  the code at the same moment, so a failure would have two possible causes. Upgrading later is one
  small, separate change with a passing test suite to check it against.
- **numpy stays at 2.2.6.** pandas-ta requires numba 0.61.2, and that numba refuses numpy 2.3 or
  later. Forcing a newer numpy would mean dropping pandas-ta and rewriting its indicators.
- **bokeh and curl-cffi were not held back to the plan's versions.** The plan listed 3.9.2 and
  0.15.0. The lock has 3.10.1 and 0.16.3. They are pulled in by backtesting and yfinance, not
  chosen by us, both pass the 14-day rule, and the owner approved the difference. Pinning them
  would add two lines to maintain for no known benefit.
- **exchange-calendars instead of a hand-written holiday list.** A hand list forgets early closes
  (the day after Thanksgiving closes at 13:00) and one-off closures. The cost is one more
  dependency.

## 4. Concepts introduced

- **Direct and transitive packages.** A direct package is one we name. A transitive one comes along
  because something we named needs it. We name yfinance; it brings curl-cffi. A bad transitive
  package is just as harmful, which is why the date rule covers the whole lockfile.
- **Lockfile.** The exact version and checksum of every package. Two machines installing from the
  same lockfile get the same files.
- **Wheel.** A ready-built package for one operating system and Python version. Without one, the
  installer must compile the code, which needs a compiler and often fails. numba and llvmlite are
  the risky ones here; both have wheels for Python 3.13 on this Mac and in the Linux image.

## 5. Verification

Run on 2026-12-28:

- A brand-new, empty environment was built from the lockfile. All twelve packages, plus bokeh,
  curl-cffi, numba and llvmlite, were imported in it and reported the expected versions.
- exchange-calendars loaded the New York calendar with pandas 3.0.3. The plan had marked that
  combination unverified. It reported 27 November 2026 closing at 18:00 UTC (13:00 in New York,
  the early close) and 25 December 2026 as closed.
- `scripts/check_dependency_age.py`: 77 Python and 175 web packages, all inside the cutoff. The
  newest is narwhals 2.28.0, from 27 October 2026.
- `make test`: 92 passed. `make lint`: clean. Web: 5 tests passed and the build succeeded.
- `make up` rebuilt the API image; all four services became healthy and `/health` returned ok.
  pandas, yfinance, backtesting, pandas-ta and scipy were imported inside the API container.
- The Phase 0 gate still passes, 6 of 6.

What this doesn't prove: that yfinance 1.5.1 still works against today's Yahoo (no download was
made), or that the old code behaves the same on Python 3.13.16 as on 3.13.7. The later steps test
both. CI has not run this lockfile either, because CI runs on `main` and on pull requests, and this
work is on a branch.

## 6. Interview defense

**Why not just use the latest versions?** Because we are moving tested code. Keeping its versions
means a failing test points at the move. Upgrades come afterwards, one at a time.

**Your 14-day rule means you run software with known security holes for two weeks. Isn't that
worse? (hard)** It can be. The rule trades one risk for another: slower fixes against fewer
poisoned releases. For a local paper-trading app with no public users, a poisoned package that
runs code on the developer's Mac is the more likely harm. The rule has an exception for urgent
security fixes, which has to be approved and written down.

**Isn't depending on a beta (pandas-ta 0.4.71b0) a weakness?** Yes, and it has had no release since
September 2025. It is contained: only the indicator code uses it, and it also holds numpy back. If
it breaks on a future Python, the indicators we use can be rewritten in pandas.

## 7. What comes next

The database tables ([step 05](step-05-database-tables.md)), which use alembic, the first of these
packages to do real work.
