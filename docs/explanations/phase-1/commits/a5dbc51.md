# a5dbc51 — Phase 1 step 5a: price pipeline, fetch, store, splits and dividends (old project 49cc803)
2026-12-28 · 25 files changed, 1719 insertions(+)
Imported the download, storage and split/dividend code, with 7 offline tests and 1 live one.
Why it isn't a plain copy: yfinance hides errors by default and returns an empty table, so the old
pipeline logged a network failure as "success, 0 rows" and never retried it.
Non-obvious: yfinance also writes 0 for a missing volume, so a zero volume is treated as missing.
