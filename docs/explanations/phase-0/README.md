# Phase 0: what was built, in order

Phase 0 built an empty but working project: rules, a running stack, tests and CI. No stock data yet.

Read these in order. "Plan step" is the step's number in the Phase 0 build. Notes on every commit
are in [commit-log.md](commit-log.md).

| Explainer | What and why, in one line | Plan step | Commits |
| --- | --- | --- | --- |
| [01 Claude Code setup](step-01-claude-code-setup.md) | Rules, permissions and a commit-note hook, so every AI session starts from the same limits. **Covers plan steps 1 and 2.** | 1 and 2 | `79d788b`, `9db2fd7` |
| [03 Health check](step-03-health-check.md) | The first running code: one page that says whether Postgres and Redis really answer. | 3 | `a8f660e` |
| [04 Web app](step-04-web-app.md) | An empty React page that talks to the API, and the rule that no package is younger than 14 days. | 4 | `b8655b2` |
| [05 Compose and gate](step-05-compose-and-gate.md) | One command starts all four services, and a test proves the whole stack works. | 5 | `b2cdaa9`, `6578dd5`, `4aa17d5` |
| [06 CI](step-06-ci.md) | GitHub re-runs every check on its own machine, so "works on my laptop" is never the evidence. | 6 | `4c3aa31` |
| [Phase 0 summary](phase-0-summary.md) | How the pieces fit, what the gate proved and what it didn't. | 7 | `1145998` |

There is no explainer 02: step 01 covers both plan step 1 (the working agreement) and plan step 2
(the `.claude/` folder), because neither makes sense without the other. The file names in this phase
stay as they were first published.
