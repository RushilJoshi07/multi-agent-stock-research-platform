# Phase 2: what was built, in order

Phase 2 connects Fathom to company filings, news and live quotes, and makes sure a decision never sees
anything from after its own moment.

It started before the Phase 1 gate was recorded, as a one-time exception
([decision 0011](../../decisions/0011-phase-2-starts-early.md)). "Plan step" is the step in
[the proposal](../../../plans/phase-2-data-sources-proposal.md), section 4. Every commit also has a short
note in [commits/](commits/).

| Explainer | What and why, in one line | Plan step | Commits |
| --- | --- | --- | --- |
| [01 The shared base](step-01-shared-base.md) | The rules for "what was known when", the tables, and one careful way to ask a source. | 1, 2 | `63165d7`, `1c33cce`, `a3c01a3` |
| [02 Company reports](step-02-sec-filings.md) | Eleven figures from the SEC, each with its report and the moment it was public. | 3 | `93b7530`, `5855c73`, `5624e0f`, merge `c16a83b` |
| [03 News](step-03-news.md) | Headlines from Finnhub, and why "no news" and "no answer" are kept apart. | 4 | `e348181`, `6a3d988`, `d14ca03`, merge `e8f9753`, `1698e97` |
| [04 Alpaca](step-04-alpaca.md) | Quotes, positions, one careful way to send a practice order, and a way to ask how it ended. | 5 | `0635578`, `76a2737`, `9ddbda1`, `83e7dd7`, merge `826565b`, `ccc667a` |
| [05 Real answers and the gate](step-05-gate.md) | Five companies fetched for real, and the checks before Phase 3. | 6, 7 | `eb9146a` |
| [06 Fewer gaps](step-06-fewer-gaps.md) | Total debt that Fathom adds up, unusual labels read on the company's own page, earlier SEC numbers, and the command for the first paper order. | 3, 5 | `0dd5f28`, `add07fd` |
