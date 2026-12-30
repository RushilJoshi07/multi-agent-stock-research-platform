# be987cf — Correct what raw prices are: already adjusted by Yahoo for splits before the download
2026-12-28 · 4 files changed, 21 insertions(+), 6 deletions(-)
Corrected step-05, the PriceBar docstring and STATUS: raw prices are not always the price as traded.
Why: Yahoo has already adjusted them for every split before the download. Apple's stored raw close for
2014-06-06 is 23.06; it traded near 645.
Non-obvious: rows stored before a later split keep their old scale, so raw prices can jump there.
adj prices are rewritten and stay consistent.
