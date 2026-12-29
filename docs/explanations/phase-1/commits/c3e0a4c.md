# c3e0a4c — Lookahead check: short histories and replaced futures; block CDL_INSIDE
2026-12-28 · 4 files changed, 129 insertions(+), 48 deletions(-)
The lookahead check now also tries very short histories, and histories whose later days are replaced.
Why: an indicator that fills its early days from later ones was finished before the shortest cut.
Non-obvious: replacing days is stronger than removing them. CDL_INSIDE compares its first day with the
last one, and removing days changed that answer only by luck. It is now the fifth blocked indicator.
