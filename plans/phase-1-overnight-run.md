You are running unattended overnight on Phase 1 of Fathom. I am asleep and cannot answer questions. Never use AskUserQuestion and never stop to wait for me. Tonight this message overrides the CLAUDE.md rules "wait for approval on each component" and "one numbered step at a time, then stop". Every other rule still applies.

GOAL
Finish as much of Phase 1 as possible, correctly and in the order below: the 16-year price history restored, verified and caught up, plus the imported price pipeline, backtester, significance test and number checker, all tested. Correct and incomplete is better than complete and doubtful.

FIRST ACTIONS
1. Save this whole message to plans/phase-1-overnight-run.md. After any context compaction, usage-limit pause or restart, re-read that file and docs/overnight/2026-12-28-report.md, check git log and git status, and continue from the first unfinished item. Never redo finished work.
2. Create docs/overnight/2026-12-28-report.md and update it after every step, so it is accurate even if you are cut off.
3. Read CLAUDE.md, docs/STATUS.md, plans/phase-1-import-foundations.md (its "Changes from review" section wins), .claude/rules/ and git log.

PREFLIGHT, right now while I am still awake
- Confirm the branch is main, level with origin/main at 23be043. Expected uncommitted files: pyproject.toml, uv.lock, web/.npmrc, the P2 explainer, the 23be043 note, and the two files you just created. Anything else: leave it alone, list it in the report, and continue if it is unrelated.
- git switch -c phase-1-overnight, commit the plan and report files, and push the branch with -u to prove GitHub access works.
- Check that Docker and the Fathom stack are healthy, the old Postgres answers on localhost:5432, local pg_dump and pg_restore work, and at least 5 GB of disk is free. You may run make up, and brew services start postgresql@16 if the old server is down.
- Start one trivial subagent to prove subagents work.
- Then print exactly "PREFLIGHT OK" or "PREFLIGHT FAILED: <reason>", and carry on without waiting. If something failed, do the work that does not depend on it.

WHAT I APPROVE TONIGHT
- Commits and pushes to phase-1-overnight and to the task branches below.
- Installing the Phase 1 packages in the approved plan, under the 14-day rule. bokeh and curl-cffi may differ from the plan if they pass that rule. Editing web/.npmrc for the cutoff date is approved.
- Reading the old database on localhost:5432 with pg_dump and psql, always with PGOPTIONS='-c default_transaction_read_only=on'.
- Restoring into, migrating and writing to Fathom's own local development database on localhost:5433, and creating fathom_test_a and fathom_test_b there. This is a development database on this Mac, not production.
- Free downloads from yfinance, Wikipedia and State Street, at a polite rate.
- Editing CLAUDE.md and .claude/skills/explanation-writer/SKILL.md, only for the naming rule below.

HARD LIMITS
- Do not commit to, merge into or push main.
- Never write to the old database or change anything in /Users/rushil/agentic-finance-platform.
- Never delete a Docker volume, a database, a dump file or a worktree. Never force-push or rewrite history.
- No paid APIs, no Bedrock, no new accounts, no keys, no reading .env, no new Docker images.
- Do not run make nightly-install or touch ~/Library/LaunchAgents.
- Do not add packages outside the plan. Do not weaken, skip or delete a test to make it pass.
- Never fill in missing data or invent a number. Report it as missing.
- If a command is blocked, do not retry it in another form. Repeated blocks pause the whole run. Record it and move to work that does not need it.

HOW TO WORK
- You are the coordinator. Use subagents for implementation, long reading and reviews, so your own context stays small. At most 3 working at once, including you.
- Only you change migrations, pyproject.toml, uv.lock, tests/conftest.py, STATUS.md, CLAUDE.md and the report.
- Per step: failing test first where it is a fix or new logic, then code, make test, make lint, then the code-reviewer agent. Fix real findings, re-review once, and record whatever remains. Then commit, push and write the explainer.
- If a step fails after 3 genuinely different attempts, revert only your own uncommitted changes for it, record the exact error, and continue with work that does not depend on it.
- Parallel worktrees: create each from the current branch tip, for example: git worktree add .claude/worktrees/backtester -b backtester phase-1-overnight. Tell each subagent its absolute path, its allowed folders and its own DATABASE_URL_TEST. In worktrees use git -C <path> commit so the note hook works. Never run make up or docker compose from a worktree: it would remount the running stack.
- A subagent that needs a file outside its folders, a schema change or a new package stops and reports to you.

EXPLANATION NAMES
Within each phase, explainers are numbered 01, 02, 03 with no gaps and no "P" names. Use these for Phase 1: 01-database-guard, 02-commit-notes, 03-number-checker, 04-packages, 05-database-tables, 06-price-restore, 07-time-zones, 08-backtester, 09-price-pipeline, 10-catch-up, 11-nightly-job. Files are named step-NN-name.md. Write them in plain language with examples, thorough enough for someone new to the project.

THE WORK, IN ORDER

A. Packages (plan step 1). Build on the November edits. Keep the 12 pins, move both cutoffs to the install date minus 14 days, re-lock, run every check from scratch including make up with /health ok.

B. Number checker. Merge origin/worktree-number-checker (tip 5e1f51c) with --no-ff --no-commit, run make test and make lint on the merged result, then commit. On a conflict, abort and record it.

C. Names. git mv the existing Phase 1 explainers to the names above, and fix titles and links. Add README.md indexes to phase-0/ and phase-1/: each step in order, one plain line on what and why, its plan step ID and its commits. In phase-0, say step 01 covers steps 1 and 2. Add the naming rule to CLAUDE.md and the explanation-writer skill. In STATUS.md, record the number checker and its three Phase 3 requirements: tie values to the right metric; one entry point runs validate_claims before the prose scan; reports use digits, not number words. Add the Phase 6 Known issue about allowing the managed production database host in the guard.

D. Database tables (plan step 2). Also create fathom_test_a and fathom_test_b, and widen the conftest guard as approved.

E. In parallel once D is pushed:
   - You: restore (step 3), then time zones (step 4).
     Restore: follow the plan exactly, including the compare.sql check on both sides. The results must be identical. If not, stop this track and report the exact tickers.
     Time zones: show per-column evidence from the old code first. Take a pg_dump backup of fathom into data/dumps/ before migrating. If any column lacks evidence, do not migrate, record it, and do not start F's price pipeline or G.
   - Subagent "backtester" with fathom_test_b: plan steps 5b, 6b and 7b, including the zero-trade fix and decision note 0009.

F. Once time zones are pushed: subagent "price-pipeline" with fathom_test_a: plan steps 5a, 6a and 7a, including the safety switch for live tests. The market calendar part may start as soon as D is pushed. Do not run live tests.
   Merge price-pipeline first. Then merge phase-1-overnight into backtester, run the full suite, and merge it. Always --no-ff, and only when make test and make lint pass.

G. Catch-up (plan step 8). Back up fathom first. Run ingest to the last completed session, then check-actions, then a fresh universe snapshot, and backfill new members from 2010. Back off if Yahoo limits requests. If yfinance 1.5.1 is broken, do not upgrade it; record the error. List every failed ticker by name, and give 3 sample closes for me to check by hand.

H. Nightly job (plan step 9). Write and test the code, the make targets and the plist. Do not install it.

I. Phase 1 gate (plan step 11). Write the gate and run make gate PHASE=1. Report each condition as PASS, FAIL or NOT CHECKED with evidence. "The nightly job ran by itself" stays NOT CHECKED. Do not record the phase as passed.

J. Only if A to I are finished or blocked: write plans/phase-2-data-sources-proposal.md, a proposal only. Cover SEC EDGAR, Finnhub, Alpaca, the as-of query rules, the parallel split, and the accounts and keys I must create. Add RAG over SEC filing text as a separate option with its cost and work, clearly marked as not yet approved. Write no Phase 2 code.

USAGE LIMITS
Commit and push after every finished piece, so a pause loses nothing. If a usage limit stops you, continue from the report file when the session resumes. If a subagent was cut off, inspect its worktree and continue from what is there.

FINAL REPORT
When everything is done or blocked, finish docs/overnight/2026-12-28-report.md, update STATUS.md, commit and push, and print the full report here. Write it for someone who has just woken up, in plain language:
1. The result in three sentences.
2. A table of A to J: done, partly done, blocked or not started, with commits.
3. What Fathom can do now that it could not do yesterday.
4. Evidence: test counts, row counts, old versus new database comparison, latest price date, failed tickers, gate table.
5. Problems, and every decision you made without me, with the reason.
6. What is left, in order.
7. What you need from me.
8. Anything you are unsure about or could not verify.
Also show git log --oneline for the branch, git status, git worktree list and make ps. Then stop.
