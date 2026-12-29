# 9ddbda1 — Phase 2 step 5: no second order while the first may still arrive, and other review findings
2026-12-29 · 10 files changed, 711 insertions(+), 223 deletions(-)
Every try to send an order is stored before it leaves. For ten minutes after one, a repeated run only asks.
Why: the review showed that a slow first request plus a quick retry could buy twice.
Non-obvious: a refused second try proves nothing, because the first may have arrived late and used up the
cash. After the ten minutes, only Alpaca can stop a repeated number, and that isn't confirmed.
Also: decision ids are random UUIDs, an order this database never sent is never adopted, positions expire,
and tests search `src/` for ways around the orders module.
