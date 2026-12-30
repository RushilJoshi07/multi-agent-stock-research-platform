# Phase 1: what was built, in order

Phase 1 brings in the old project's price data and tested maths, and makes them safe to build on.

Read these in order. "Plan step" is the step's ID in
[the Phase 1 plan](../../../plans/phase-1-import-foundations.md), whose numbers don't match the
reading order. Every commit also has a short note in [commits/](commits/).

| Explainer | What and why, in one line | Plan step | Commits |
| --- | --- | --- | --- |
| [01 Database guard](step-01-database-guard.md) | Fathom's Python refuses to connect to the old project's database, so a wrong setting can't damage it. | P1 | `dc543d1` |
| [02 Commit notes](step-02-commit-notes.md) | Each commit's note is its own file, so parallel branches don't fight over one log. | P2 | `23be043` |
| [03 Number checker](step-03-number-checker.md) | Code that rejects any number in a report that doesn't match a stored value. | 10 | `68bacdf`, `03bdc7e`, `419c10b`, `e8f9d92`, `22214c6`, `b433732`, `c9f3783`, `5f99f94`, `314bd01`, merge `b744863` |
| [04 Packages](step-04-packages.md) | The twelve libraries the imported code needs, at the versions its tests passed on. | 1 | `0ba3120` |
| [05 Database tables](step-05-database-tables.md) | The six empty tables for prices and the S&P 500 list, built by numbered migrations, plus safe test databases. | 2 | `2bce441` |
| [06 Price restore](step-06-price-restore.md) | Copies 16 years of prices from the old database and proves the copy is exact. | 3 | `04f274f` |
| [07 Time zones](step-07-time-zones.md) | Proves the old timestamps were New York time and turns them into exact instants. | 4 | `be767de` |
| [08 Backtester](step-08-backtester.md) | Replays a trading rule on old prices without seeing the future, says "no trades" cleanly, and tests whether a result could be luck. | 5b, 6b, 7b | `f185e8d`, `7d35930`, `75bd841`, `554ca67`, `c3e0a4c`, `18f1a60`, merge `dfa8beb` |
| [09 Price pipeline](step-09-price-pipeline.md) | Downloads new prices, handles splits and dividends, and stores the S&P 500 list. | 5a, 6a, 7a | `814aaaa`, `a5dbc51`, `f5a1677`, `4bc2efe`, `d1c286c`, merge `34ab81d` |
| [10 Catch-up](step-10-catch-up.md) | Brings the prices from 8 September to 28 December 2026 and updates the S&P 500 list. | 8 | `550e67c` (no code) |
| [11 Nightly job](step-11-nightly-job.md) | Brings prices up to date by itself, at 23:30 and again at 07:30 the next morning. | 9 | `2ae374d`, `ab37b20` |
| [12 Price corrections](step-12-price-corrections.md) | Downloads the last five days again every night, corrects them, and refuses impossible prices. | 9 | `c609dcb`, `bbdfab8` |
| [13 Stopped stocks](step-13-stopped-stocks.md) | Records which stocks no longer trade, and refreshes the S&P 500 list when it is four days old. | 9 | `bbdfab8`, `d0d7b90` |
