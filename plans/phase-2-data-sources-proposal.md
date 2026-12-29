# Phase 2 proposal: new data sources

**Status: a proposal. Nothing here is approved, and no Phase 2 code exists.** Written 2026-12-29.
Goal, from `docs/plan.md`: reported financials (SEC EDGAR), news (Finnhub), and live quotes, paper orders
and positions (Alpaca), all readable "as of" a moment in time.

**Done when:** five test tickers return real data from every source with timestamps, and a test proves
that an "as of last month" query leaves out newer rows.

"Checked" means I found it in a web search tonight (links at the end). "From memory" means I didn't, and
step 0 must confirm it with one real response.

## 1. Decisions needed from you first

1. **Close Phase 1:** merge the branch, and settle the open points in the overnight report (stocks that
   stopped trading, refreshing the member list).
2. **Accounts and keys** (section 6).
3. **Test files in a public repo.** Our rule is to test against stored real answers. The GitHub repo is
   public, so real Finnhub headlines or Alpaca quotes in it would republish their data, and I haven't
   read their terms. SEC data is public. *My recommendation:* commit real SEC answers. For the other two,
   commit files with the real structure and made-up text and numbers, and keep the real ones on your Mac.
   Or make the repo private, as the plan first said.
4. **Which five test tickers.** *Suggestion:* ORCL (the plan's own example), JPM (a bank, which reports
   no gross margin), SNDK (recent split), VYLR (listed since October, so little history), and SKYD (ticker
   changed in October). The awkward ones are chosen on purpose.
5. **RAG over filings:** yes, later or no (section 7). *My recommendation:* later.

## 2. The as-of rules (written and merged first)

Every client and every agent tool depends on these, so they come before any parallel work.

**The rule:** a decision at time T may see a row only if the row was public at T **and** Fathom had it at T.

| Column | Meaning | Example |
| --- | --- | --- |
| `available_at` | When the world could know it | The time a filing was accepted, or an article was published |
| `fetched_at` | When Fathom stored it | Tonight at 19:04 |

- **Live decisions** require both to be at or before T.
- **Backtests** on data downloaded later can use only `available_at`. Their results must say so, because
  the source may have changed the row since. This is a separate function, never an optional setting, so
  nobody weakens a live query by accident.
- **Never the period end.** A quarter that ends on 30 September may be filed in November. Using
  September would show a backtest the future.
- **Never overwrite.** If a company restates its 2025 revenue, that is a new row with its own time. A
  question about last month still gets last month's number, as long as Fathom had stored it by then.
- **T is always required.** No default, and it must carry a time zone.
- **One place for the filter.** `src/data_sources/as_of.py` builds the queries. Agent tools get a reader
  already bound to T, so they can't ask for later data.
- **Prices need a rule too.** `price_bars` has a date and no `available_at`. A day becomes visible two
  hours after its close, using the calendar from Phase 1. Adjusted prices are rewritten after every
  dividend, so the *level* on an old date isn't what people saw then. Returns are still right.
- **Prices are an exception to "both times" and "never overwrite".** Rewriting a price also replaces its
  `fetched_at`, so `price_bars` can't prove what Fathom had at T. *Proposal:* price queries use only
  `available_at`, and the decision log stores the exact prices a decision used. *Alternative:* keep every
  version of every price, which is exact but multiplies two million rows. **This needs your decision.**

**Tests that must be able to fail:** plant one row a second before T and one a second after; plant a
restatement; plant a filing for an old quarter filed after T. Then remove the filter and see them fail.

## 3. The three clients

All three share one small helper for pacing, caching, retries and "source unavailable", so that is written
once. Caching means the same question within a set time is answered from the stored copy.

### SEC EDGAR (financials)

- **Access:** free, no key. At most 10 requests a second per user, and every request must identify itself
  (checked). *Proposal:* 5 a second, with `SEC_EDGAR_USER_AGENT` from `.env`. It contains your email, which
  the SEC asks for. The client refuses to start without it.
- **What:** one request per company returns all its reported figures (checked). Fields: revenue, gross and
  operating profit, net income, EPS, debt, equity, cash.
- **Hard part:** companies use different labels for the same thing, and some have no such figure. Each
  figure gets an ordered list of accepted labels. No match is stored as missing, never estimated.
- **Margins are calculated by our code** and store which two rows they came from, so the number checker
  can trace them.
- **Time:** the figures carry a filing *date*; the exact time is in a second list (from memory). If the
  time is missing, count the filing as visible from the end of that day.
- **Ticker changes:** store the SEC's company number, which survives them. PSKY to SKYD is the test.

### Finnhub (news)

- **Access:** free key. About 60 calls a minute and one year of company news (checked). Free for personal,
  non-commercial use, according to our plan and third-party pages. I didn't read the terms themselves.
- **Store:** headline, summary, source, link, publish time, fetch time and Finnhub's article id. The same
  article for two stocks is one article with two links.
- **Gaps:** "no news" and "Finnhub didn't answer" are stored as different things. Before one year ago the
  answer is "not covered", not "no news".
- **News text is untrusted.** A headline can contain "ignore your instructions". Phase 2 stores it as plain
  data; Phase 3 must pass it to agents marked as quoted text.

### Alpaca (quotes, paper orders, positions)

- **Access:** free paper account. 200 requests a minute each for trading and for data. Free quotes come from
  one exchange, IEX (checked), so they can differ from the full market. Each quote is labelled "IEX".
- **Two separate modules.** `quotes` can only read. `orders` can place paper orders. A test fails if any agent
  code imports `orders` (Sacred Gate 3). In Phase 2 only a test calls it.
- **Paper only, enforced twice:** refuse to start unless `ALPACA_PAPER=true`, and accept only the paper
  address. A live key must fail.
- **No double orders:** each order carries our own id, so a retry after a timeout can't buy twice.
- **Quotes are stored before use**, with their fetch time, so every number shown can be traced.
- **Package:** call the web API with `httpx`, now a test-only package, and don't add Alpaca's own. We need
  about six endpoints. *Alternative:* `alpaca-py`, less code but more packages under the 14-day rule.

## 4. Order of work

| Step | What | Where |
| --- | --- | --- |
| 0 | Keys in `.env`; one real call per source by hand, to confirm the facts from memory | you, then me |
| 1 | As-of rules, shared formats, the shared client helper | `main`, alone |
| 2 | One migration with all new tables | `main`, alone |
| 3 | EDGAR client | parallel |
| 4 | Finnhub client | parallel |
| 5 | Alpaca client | parallel |
| 6 | Merge one at a time; fetch the five tickers for real | `main`, alone |
| 7 | Phase 2 gate | `main`, alone |

**Proposed tables:** `companies` (ticker, SEC number, dates valid), `filings`, `financial_facts`,
`news_articles`, `news_article_tickers`, `quotes`, `paper_orders`, `position_snapshots`, `source_fetches` (every call and result).
`position_snapshots` holds the positions read from Alpaca.

**Time.** For scale: tonight's run took me about an hour from the packages (23:14) to a passing gate
(00:19), with two helpers and about 20 minutes of downloads. The backtester and the price pipeline each took
roughly 30 minutes, reviews included. Phase 2 has a similar shape, so I'd expect about an hour of my working
time for steps 1 to 7. Your reviews and approvals come on top, and will probably decide the pace.

## 5. The parallel split

Three worktrees, as the plan allows. No folder is shared:

| Worktree | Only these folders | Test database |
| --- | --- | --- |
| `edgar-client` | `src/data_sources/edgar/`, `tests/data_sources/edgar/` | `fathom_test` |
| `finnhub-client` | `src/data_sources/finnhub/`, `tests/data_sources/finnhub/` | `fathom_test_a` |
| `alpaca-client` | `src/data_sources/alpaca/`, `tests/data_sources/alpaca/` | `fathom_test_b` |

- Migrations, packages, `conftest.py` and the as-of file change only on `main`.
- If a client needs another column, it stops and asks. Phase 1 worked this way.
- While all three run, nobody runs tests in the main folder, because `fathom_test` is taken.
- **If you want less to review at once:** EDGAR first and alone. It is the hardest, and the as-of rules get
  their first real test there.

## 6. Accounts and keys you must create

I can't create these, and I never read `.env`.

| What | Where | Cost | Goes in `.env` as |
| --- | --- | --- | --- |
| Finnhub account and key | finnhub.io | Free | `FINNHUB_API_KEY` |
| Alpaca account, **paper keys only** | alpaca.markets | Free | `ALPACA_API_KEY_ID`, `ALPACA_API_SECRET_KEY` |
| SEC contact line, no account | nothing to sign up for | Free | `SEC_EDGAR_USER_AGENT`, a name and an email |

- Leave `ALPACA_PAPER=true` and `ALPACA_DATA_FEED=iex` as they are.
- Please read Finnhub's terms once, for "personal, non-commercial", before the app is shown publicly.
- LangSmith isn't needed until Phase 3.
- Phase 2 costs nothing: no AI calls and no paid plans.

## 7. Separate option, NOT approved: RAG over filing text

**What it is.** RAG means searching a pile of text for the passages that match a question, and giving only
those to the AI. Here: the written parts of annual and quarterly reports, such as "Risk Factors". Example:
"What does Oracle say about its debt?" returns three paragraphs with a link to the filing.

**What it adds.** The financial figures say *what* happened. The text says what management claims about *why*.
The plan has no source for that today.

**Cost** (rough, my own assumptions: 250,000 tokens per company per year, from one annual and three quarterly
reports, not measured):

| | Five test tickers | 503 companies, one year |
| --- | --- | --- |
| Text | 1.25 million tokens | about 126 million tokens |
| Turning text into searchable numbers, at $0.02 per million (checked; Amazon Titan V2) | about 3 cents | about $2.50 |
| Each later question | well under a cent for the search | the same |

The passages also make each AI call longer. Phase 3 has to measure that. This is a paid API, so it needs your
approval even at these prices.

**Work.** About as much as one of the clients in section 3, so roughly 30 minutes of my time, plus the
downloads and your check of the 30 test questions:
1. Download filings and cut out the right sections. This is the messy part, because layouts differ.
2. Split into passages. Each keeps its filing, section and `available_at`, so the as-of rules apply unchanged.
3. Search. This needs the `pgvector` extension, which our Postgres image doesn't include. So it means a new
   Docker image, your approval, and revisiting decision 0002.
4. About 30 questions with known answers, to measure whether the right passage is found.

**Risks:**
- The number checker compares numbers with stored values. A number quoted from text ("we expect $2 billion of
  costs") needs its own rule, or it weakens Sacred Gate 2.
- A badly found passage looks as convincing as a good one.

**Cheaper first step:** Postgres's built-in word search over the same text. No new image and no AI cost. It
finds the words you type, not the meaning. If it does well on the 30 questions, RAG isn't needed.

**Recommendation: not in Phase 2.** Decide after Phase 3 shows whether the fundamentals analyst is actually
missing this. If you want it sooner, start with the word search.

## 8. The Phase 2 gate

`make gate PHASE=2` would check:
1. Five tickers have real rows from each source, all with `available_at` and `fetched_at`. It reads stored
   rows, so the gate itself makes no calls.
2. "As of last month" returns no newer row, for every new table and for prices. Each check plants an older
   row, which must come back, and a newer one, which must not. Both functions are tested: live and backtest.
3. A source that is down gives "unavailable", not an empty result and not a crash.
4. No agent code can import the order module, and a live Alpaca address is refused.

By hand: compare three Oracle figures with the filing on sec.gov, and see one paper order on Alpaca's website.

## 9. Risks

| Risk | What we do |
| --- | --- |
| Company labels in EDGAR vary more than expected | Measure coverage on all 503 before Phase 3. Report the gaps |
| Free limits change | Limits are settings; the client slows down when it is refused |
| Free quotes from one exchange differ from the full market | Label them; use them only for paper trades |
| Finnhub has only one year of news | Start storing early. Say so in every report that looks further back |

## Sources

- SEC: [developer resources](https://www.sec.gov/developer),
  [accessing EDGAR data](https://www.sec.gov/os/accessing-edgar-data),
  [a guide to the company figures endpoint](https://dev.to/odeeb/the-sec-edgar-api-a-practical-guide-to-free-filing-data-in-python-15b)
- Finnhub: [pricing](https://finnhub.io/pricing),
  [third-party cost guide](https://apicostcalc.com/finnhub.html)
- Alpaca: [usage limits](https://alpaca.markets/support/usage-limit-api-calls),
  [market data](https://docs.alpaca.markets/us/docs/about-market-data-api),
  [rate limits, third-party list](https://apis.io/rate-limits/alpaca-markets/alpaca-markets-rate-limits/)
- Embedding price: [AWS blog on Titan V2](https://aws.amazon.com/blogs/machine-learning/get-started-with-amazon-titan-text-embeddings-v2-a-new-state-of-the-art-embeddings-model-on-amazon-bedrock/)

These were read as search summaries, not page by page.
