# Parked ideas

Ideas that come up mid-build wait here until v1 passes its gate. One line each, with the date.

- 2026-10-15 · Reddit sentiment as a fourth news source. Optional experiment after v1; ships
  only if the track record shows it improves the calls. (From `docs/plan.md`.)
- 2026-10-22 · Extend `scripts/check_dependency_age.py` to read `.github/workflows/*.yml` and
  check that each pinned action SHA is its tag's commit and released on or before the cutoff.
  Action pins are checked by hand until then.
- 2026-12-29 · The old project's stock screener (`src/data_pipeline/screener.py`, 6 tests) and its
  agent tools (`src/mcp_tools/`) were not imported in Phase 1. Look at them again for the agent
  tools in Phase 3 and for Discover. Old repo, commit `49cc803`.
