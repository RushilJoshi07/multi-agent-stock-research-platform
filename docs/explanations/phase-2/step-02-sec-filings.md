# Phase 2 · Step 2: Figures from company reports (SEC)

Plan step 3 of [the Phase 2 proposal](../../../plans/phase-2-data-sources-proposal.md). Builds on
[the shared base](step-01-shared-base.md).

## 1. What this does

Every company on the US stock market sends its reports to the SEC, a government office. The SEC publishes them, free,
together with a file of all the figures in them. This step downloads that file for a company and stores eleven figures:
revenue, profits, earnings per share, cash, equity and debt. It also calculates three margins.

Each stored figure knows **which report it came from**, **when that report became public**, and **the link to check it**.

| File | Its job |
| --- | --- |
| `companies.py` | From a ticker to the SEC's company number |
| `filings.py` | The list of reports and the moment each became public |
| `labels.py` | Which of the SEC's labels we accept for each figure |
| `figures.py` | Read the figures of one report |
| `margins.py` | Calculate margins |
| `fetch.py`, `cli.py` | Download and store, by command |
| `read.py` | Give the figures to the rest of the program |

## 2. The code, explained

### When was it public?

A quarter that ends on 30 November isn't known on 30 November. Oracle's report about it came on 15 December. A backtest
that uses the figure on 1 December cheats. So every figure counts from the moment the SEC accepted the report.

For very old reports, only the day is known. Those count from the **end** of that day: a few hours late, never early.

### Which label is the right one? (`labels.py`)

Companies tag each figure with a label, and the labels are a trap. Some examples from real reports:

- One label that sounds like "debt" was, for one company, a single loan of 10 billion out of 135 billion.
- Oracle's proxy statement gives another "net income" than its annual report, because it measures something else.
- A company that rents things out may have a label for revenue *without* the rent.

So there is a fixed list of accepted labels, in a fixed order, and rules that compare them. If "revenue" is smaller than
a part of it, something is wrong. Then the figure is **left out, with the reason**. No guess, and no quiet switch to the
next label.

### Two versions of the same figure

Companies sometimes correct older figures in a later report. Both versions are stored. A question about March gets the
version known in March. That is also why nothing is ever overwritten.

### "Latest" means the latest report (`read.py`)

The first version answered "Oracle's latest gross profit" with a figure from **2018**. Oracle simply stopped giving that
figure. The answer was a real number, with a real source, and badly wrong.

Now the question is: what does the *newest report* say? If it doesn't give the figure, the answer is "missing", with the
reason. The last known value is given separately, together with its own date.

### Notes travel with the number

Some figures are right and still mislead. Sandisk's earnings per share were reported before each share was split into
eight. Compared with today's price, they look eight times too good. We don't recalculate, because then the figure
would no longer match the report. Instead the figure carries a note: "since the filing: 8-for-1 split".

## 3. Decisions and rejected alternatives

- **Fixed labels, no AI to choose them.** An AI would be right most of the time, and nobody could say when it isn't.
- **Leave out rather than guess.** Total debt is missing in the newest report of all seven companies we looked at. Some
  give only parts of it. Adding the parts ourselves was rejected: they can overlap, and the sum would be in no report.
- **Margins only within one report.** Profit from one report divided by revenue from another could mix an old and a
  corrected figure.
- **Quarter and "year so far" are separate.** A report gives both, ending on the same day. Mixing them up would make a
  company look two or three times as big.
- **A doubt gets its own row.** If one of our rules turns out wrong, the correction is a new row, and the history of
  what we believed stays.

## 4. Concepts introduced

- **10-K and 10-Q.** The yearly and the quarterly report.
- **XBRL.** The system of labels that makes the figures readable for a program.
- **Restatement.** A company corrects a figure it gave before.
- **Margin.** Profit as a part of revenue. 7,430 of 22,089 is 33.6%.

## 5. Verification

- The five test companies were fetched for real on 2026-12-29. Oracle's newest report, for the quarter to 30 November
  2026, gives revenue of $22,089 million, operating profit of $7,430 million and net income of $4,958 million. To check
  by eye: [the report on sec.gov](https://www.sec.gov/Archives/edgar/data/1341439/000119312526497485/0001193125-26-497485-index.html).
- Asked "as of 1 December 2026", the program gives Oracle's August quarter (19,345 million). The November report
  came out on 15 December.
- 1,163 tests passed on this branch. The tests use real answers from the SEC, shortened.
- Rules were broken on purpose, 16 in the last round. The tests caught 15, and a new test catches the last.
- Two code reviews. The first found the Oracle figure from 2018. The second found that a doubt could hide a good figure.
- All 503 members of the S&P 500 were then fetched in about 8 minutes: about 1,000 requests, and no failure.

**How many of the 503 have each figure in their newest report** (2026-12-29):

| Figure | Companies | Figure | Companies |
| --- | --- | --- | --- |
| Revenue | 460 | Cash | 395 |
| Earnings per share (diluted) | 454 | Operating profit | 359 |
| Earnings per share (basic) | 451 | Long-term debt | 240 |
| Equity | 440 | Short-term debt | 214 |
| Net income | 437 | Gross profit | 181 |
| | | Total debt | 54 |

For 32 companies, many of them utilities and real estate companies, the SEC has no figures from the newest report yet. That
alone keeps every figure below 472. We looked for those report numbers in the SEC's raw answers, and they aren't there.

**Known gaps:**

- JPMorgan has no gross profit, operating profit, cash or debt under the accepted labels. Banks report differently.
- **Total debt is known for only 54 of 503 companies.** 251 more give it only in parts. An agent can't compare debt across
  companies with this.
- **A company that gets a new SEC number loses its past.** Exxon Mobil, BlackRock and Sysco are now listed
  under a new company. Exxon has 2 reports here, BlackRock 9 and Sysco none. Their older reports are most likely under the
  old number (not looked up yet). Somebody has to find it and write it down, with a source, as was done for Skydance.
- Oracle's gross profit for 2015 to 2018 is probably only a part of the company. It is stored as the SEC gives it.
- A company with *some* rent and no label for the total isn't caught.
- Skydance's two reports from before its merger are all zeros, from an empty company. They carry a note.

## 6. Interview defense

**Why not use a paid service with clean figures?** It costs money, and it hides the choices. Here you can follow every
number to the page it is on.

**Your figures have many gaps. Isn't that a weakness? (hard)** It would be if they were hidden. An AI that gets "missing,
because the report gives it only in parts" can say so. An AI that gets a wrong number will build an argument on it.

## 7. What comes next

News, which has a different problem: "no news" and "no answer" look the same.
