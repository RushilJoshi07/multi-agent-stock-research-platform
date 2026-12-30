# 6a3babb — Phase 1 step 7a (part): live tests run only with FATHOM_ALLOW_LIVE=1, and opening the network needs the live marker
2026-12-28 · 3 files changed, 117 insertions(+)
Added the safety switch in tests/conftest.py: live tests skip unless FATHOM_ALLOW_LIVE=1, and a test
that opens the network fails unless it is also marked live.
Why: the first live test arrives with the price pipeline, and the allowed command `uv run pytest`
would otherwise have been able to run it.
Non-obvious: the switch tests run pytest inside pytest on a throwaway file with the real hooks.
