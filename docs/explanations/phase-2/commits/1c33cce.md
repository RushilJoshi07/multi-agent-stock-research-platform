# 1c33cce — Phase 2 step 1: a request path can't lead to another host
2026-12-29 · 3 files changed, 15 insertions(+), 2 deletions(-)
`SourceClient` refuses a path that doesn't begin with exactly one slash.
Why: address and path are joined as text. A path such as "@evil.example/x" would have sent the request, key
included, to another host. No caller did that; the review of the Alpaca client found that it was possible.
Non-obvious: the order table's text now says that Alpaca refusing a repeated order number is unconfirmed.
