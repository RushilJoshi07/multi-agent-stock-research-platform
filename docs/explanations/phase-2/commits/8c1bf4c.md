# 8c1bf4c — Phase 2 step 5: explainer for the Alpaca client
2026-12-29
Explains quotes, positions and the one module that can send a paper order, which nothing calls yet.
Why: the order of its steps (store, ask, wait, store, send once) only makes sense with the danger in mind: a request
that times out can still arrive.
Non-obvious: whether Alpaca refuses a repeated order number isn't confirmed, and the explainer says so.
