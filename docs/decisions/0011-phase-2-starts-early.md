# 0011: Phase 2 starts before the Phase 1 gate is recorded

Date: 2026-12-29 · Status: accepted by the user, once

## Decision
Work on Phase 2 (the data sources) may start although Phase 1 isn't recorded as passed. The rule in
`docs/plan.md` stays: normally a phase starts only after the gate before it.

## Why
The only open Phase 1 condition is waiting: the nightly job has to run by itself for one evening. Nothing
in Phase 2 depends on that.

## Limits
- All of it happens on the branch `phase-2-data-sources` and its task branches, in worktrees.
- It uses the database `fathom_phase2`, never `fathom`.
- Nothing from it goes into `phase-1-data-foundation` or `main` until the user says so.
- Shared formats go on `phase-2-data-sources`, where `.claude/rules/parallel-work.md` says `main`.

## Rejected
Waiting. It would have cost a day without making Phase 1 any safer.
