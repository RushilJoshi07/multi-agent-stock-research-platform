# be767de — Phase 1 step 4: timestamps become exact instants, old values read as New York time
2026-12-28 · 8 files changed, 336 insertions(+), 10 deletions(-)
Migration 0002 converts all six timestamp columns to timestamptz, reading the old values as New York
time, and the models now make every datetime column time-zone aware.
Why: on Fathom's UTC server the same code would have stored a different meaning in the same column.
Non-obvious: the old code did write UTC; the old server converted it silently. Evidence per column,
including file times on disk, is in step-07.
