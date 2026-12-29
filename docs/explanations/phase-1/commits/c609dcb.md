# c609dcb — Phase 1 step 4: migrations name their database and their mode
2026-12-29 · 7 files changed, 248 insertions(+), 8 deletions(-)
`make migrate` needs a database and a mode (rehearse or apply), and the real database twice.
Why: on 2026-12-28 a hand-written rehearsal changed the real database, because zsh turned `\t` in
"\timing" into a tab, `BEGIN` was lost and psql went on after the error.
Non-obvious: the mode has no default. `make` ignores words it doesn't know, so an optional REHEARSE=yes,
misspelt, would have run the migration for real. `nightly-install` now also refuses to run in a worktree.
