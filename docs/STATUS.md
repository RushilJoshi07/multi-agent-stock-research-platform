# Fathom status

Last updated: 2026-12-30 · by: Claude Code, on branch `phase-2-data-sources`

**Current phase:** 1 — Import the foundations. (Phase 0 gate passed 2026-10-24.)

## Done
- Phase 0 proposal approved with changes (2026-10-19).
- Step 1: ignore files, `.env.example`, CLAUDE.md, this file, `docs/ideas.md`,
  decisions 0001–0006. Commit `79d788b`, pushed.
- Step 2: `.claude/` settings, commit-log hook, rules, skills, agents. Commit `9db2fd7`, pushed.
  The hook ran live on that commit and wrote its own stub.
- Step 3: Python project (uv, exact pins, `uv.lock`), `GET /health`, postgres + redis services
  in `compose.yaml`, 7 tests against real services, pytest-socket network guard, 5432 guard.
  Commit `a8f660e`, pushed. Verified: 7 passed, ruff check and format clean, guard stopped
  three bad `DATABASE_URL_TEST` values. Explainers: `step-01-claude-code-setup.md`,
  `step-03-health-check.md`.
- Step 4: empty React app in `web/` plus the 14-day dependency rule (decision 0007,
  `.claude/rules/dependencies.md`, `scripts/check_dependency_age.py`). Commit `b8655b2`, pushed.
  Lint, typecheck, 5 Vitest tests and build pass on Node 24.21.0; both lockfiles within the
  2026-10-06T23:59:59Z cutoff; `/api/health` 200 through the Vite proxy; page checked by hand in
  a browser once.
- Step 5: full Compose stack, Makefile, Phase 0 gate test with the deselection check, uv 0.12.23
  and Python 3.13.16. Commit `b2cdaa9`, pushed. `make gate PHASE=0`: 6 passed, "6 gate tests ran,
  0 deselected, 0 skipped".
- Step 5 follow-up:
  - the web container bind-mounts only `web/src` and `web/index.html`, with `node_modules` and
    config in the image;
  - `make up` sets `BUILDX_NO_DEFAULT_ATTESTATIONS=1`, so a second `make up` recreates nothing;
  - `.dockerignore` excludes `.env` files at any depth;
  - the leftover anonymous volumes and the `alpine:3.22` image were deleted;
  - the step 5 explainer, and the CLAUDE.md image-pull rule.

  Commit `6578dd5`, pushed.
- `.vscode/settings.json` committed with `python.terminal.useEnvFile: false`, so VS Code terminals
  never load `.env`. Commit `4aa17d5`, pushed.
- Step 6: CI (`.github/workflows/ci.yml`): backend, web and dependency-age jobs; `contents: read`;
  no secrets; actions pinned to commit SHAs under the 14-day rule (checkout v7.0.1, setup-uv
  v10.2.0, setup-node v7.0.0). The 14-day rule now covers GitHub Actions; decision 0005's CI line
  updated. Commit `4c3aa31`, pushed by the user with a token that has the `workflow` scope
  (Claude's push was rejected without it). First CI run green.
- Step 7: Phase 0 gate passed (see Gate results), including a cold start from empty volumes.
  Step 6 explainer and Phase 0 summary written with the explanation-writer skill. Closing commit
  `1145998`, pushed.

- Phase 1, plan step P1: `DATABASE_URL` guard against the old Postgres. Commit `dc543d1`, on `main`.
- Phase 1, plan step P2: one commit-log file per commit. Commit `23be043`, on `main`.
- Phase 1, plan step 1: the twelve packages, cutoff 2026-12-14T23:59:59Z. Commit `0ba3120`, on
  `phase-1-data-foundation`.
- Phase 1, plan steps 2, 3 and 4: six tables and migrations 0001 and 0002; the old price history
  restored and proved identical (1,987,174 rows, 506 tickers); timestamps now carry their time zone.
  Commits `2bce441`, `04f274f`, `be767de`, on `phase-1-data-foundation`.
- Phase 1, plan steps 5b, 6b and 7b: the backtester, the significance test and the zero-trade fix.
  Merge `dfa8beb`. Six indicators could see later prices: VHM, ZIGZAGD, ZIGZAGS, ZIGZAGV and
  CDL_INSIDE are blocked, and HT_TRENDLINE has lost the setting that exposed it.
- Phase 1, plan steps 5a, 6a and 7a: the price pipeline, the S&P 500 snapshot and the market
  calendar. Merge `34ab81d`.
- Phase 1, plan step 9: the nightly price job. Commit `2ae374d`. Installed on 2026-12-29 for 19:00, and on 2026-12-30
  for 23:30 (Monday to Friday) and 07:30 (Tuesday to Saturday), New York time (decision 0010).
- Phase 1, plan step 11: the gate, `make gate PHASE=1`. Commit `ab37b20`.
- Phase 1, plan step 10: the number checker (`src/fact_check/`, 54 tests), merged from
  `worktree-number-checker` into `phase-1-data-foundation` as `b744863`. Nothing calls it yet. **Phase 3
  must add three things with its first caller:**
  1. Tie each value to the right metric. Today "a 0.77% win rate" passes if any claim, such as a
     Sharpe ratio, rounds to 0.77.
  2. One entry point that runs `validate_claims` before the prose scan and rejects on either. Run
     alone, the scan trusts invented claims.
  3. Reports use digits, not number words. "Fifty-two percent" is invisible to the scan.

- Phase 1, plan step 8: the catch-up. `fathom` holds 2,053,197 bars for 517 tickers, 2010-01-04 to
  2026-12-29, and a member list from 2026-12-29. Five companies were bought, and Yahoo no
  longer has their daily prices after 2026-09-08: AES, KVUE, PSKY, TECH, WBD. Explainer: `step-10-catch-up.md`.

- Phase 1, plan step 9, second part: corrections. Commits `e639545`, `c609dcb`, `bbdfab8`, `d0d7b90`.
  Explainers `step-12-price-corrections.md` and `step-13-stopped-stocks.md`, decision 0010.
  - Each night the last five sessions are downloaded again and corrected; impossible prices are refused.
  - AES, KVUE, PSKY, TECH and WBD are marked as stopped, with source; the job leaves them out.
  - The S&P 500 list is refreshed when it is four days old, if both sources agree.
  - The one-time repair of days stored too soon: 1,472 values corrected, 34 of them closes.
  - `make migrate` needs a database and a mode; the significance test says when it can't judge.
  - Migration 0003 is applied to `fathom`. Backup from before:
    `data/dumps/fathom_before_price_repair_2026-12-29.dump`.
- Phase 1, plan step 9: two wrong price rows deleted from `fathom` on 2026-12-29, PSKY 2026-10-22 (open below
  low) and AES 2026-12-04 (three days after its last trading day). Both are in the backup named above.
- The three closes for 2026-12-28 (AAPL 343.76, JPM 311.42, ORCL 117.71) are verified against outside
  sources.

## In progress
- Phase 1 is **not recorded as passed**. `make gate PHASE=1` passed 12 of 12 on 2026-12-29, at 15:28 and again
  at 21:53 (503 of 503 members up to date), and on 2026-12-30 with the two new start times, but "the nightly job ran by itself" stays NOT CHECKED:
  - It counts when a scheduled run, at 23:30 or at 07:30, exits 0 with every active stock up to date. Either is enough.
  - The first scheduled run was at 19:00 on 2026-12-29 (run `2f3bb573`, 19:00:07 to 19:09:02). It started by itself and
    ended as `partial_success`, launchd exit code 2.
  - 496 of 512 prices were stored. 16 were refused, because Yahoo's open was outside the day's own range.
  - Yahoo corrected all 16 between 21:22 and 21:37. A run by hand at 21:37 stored them (run `7cc3a173`, exit
    code 0). A run by hand doesn't count for this condition.
- `phase-1-data-foundation` is on `main` since 2026-12-30: the user merged pull request 1 as `c1a257a`. The main folder is on
  `main`, and the scheduled price job runs from it, with both start times loaded. The branch is kept for now.
- Phase 2 has started early, as a one-time exception (decision 0011). It lives on `phase-2-data-sources`, in a worktree,
  with the database `fathom_phase2`. Nothing of it is on `main`.

## Phase 2 (only on `phase-2-data-sources`, not reviewed by the user, **not recorded as passed**)
- Plan steps 1 and 2: the "what was known when" rules, ten tables (migration 0004), one shared way to ask a source.
  Commits `63165d7`, `1c33cce`, `a3c01a3`. Decisions 0011 and 0012.
- Plan step 3, SEC: merge `c16a83b`. Step 4, Finnhub: merge `e8f9753`. Step 5, Alpaca: merge `826565b`.
- Plan step 6: ORCL, JPM, SNDK, VYLR and SKYD fetched for real into `fathom_phase2`: SEC figures, 482 news articles, five
  quotes. SEC figures of all 503 S&P 500 members are stored too.
- Plan step 7: `make gate PHASE=2`, commit `eb9146a`: 13 passed, 0 skipped, on 2026-12-29. Only a person could check two things, and the
  user did both on 2026-12-30:
  - three Oracle figures against the report on sec.gov: **PASS**;
  - one paper order: **PASS**. Order `fathom-52fc1dc0-425a-472a-a831-6f5b48504974`, buy 1 ORCL, limit 50, day, at 13:30 New York
    time. Stored as intended, sending, pending_new. The repeated number was refused (HTTP 422, code 40010001, "client_order_id
    must be unique"), and an unknown number answered 404.
- `make gate PHASE=2` on 2026-12-30: 15 passed, 0 skipped, every condition met. **Not recorded as passed until Phase 1 is.**
- How an order ended: `make paper-order-status ORDER=<number>` asks Alpaca and stores a change. It can't send, change or cancel.
  The order's last stored status is `pending_new`. To record how it ended, after 16:00 New York time on 2026-12-30:
  `make paper-order-status ORDER=fathom-52fc1dc0-425a-472a-a831-6f5b48504974`, in the Phase 2 worktree.
- Fewer gaps in the figures (migration 0005, table `debt_totals`): total debt calculated by Fathom, labels accepted for some
  companies, earlier SEC numbers. Code review done twice.
  All 503 companies fetched again on 2026-12-30. Explainer: `step-06-fewer-gaps.md`, with the numbers before and after.
- Phase 3 proposal: `plans/phase-3-agent-team-proposal.md`. Not approved.
- Explainers: `docs/explanations/phase-2/`.

**Known gaps in Phase 2**
- Of 503 companies, the newest report gives revenue for 461, net income for 463, equity for 455, cash for 422, gross profit
  for 182, and total debt for 172 (54 reported, 118 calculated by Fathom).
  32 companies have no figures from their newest report at the SEC itself.
- Older reports now say which figures they lack: 1,879 are marked as having no revenue that Fathom accepts, from 2009 to 2022.
  One report can't be marked, because its period isn't clear (LyondellBasell's 10-K of 2012-02-29). Another 139 have no figures
  at the SEC's data service and no row: 42 from before 2010, and 59 from 2026.
- "Missing" can also mean a label that Fathom doesn't accept. BlackRock's revenue before 2016 is under
  `RevenuesExcludingInterestAndDividends`.
- A company that gets a new SEC number looks new until its earlier number is written into `EARLIER_NUMBERS`, with a source. Done
  for Exxon Mobil, BlackRock and Sysco.
- The 44 entries in `company_labels.py` were read by Claude Code, not checked by the user. Calculated debt totals were compared
  with the balance sheet only for the newest report of each company.
- 19 tests of the data sources fail if the database's clock is ahead of the Mac's (tried with 50 milliseconds). They ask what is
  known "now" by the Mac's clock, right after a row was stored by the other. Not seen in a normal run. The one test that failed
  with the database's clock behind is fixed.
- Not confirmed at Alpaca: whether a number stays refused after its order has ended; how a position or a filled order looks;
  how BRK.B is written. Orders wait 10 minutes before a second try; the 10 minutes are a guess.
- Not confirmed at Finnhub: the most articles in one answer (179 seen), the time zone of its days, the exact edge of one year.
- Test databases: `fathom_test` belongs to Phase 1 (migration 0003). On this branch, put
  `DATABASE_URL_TEST=...fathom_test_a`, `_b` or `_c` in front of every pytest or gate command, until this branch is merged.
  Without it, Phase 1's tests and gate stop working. That happened on 2026-12-30 and was repaired: `fathom_test` is at 0003
  again, with eleven empty tables of this branch parked in its schema `phase2_parked`.

## Next
1. After one good scheduled run (the first is due on 2026-12-30 at 23:30), record the Phase 1 gate and write the phase summary.
2. Then record the Phase 2 gate, and write its summary.
3. The user reviews the pull request of `phase-2-data-sources`.

Phase 1 "Done when": all imported tests pass; a query shows every S&P 500 ticker's latest price
is from the last trading day; a backtest with zero trades returns a clean result.

## Gate results
| Phase | Result | Date | Evidence |
| --- | --- | --- | --- |
| 0 | PASS | 2026-10-24 | Cold start: read-only queries showed 0 tables (0 non-system relations) in `fathom` and `fathom_test` and 0 Redis keys; then `docker compose down -v` (approved once) removed all containers and both volumes. `make gate PHASE=0` from that empty state, on `4c3aa31`: 6 passed in 13.60s, "GATE CHECK: 6 gate tests ran, 0 deselected, 0 skipped", make exit 0; `/health` ok (postgres 16.14, redis ok), and `degraded` with Redis stopped. Postgres log: "running /docker-entrypoint-initdb.d/01-create-test-db.sql" / "CREATE DATABASE"; new volume created 2026-10-24T20:22:29Z; `make test` 7 passed against the recreated `fathom_test`. An earlier gate run the same day on the already-running stack also passed 6 of 6. CI on `4c3aa31` green: backend, web and dependency-age all success, confirmed by the user and by the GitHub API. Run: https://github.com/RushilJoshi07/multi-agent-stock-research-platform/actions/runs/40123000260 |

## Known issues
- arq's maintenance status is unverified. Check before Phase 4 starts and report.
- The web container bind-mounts the single file `web/index.html`. Editors that save by writing a
  new file and renaming it replace the file on the Mac, but the container keeps seeing the old
  one until `make up` or a restart. `web/src` is a directory mount and isn't affected.
- Phase 6: production images keep build attestations (provenance). `BUILDX_NO_DEFAULT_ATTESTATIONS=1`
  in `make up` is for local development images only.
- Phase 6 decision: pin Docker images by digest (`image@sha256:...`). Tags such as
  `postgres:16.14-bookworm` can be re-pushed by Docker Hub, so a tag isn't immutable.
- `fsevents@2.3.3` (macOS file watcher, pulled in by the web tooling) has an install script that
  npm 11 didn't run because it isn't approved (`npm install-scripts approve`). Lint, typecheck,
  tests, build and the dev server all worked without it. Not approved; decide if file watching
  misbehaves.
- Live tests (`6a3babb`): they are skipped unless `FATHOM_ALLOW_LIVE=1` is set, and a test marked
  `enable_socket` fails unless it is also marked `live`. Still untested: whether a command prefixed
  with that variable falls outside the allow rule `Bash(uv run pytest *)` and asks first.
- The project skills (`explanation-writer`, `phase-gate`, `session-handoff`) were not available
  as skills in the session that created them ("Unknown skill"); they were followed from their
  files instead. Resolved 2026-10-24: in the next session all three appeared in the skill list,
  and `explanation-writer` (step 6 explainer, Phase 0 summary) and `phase-gate` (Phase 0 gate)
  ran through the Skill tool. They load in a new session, not in the session that creates them.
- `raw_*` prices are not always the prices as traded. Yahoo adjusts them for every split before the
  download (AAPL 2014-06-06 is stored as 23.06; it traded near 645). Rows stored before a later
  split keep their old scale, so `raw_*` can change scale at that split. Use `adj_*` for returns.
  Before showing a historical "raw" price to a user, decide how to undo the splits.
- Nothing counts how many trading rules were tested. The significance test runs enough random versions for the
  count it is given, and says so if it can't judge, but the caller has to supply the count.
- Backtest results are **before trading costs**: a commission only, no spread and no slippage. Say so with
  every result until both are added. `load_price_data` has no required end date, so a caller that must not
  see the future has to pass one.
- Nightly job: when Yahoo finishes correcting was timed on one evening only, 2026-12-29 (between 21:22 and 21:37).
  Whether 23:30 or 07:30 gives a complete run is unknown until the first ones have run. A refused price is named, the
  run counts as failed, and the next run asks again.
- The schedule follows the Mac's clock, which has to be on New York time.
- Nightly job: the containers restart by themselves, but only once Docker Desktop runs. Whether it starts at
  login is unchecked.
- The stopped stocks lack days that Yahoo no longer has: AES 59, TECH 58, KVUE 37, WBD 19, PSKY 19.
- HUBB 2021-05-05 has an impossible bar that Yahoo still gives that way.
- PSKY became SKYD on 2026-10-06. Both histories are stored. `one_ticker_per_company` counts them once; a study
  across all stocks has to use it.
- `check-actions` failures are printed, not stored in the database. Until one is repaired, that stock's
  adjusted prices can be on two scales.
- Phase 6: the old-database guard (`src/core/db_guard.py`) allows port 5432 only for the Compose
  host `postgres`. A managed production database (e.g. Amazon RDS) normally listens on 5432 under
  its own host name, so the guard will refuse it. Phase 6 must allow that one host explicitly, by
  configuration, without loosening the rule for localhost.
- The GitHub repo is public (GitHub API, 2026-10-24: `"private": false`). `docs/plan.md` Phase 0
  says to create a private repo. Not changed; the user decides. Nothing secret is committed
  (`.env` is ignored, CI has no secrets).
- Tests print a `StarletteDeprecationWarning`: Starlette's test client wants `httpx2` instead of
  `httpx`. Tests pass; not acted on (it would add a dependency). Decide before it becomes an error.

## Servers currently up
The full Compose stack, all four running and healthy (`make ps`, 2026-12-29). `api` and `web` were
rebuilt on 2026-12-28 with the Phase 1 packages:
- postgres (`postgres:16.14-bookworm`) on 127.0.0.1:5433
- redis (`redis:7.4.11-alpine`) on 127.0.0.1:6380
- api (`fathom-api`: uvicorn with reload, Python 3.13.16) on 127.0.0.1:8001
- web (`fathom-web`: Vite, Node 24.21.0) on 127.0.0.1:5174

The old project's Postgres (5432) and API (8000) were not touched by Fathom.
