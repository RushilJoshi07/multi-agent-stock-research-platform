# Fathom status

Last updated: 2026-12-29 · by: Claude Code, unattended overnight run on branch `phase-1-overnight`
(report: `docs/overnight/2026-12-28-report.md`)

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
  `phase-1-overnight`.
- Phase 1, plan steps 2, 3 and 4: six tables and migrations 0001 and 0002; the old price history
  restored and proved identical (1,987,174 rows, 506 tickers); timestamps now carry their time zone.
  Commits `2bce441`, `04f274f`, `be767de`, on `phase-1-overnight`.
- Phase 1, plan steps 5b, 6b and 7b: the backtester, the significance test and the zero-trade fix.
  Merge `dfa8beb`. Six indicators could see later prices: VHM, ZIGZAGD, ZIGZAGS, ZIGZAGV and
  CDL_INSIDE are blocked, and HT_TRENDLINE has lost the setting that exposed it.
- Phase 1, plan steps 5a, 6a and 7a: the price pipeline, the S&P 500 snapshot and the market
  calendar. Merge `34ab81d`.
- Phase 1, plan step 9: the nightly price job, **not installed**. Commit `2ae374d`.
- Phase 1, plan step 11: the gate, `make gate PHASE=1`. Commit `ab37b20`.
- Phase 1, plan step 10: the number checker (`src/fact_check/`, 54 tests), merged from
  `worktree-number-checker` into `phase-1-overnight` as `b744863`. Nothing calls it yet. **Phase 3
  must add three things with its first caller:**
  1. Tie each value to the right metric. Today "a 0.77% win rate" passes if any claim, such as a
     Sharpe ratio, rounds to 0.77.
  2. One entry point that runs `validate_claims` before the prose scan and rejects on either. Run
     alone, the scan trusts invented claims.
  3. Reports use digits, not number words. "Fifty-two percent" is invisible to the scan.

- Phase 1, plan step 8: the catch-up. `fathom` holds 2,052,687 bars for 517 tickers, 2010-01-04 to
  2026-12-28, and a member list from 2026-12-29. Five companies were bought, and Yahoo no
  longer has their daily prices after 2026-09-08: AES, KVUE, PSKY, TECH, WBD. Explainer: `step-10-catch-up.md`.

## In progress
- Phase 1 is **not recorded as passed**. `make gate PHASE=1` passed 11 of 11 on 2026-12-29, but "the
  nightly job ran by itself" is NOT CHECKED, because the job isn't installed.
- Nothing from `phase-1-overnight` is on `main`; merging is the user's call.
- `plans/phase-2-data-sources-proposal.md` is a proposal, not approved.

## Next
1. The user reads the overnight report, checks three closes by hand, and merges `phase-1-overnight`
   into `main` with `git merge --no-ff` (CI then runs for the first time on this work).
2. Settle the nightly job's open points (Known issues), then the user runs `make nightly-install`.
3. After one night, check that the job ran by itself. Only then record the Phase 1 gate and write the
   phase summary.
4. Decide on the Phase 2 proposal.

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
- The significance test uses 300 resamples by default, so its smallest possible p-value is 1/301.
  With the correction for many tests, nothing can pass from the 16th test on. A caller that runs `n`
  tests needs at least `n / 0.05` resamples, and nothing enforces that yet.
- The backtester charges a commission only: no spread and no slippage. `load_price_data` has no
  required end date, so a caller that must not see the future has to pass one.
- Nightly job, to decide before installing it: (0) 19:00 is too early. Of the bars for 2026-09-08,
  downloaded 2.6 hours after the close, Yahoo later changed the volume in 457 of 460 and the open, high
  or low in dozens (closes unchanged). `ingest` never asks for a stored day again, so the early values
  stay. Recommended: download the last few stored days again each night; (1) a stock that has stopped trading makes every night
  end in failure, because nothing marks it as gone; (2) the Postgres container has no restart policy,
  so after a reboot the job probably fails until someone runs `make up`; (3) nothing refreshes the
  S&P 500 list on a schedule, and the Phase 1 gate refuses a list older than 7 days.
- Yahoo answers for a stock that has stopped trading with its last quote, shaped like a daily bar, and
  the pipeline stores it. Four such bars: PSKY 2026-10-22 (wrong: open below low), AES 2026-12-04
  (unclear), KVUE 2026-10-30 and TECH 2026-12-01 (their real last days). None is in the index now. Recommended: refuse a bar from
  outside the requested days, or whose open or close is outside its high and low.
- PSKY became SKYD on 2026-10-06. Both histories are stored, so a study across all stocks counts the
  company twice before that date.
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
