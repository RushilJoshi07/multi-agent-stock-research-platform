# 4bc2efe — Phase 1 step 7a: no path stores a bar from an unfinished session (old project 49cc803)
2026-12-28 · 10 files changed, 183 insertions(+), 33 deletions(-)
Ingest, refetch and check-actions now stop at the last completed session, and any later day Yahoo
sends anyway is dropped. Why: raw prices are never overwritten, so a "close" stored at 14:00 would
have stayed wrong for good. Non-obvious: check-actions needed it too. yfinance's `Ticker.actions`
always asks up to this moment, so it was replaced by a history request with an end date.
