# Phase 2 · Step 5: Real answers, and the Phase 2 gate

Plan steps 6 and 7 of [the Phase 2 proposal](../../../plans/phase-2-data-sources-proposal.md).

## 1. What this does, and what it doesn't

The three clients were merged, one at a time, and asked for real about five companies. A gate then checks the result:

```
make gate PHASE=2
```

Two things only a person can do. The user did both, and the gate checks that the stored rows still say the same:

1. **PASS, 2026-12-30, by the user:** Oracle's revenue, operating profit and net income for the quarter to 30 November 2026
   match [the report on sec.gov](https://www.sec.gov/Archives/edgar/data/1341439/000119312526497485/0001193125-26-497485-index.html).
2. **PASS, 2026-12-30, by the user:** one paper order, sent by hand with `make first-paper-order`. Stored as intended, sending and
   pending_new. The repeated number was refused (HTTP 422), and an unknown number answered 404. See
   [step 4](step-04-alpaca.md). The proposal also asked to see the order on Alpaca's website. The user's report doesn't mention
   the website; Alpaca's own answers, stored in the database, stand in for it.

**Phase 2 isn't recorded as passed yet.** That waits until Phase 1 is recorded.

## 2. The code, explained (`tests/gates/test_phase2_gate.py`)

| Condition | How it is checked |
| --- | --- |
| Five companies have real rows from every source | Counts stored rows that belong to an answered question. A made-up company must have none |
| "As of last month" shows nothing newer | Asks every table for 30 days ago, and looks for later rows |
| A source that is down is "unavailable" | Cuts the connection for all three and asks |
| No agent can send an order, and only the paper account is accepted | Runs the import tests, and offers three wrong settings |

The gate downloads nothing. It reads what is stored, and can't change it.

**Why five companies, and why these?** Each is difficult in its own way. Oracle is a normal case. JPMorgan is a bank, and
banks report differently. Sandisk split its shares. Vylor is a young company with one report. Skydance took over another
company and its ticker.

**Something to hide.** "No newer rows were shown" is also true for an empty table. So a second test asks each table for the
moment just before its newest row, and insists that at least one row disappears.

**One picture of the database.** A download may be running while the gate counts. Then two counts in a row can disagree,
and the gate would fail for no reason. So each test sees the database as it was at one instant.

## 3. Decisions and rejected alternatives

- **As long as a check by hand was open, the gate said NOT CHECKED in words.** An empty test called "person has to check" would have shown up as PASSED.
- **No fixed dates.** The first draft counted on rows from the last 30 days. It would have started to fail on 21 January
  2027, with nothing broken. Now the moments are taken from the rows themselves.
- **It doesn't insist that there are no orders.** The first draft did. The paper order that a person has to send would
  have broken it for good.

## 4. Concepts introduced

- **Gate.** The checks that decide whether the next phase may begin.
- **Planted row.** A made-up row in a test database, put there to see whether it is found, or hidden.
- **False alarm.** A test that fails although nothing is wrong. After a few, people stop looking.

## 5. Verification

- 2026-12-29: 13 of 13 passed, none skipped. It includes the 571 tests of the data sources.
- The filters for a backtest, for a live question and for prices were each switched off once. The gate failed each time.
- A code review of the draft found the two false alarms above, and four smaller problems. All are fixed.
- The two checks by hand: Oracle's figures **PASS** (2026-12-30), the paper order **PASS** (2026-12-30).

## 6. Interview defense

**The gate uses your own stored rows. Couldn't they all be wrong? (hard)** Yes. It proves that the rows came from real
answers, and when they became known. Whether a figure is right, only the report itself can show. That is why a person
compares three.

**Why not let the gate fetch fresh data?** Then it would fail whenever a website is slow, and a pass would depend on the
hour.

## 7. What comes next

[Fewer gaps in the figures](step-06-fewer-gaps.md). Then Phase 3: AI agents that read these tables, through the same "what was known when" rules.
