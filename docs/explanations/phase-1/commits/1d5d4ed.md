# 1d5d4ed — Phase 1 step 11 (part): which S&P 500 members have no price for a trading day
2026-12-28 · 3 files changed, 91 insertions(+)
Added data_pipeline.freshness.stale_members: the S&P 500 members with no price on a given trading day,
each with its latest stored date.
Why: the Phase 1 gate and the nightly job both have to answer "is every member up to date?".
Non-obvious: the day comes from the market calendar, not from the data, so a database that stopped
updating can't look fresh. No stored member list is an error, not a pass.
