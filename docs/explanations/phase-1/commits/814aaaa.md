# 814aaaa — Phase 1 step 7a (part): market calendar, last completed session
2026-12-28 · 2 files changed, 203 insertions(+)
Added `last_completed_session(now)` and `is_session(day)` on top of exchange-calendars' XNYS data.
Why: a bar fetched before the close is only part of a day, so ingest, the nightly job and the gate
need one shared answer to "which day is final". The 2-hour wait after the close is an assumption.
Non-obvious: the loaded calendar ends about a year after the process starts, and a later `now`
would quietly get its last session, so any day outside the loaded range raises instead.
