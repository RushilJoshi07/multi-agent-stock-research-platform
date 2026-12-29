# bbdfab8 — Phase 1 step 9: correct recent prices, mark stopped stocks, refresh the S&P 500 list weekly
2026-12-29 · 26 files changed, 1733 insertions(+), 74 deletions(-)
The nightly job downloads the last five sessions again and corrects them, refuses impossible prices, skips
stocks marked as stopped, and refreshes the S&P 500 list when it is six days old. Migration 0003.
Why: a price stored on the evening of its own day is a first draft, and Yahoo answers for a dead stock
with its last quote.
Non-obvious: if the oldest re-downloaded day has a new adjusted close, the whole adjusted history is
rewritten. Correcting five days alone would leave a price step that never happened.
