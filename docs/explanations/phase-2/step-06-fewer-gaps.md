# Phase 2 · Step 6: Fewer gaps in the company figures

Follows plan step 3 of [the Phase 2 proposal](../../../plans/phase-2-data-sources-proposal.md): it closes gaps that
[the SEC step](step-02-sec-filings.md) left open. It also adds the command for the first paper order, for
[the Alpaca step](step-04-alpaca.md).

## 1. What this does, and what it doesn't

Fathom reads company figures from the reports at the SEC, the US office that collects them. Many figures were missing,
although the report had them. Three causes, three answers, and a fourth for figures that really are missing:

| Cause | Answer | File |
| --- | --- | --- |
| A report gives debt in two parts and no total | Code adds the two up, and says so | `debt.py` |
| A company uses an unusual label for a usual line | A list of companies whose own page was read | `company_labels.py` |
| A company has a new number at the SEC | The older reports are read under the earlier number | `companies.py` |
| An old report lacks a figure, and nothing said so | It is marked as missing | `figures.py`, `fetch.py` |

It doesn't guess. Where the meaning isn't certain, the figure stays missing, with the reason.

## 2. The code, explained

### Total debt (`debt.py`)

Oracle's report for 30 November 2026 says: 9,924 million is due within a year, and 124,927 million later. It gives no
total. Fathom now stores 134,851 million, in a table of its own (`debt_totals`), with the ids of the two rows it came from.
Whoever reads it gets the label **"calculated by Fathom"**, the two parts, and the link to the report.

**A total that the company reports always wins**, even if it is in an older report and the parts are in a newer one.

The danger is a sum that looks like the total and is too low. So there is no sum if:

| Rule | A real case |
| --- | --- |
| a part is missing, doubtful, or in another currency | IDEXX: a credit line of 474 million is due soon too |
| the report gives a larger figure for long-term debt than both parts together | Snap-on: 1,205 million, and the parts are 905 |
| the first part covers only long-term debt, and the two differ from the reported long-term debt | Tapestry: 1,960 million, and the parts are 2,597 |
| the report shows a loan that the parts may lack | Coca-Cola: "loans and notes payable"; Prudential; Delta's fuel cards |

How were these rules found? For every company in the S&P 500 whose newest report has both parts and no total, the parts were
compared with the debt lines on its own balance sheet. ADP has a loan under a label that only ADP uses, so it is named in the
code. A code review then found more ways to miss a loan, such as a credit line beside "long-term notes". Those rules came later
and only refuse more.

**Reported and calculated stay apart.** `latest_figure(..., DEBT)` still gives only what the company said.
`latest_total_debt` also gives the sum. If one function did both, code that wants the company's own number could get ours
without noticing.

**What if one part turns out to be wrong later?** The stored sum stays, because nothing is ever deleted. But when it is
read, both parts are looked up again. If one has no accepted value any more, the total is shown as missing. If there is only a
doubt from a later report under another label, the total is shown with that doubt as a note.

### Labels for some companies only (`company_labels.py`)

Companies attach a label to every figure. One label means "cash, *including* cash that is locked up". For most companies
that is too much. But Procter & Gamble uses it for the plain line "Cash and cash equivalents", because it has nothing locked up.

The label alone doesn't show the difference. The page does. So each entry in the list has the company, the label, the words on
its line, and the report they were read in. Three limits keep an entry from becoming wrong unnoticed:

1. It counts only from the report that was read, never for older ones.
2. Only for that report's own last day. The same label also appears for older days, when something may have been locked up.
3. If a later report shows an amount that the label would swallow, the figure becomes doubtful by itself.

### Net income, proved by arithmetic

One label means "profit for the common shares". If a company also pays preferred shares, that is less than net income.
A report often gives enough to check: all profit, minus the share of other owners. If the result is *exactly* the same,
nothing else was taken off, and it is net income. Caterpillar and Ford pass. Occidental, Truist and Simon Property don't.

This rule works for every company and every year, because each report proves it for itself.

### Earlier numbers (`companies.py`)

The SEC identifies a company by a number. When Exxon Mobil put a new company on top in July 2026, the new one got a new
number, and seemed to have no past. The SEC doesn't link the two. The new company's first filing does, in words.

| Company | Number now | Earlier number | Change |
| --- | --- | --- | --- |
| Exxon Mobil | 0002115436 | 0000034088 | [1 July 2026](https://www.sec.gov/Archives/edgar/data/2115436/000119312526291990/d71068d8k12b.htm) |
| BlackRock | 0002012383 | 0001364742 | [1 October 2024](https://www.sec.gov/Archives/edgar/data/2012383/000119312524229601/d856271d8k12b.htm) |
| Sysco | 0002134688 | 0000096021 | [15 December 2026](https://www.sec.gov/Archives/edgar/data/2134688/000110465926137625/tm2631345d27_8k12b.htm) |

Under the earlier number, only reports filed **before the change** count. The old company still exists and can go on filing,
for example for the owners of its bonds. Those reports aren't about the company on the stock market.

If the earlier number gives no answer, or "not found", nothing is stored for the company at all. Half a history would look like a young company.

### Old reports say what they lack (`last_day` in `figures.py`)

If a report doesn't give its revenue, Fathom stores a row that says "missing". An absent row would mean something else: that
nobody asked. A backtest can't tell the two apart, and could take a company with a gap for a company without data.

To write that row, the program has to know which period the report is about. The SEC's list says so, but Fathom reads only its
newest part. For the older reports the program didn't know, and wrote nothing.

The report itself shows it. Every amount in it has a date. The last day that many of them share is the end of the period. "Many"
means at least half as many labels as on the busiest day. Why not simply the busiest? Because last year's figures are printed
too, and sometimes there are more of them. Why not simply the latest? Because a report also mentions things that happened after
the period.

Is the rule right? For 17,710 reports the SEC's list gives a date too, and the rule agrees for 17,705. For another 16 reports the
list gives the day of filing. No report can be written on the last day of its period, so that date isn't used, and the rule
decides. Any other date in the list is believed.

Sometimes the rule isn't sure: the figures Fathom reads all end on other days, or the day is more than a year before the filing.
Then nothing is marked, and the run says so. That is the case for 4 of about 30,700 reports.

### The first paper order (`scripts/first_paper_order.py`)

```
make first-paper-order
```

**Only a person runs this.** The user ran it on 2026-12-30; [step 4](step-04-alpaca.md) has the results. It asks for "yes", and doesn't accept text piped in from another program. It then sends one practice order that
should never be filled: 1 Oracle share at no more than $50. It shows the order as stored, sends the same order number
again to see whether Alpaca refuses it, and asks for a number that doesn't exist. These are the open questions from
[step 4](step-04-alpaca.md). The script is outside `src/`, so no agent code can reach it.

## 3. Decisions and rejected alternatives

- **Add up only if nothing in the report speaks against it, not always.** Always adding would cover a few more companies, and for Snap-on the debt would be
  300 million too low, with nothing to show it.
- **A list of companies, not a wider list of labels.** Accepting the cash label for everybody would fill more gaps at once. But
  the label can mean something else: at WEC Energy it gives 131 million, and WEC's cash is 59 million.
- **An entry isn't used for older reports.** That would fill more history, but nobody has read those pages.
- **No AI chooses labels while Fathom runs.** Claude Code read the pages once, while this was written. The list is fixed code, with
  a link for every entry, so a person can check it. **The user hasn't checked the entries yet.**
- **Refused after reading:** equity of CSX, Hasbro and WEC (a part belongs to other owners), equity of Viatris (it paid other
  owners), cash of General Electric, Wabtec, Copart and Trane (restricted cash inside), cash of banks and insurers.
- **Operating profit: nothing was added.** Where it is missing, the company prints no such line. Calculating it would
  be our own definition.

## 4. Concepts introduced

- **Current and non-current debt.** Due within a year, and later.
- **Noncontrolling interest.** The part of a subsidiary that belongs to somebody else.
- **Restricted cash.** Money the company has but can't freely use.
- **Preferred shares.** Shares that are paid before the common ones.
- **Successor issuer.** The new company that takes over the stock market listing of an old one.

## 5. Verification

All 503 companies were fetched again on 2026-12-30: 503 stored, 0 failed. How many have each figure in their newest report:

| Figure | Before | After | What changed |
| --- | --- | --- | --- |
| Net income | 437 | **463** | labels, the arithmetic rule, Sysco |
| Equity | 440 | **455** | labels, Sysco |
| Cash | 395 | **422** | labels, Sysco |
| Total debt, reported | 54 | 54 | |
| Total debt, reported or calculated | 54 | **172** | 118 calculated |
| Revenue | 460 | 461 | Sysco |
| Operating profit | 359 | 360 | Sysco |
| Gross profit | 181 | 182 | Sysco |
| Earnings per share, basic | 451 | 452 | Sysco |
| Earnings per share, diluted | 454 | 455 | Sysco |
| Debt due later | 240 | 240 | |
| Debt due within a year | 214 | **210** | four values turned out to be only a part |

- **Four values were taken back**: IDEXX, Cadence, NXP and Parker-Hannifin. Each had been shown as the debt due within a year, and
  the same report shows another loan beside it, or a larger one. Across all years, 402 stored values are now doubtful for this reason.
- The remaining gaps include about 32 companies whose newest report has no figures at the SEC's data service yet.
- Reports under the earlier numbers: Exxon 69 (from 2009), BlackRock 61 (from 2009), Sysco 70 (from 2009).
- `debt_totals` holds 14,483 sums, for 294 companies.
- After the old reports were marked, all 503 were fetched once more: 0 failed, 44,492 rows that say "missing" were added, 1,879 of
  them for revenue, and no figure changed.
- 780 tests of the data sources pass. `make gate PHASE=2`: 15 of 15.
- Four rounds of code review. The first found ten problems, among them sums that could be too low, and the second six more. The
  third found seven in the later changes: one odd old report could have made a whole company fail to store. The fourth found ways to
  pick a wrong period; no stored report had them, and now nothing is marked in such a case. Each
  code problem got a test that failed first.

**What this doesn't prove:**

- Why an older figure is missing. BlackRock's revenue before 2016 is marked as missing, but its report for 2013 does give one:
  10,180 million, under a label that Fathom doesn't accept ("RevenuesExcludingInterestAndDividends"). "Missing" means that
  Fathom has no value it trusts, not that the company kept quiet.
- The balance sheets were compared for the **newest** report of each company. The older sums follow the same rules, but nobody
  compared them page by page. A loan under a label that only that company uses would go unnoticed there.
- Leases are in a total only if the company counts them in its two lines. The note on every sum says so.
- For Exxon and BlackRock, the filing names the old company but, in the parts read, not its number. The number was matched by
  name and by its reports. Sysco's filing gives both numbers.

## 6. Interview defense

**Didn't you say that you never invent numbers?** A sum of two reported figures isn't invented, as long as everybody can see
that it is a sum. It is stored with its two sources and labelled. A margin has always worked that way.

**Why didn't you just accept the label for everyone and check it later?** Because nobody would. A wrong figure looks exactly
like a right one. A missing one asks for attention by itself.

**How do you know that your sums are complete? (hard)** For the newest reports, by comparing them with the balance sheets. For
older ones, only as far as the labels tell. The rules lean towards refusing: a wrong "missing" costs a gap, and a wrong total
costs trust in all the others.

**What breaks if a company changes how it reports?** If it starts to show restricted cash or other owners under one of the
labels we watch, the figure turns doubtful by itself. If it uses a label we don't know, we would miss it.

## 7. What comes next

Phase 3: agents that read these figures. They have to pass on the label "calculated by Fathom" with the number.
