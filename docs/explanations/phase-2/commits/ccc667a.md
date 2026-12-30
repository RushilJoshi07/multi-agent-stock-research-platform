# ccc667a — Phase 2 step 5: ask how a paper order stands, and say so when Alpaca doesn't have it
2026-12-30
`make paper-order-status` asks Alpaca about one order and adds a row if something changed. An expected 404 is no longer
called "unavailable", and is stored as "empty".
Why now: the first paper order was stored as pending_new, and nothing could record how it ended.
Non-obvious: the reading half of `orders.py` moved to `order_status.py`, whose client refuses to send. `PaperOrders` inherits
from it, never the other way round, so agent code still can't reach the part that sends.
