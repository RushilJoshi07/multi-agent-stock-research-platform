# Phase 1 · Step 08: The backtester and the luck test

Plan steps 5b, 6b and 7b of [the Phase 1 plan](../../../plans/phase-1-import-foundations.md).
Imported from the old project: `src/backtester/` at `5f852d5`, `src/research_stats/` at `779d8bf`,
and one function from `src/agentic_core/verdict.py` at `73ae58e`.

## 1. What this does, and what it doesn't

A **backtest** replays a trading rule over old prices and asks: what would have happened? For
example: "buy when the 10-day average price crosses above the 30-day average, sell when it crosses
back below". This step brings in three pieces:

1. **The backtester.** It takes a rule and a price history and returns the trades and their results.
2. **The luck test.** It asks whether the rule did better than buying on random days.
3. **Corrections for testing many ideas.** Try a hundred ideas and some will look good by accident.

It also fixes a crash. A rule that never traded used to break the old project. Now it returns a
clean "no trades" answer.

It doesn't choose rules or place trades, and nothing in Fathom calls it yet. It hasn't been run on
the real price history either: every number below comes from made-up test prices.

## 2. The code, explained

### A rule is data, not code (`src/backtester/schema.py`)

```python
entry=_leaf(
    IndicatorTerm(name="RSI", params={"length": 14}), "crosses_below", ConstantTerm(value=30),
)
```

This reads: buy when RSI(14) drops below 30. An **indicator** is a number calculated from prices.
**RSI** is one that runs from 0 to 100, and a low value means the price has fallen a lot recently.

Rules are filled-in forms, not Python code. Later, an AI agent will be able to propose a rule, and
running code written by an AI would be a security hole. A form can only say what the form allows. It
is checked too: an unknown indicator, or an RSI over 5,000 days, is refused.

The form also has an `offset`, meaning "how many days back". 0 is today and -1 is yesterday. +1 would
be tomorrow, and it is refused:

```python
if offset > 0:
    raise ValueError(f"offset must be <= 0 (positive offset is lookahead), got {offset}")
```

### Running it (`src/backtester/engine.py`)

The engine wraps an existing library, backtesting.py. Two settings make it realistic:

- **Buying happens the next morning.** A rule that looks at today's closing price can't also buy at
  that price, because the market has just closed. The order fills at the next day's opening price.
  In a test run, the averages crossed on day 127 and the first trade was bought on day 128, at
  exactly that day's opening price.
- **Every trade costs money.** 0.1% when buying and 0.1% again when selling. The first trade in that
  run used about $10,000 and paid $19.50.

### Reading indicators one day at a time (`strategies/rule_strategy.py`)

Indicators are calculated once, over the whole history, before the replay starts. During the replay
the library shows the rule only the part up to the current day. It does this only for indicators
stored directly on the strategy object, so each one gets its own name (`_ind_0`, `_ind_1`). The old
project once kept them in a dictionary. Every day then saw the **last** day's value, and no error
appeared. One of the imported tests exists for exactly that bug.

This is only safe if an indicator's value for a day doesn't depend on later days. Five of the
imported ones broke that. Section 5 tells how they were found and blocked.

### No trades is an answer (`src/backtester/result.py`)

```python
sharpe_ratio=_f("Sharpe Ratio") if num_trades else None,
win_rate_pct=_f("Win Rate [%]") if num_trades else None,
```

The **win rate** is winning trades divided by all trades. With no trades that is 0 divided by 0,
which has no answer. The **Sharpe ratio** (return compared with how bumpy the ride was) has none
either. The library returns NaN, "not a number", for both. JSON, the text format that programs use
to exchange data, has no NaN, so it became `null`. The old result then refused to read its own
output, and the run crashed.

- Both fields are now `None`, meaning "no value". Not 0: a win rate of 0% says "every trade lost".
- `no_trades` is worked out from the trade count each time, so the two can never disagree.
- `allow_inf_nan=False` makes the result refuse NaN and infinity everywhere, so this kind of bug
  can't return quietly through another field.
- The total return stays 0.0, because that one is real: the money never moved.

### The luck test (`src/research_stats/significance.py`)

1. Run the rule and note its Sharpe ratio and its trades.
2. Run 300 random versions. Each keeps the rule's way of selling and trades about as often, but buys
   on random days.
3. Count how many random versions did at least as well.

The **p-value** is roughly the share that did. If 3 of 300 did, p = (3 + 1) / (300 + 1) ≈ 0.013: luck
rarely does this well. If 150 did, p is about 0.5, and the rule's timing added nothing. In a test
run, the averages rule made 10 trades with a Sharpe of -0.99 and got p = 0.68 from 30 random runs.
That is the right answer, because the test prices are random.

Before this step, a rule with no trades raised an error here. It now returns `no_trades=True` and no
p-value, and doesn't run the random versions at all.

### The stricter line (`src/research_stats/multiple_comparisons.py`)

```python
return BASE_ALPHA / max(1, n_tests)
```

The usual line for "probably not luck" is p below 0.05. When this is the tenth idea tested, the line
moves to 0.05 / 10 = 0.005.

**The number of random runs has to grow with the number of ideas.** The best p-value that 300 runs can
give is 1/301, about 0.0033. The line for the 16th idea is 0.05 / 16 = 0.0031. So with 300 runs the
16th idea can't pass, however good it is. Two things in `significance.py` deal with that:

- `test_significance(..., n_tests=16)` works out the line itself and runs 300 random versions **per idea
  tested**, here 4,800. The p-value then stays as precise around the stricter line as it was before.
- If a caller asks for fewer runs, the `verdict` says so:

| p-value | Runs | Line | Verdict |
| --- | --- | --- | --- |
| 0.0033 | 300 | 0.05 | significant |
| 0.0033 | 300 | 0.0031 | **not enough random runs to judge** |
| 0.2 | 4,800 | 0.0031 | not significant |

"Not significant" is a statement about the rule. In the second row it would be a statement about the
test, dressed up as one about the rule. So the code never says it when passing was impossible.

### Skipped as routine

- `indicators.py`: 29 hand-checked indicators and their allowed settings.
- `extended_indicators.py`: a generated list of 193 more, of which 122 are usable. Rules can't use
  the rest, including five that Fathom blocked (section 5).
- `regime.py`: labels each day as trending or choppy, calm or wild, compared with the previous 252
  trading days.
- `confidence.py`: gives a range around an average, for example "between 1% and 4% per trade".

## 3. Decisions and rejected alternatives

- **Import it whole, change nothing first.** The parsed code of old and new was compared. Apart from
  tidying, the logic is the same. Improving it during the copy would leave us unable to say which
  change caused a different result. The fix came afterwards, in its own commit.
- **Wrap a library instead of writing an engine.** Order timing and costs are easy to get subtly
  wrong. The price is that we inherit the library's habits, such as NaN for no trades.
- **Return "no trades" instead of raising an error.** An error stops the whole run and looks like a
  fault. "This rule never fired in 16 years" is useful information.
- **`None` instead of 0.** A 0 would be an invented number, which Sacred Gate 2 forbids. It would
  also be averaged into later statistics as if it were real.
- **Compare with random entries, not with zero.** In a rising market almost any rule makes money. The
  question is whether the rule's timing helped.
- **Drop the old extra strictness for ideas without a research paper.** It relied on a paper
  collection that Fathom doesn't have. Some results count as significant now that didn't before.
  [Decision 0009](../../decisions/0009-corrected-threshold.md) works through an example.
- **What it costs to change later:** the rule format is the expensive part. Once rules are stored in
  the database, changing the format means converting them.

## 4. Concepts introduced

- **Lookahead bias.** Using information in a backtest that nobody had on that day. Example: "buy on
  the day of the lowest price of the month". You only know it was the lowest once the month is over.
  Such a rule looks brilliant in a backtest and can't be followed in real life.
- **Control.** The comparison group. Here it is the random versions of the rule.
- **p-value.** How often pure luck does at least this well. It is **not** the chance that the rule
  is good.
- **Multiple comparisons.** One lottery ticket rarely wins, but someone usually does. In the same
  way, the best of 100 useless rules can look impressive. That is why the number of tests has to be
  counted and shown.

## 5. Verification

Run on 2026-12-28:

- **All 91 old backtester tests and all 12 old statistics tests are here, none skipped.** One was
  changed on purpose: it expected an error for a rule with no trades, and that error is what this
  step removes.
- **The no-trades tests were written first.** Before the fix, 13 failed and 3 passed. The crash was
  visible in the output:

  ```
  2 validation errors for BacktestResult
  sharpe_ratio
    Input should be a valid number [type=float_type, input_value=None, input_type=NoneType]
  win_rate_pct
    Input should be a valid number [type=float_type, input_value=None, input_type=NoneType]
  ```

- **The opposite is tested too.** A rule that does trade returns `no_trades=False` with real numbers,
  so the clean answer isn't hard-coded.
- **The fix changed nothing else.** Old and new code gave the same numbers for the four example rules
  and their luck tests, apart from NaN becoming `None` for the one that never trades.
- **A second bug turned up on the way.** If a rule's Sharpe ratio was NaN although it had traded, the
  old luck test gave it the *best possible* p-value, because no number counts as "at least as good
  as" NaN. Tried on the old code with 20 random runs, it gave 1/21 ≈ 0.048, where the real answer
  was 0.57. It now gives no p-value.
- `make test`: 861 passed with the price pipeline merged in, including the lookahead check described
  next. Lint clean.

### Sacred Gate 1, no lookahead: a hole found, proved and blocked

What the imported tests check:

- A rule that asks for tomorrow's price is refused when it is written, and again when it runs.
- Cheating is visible. A test feeds tomorrow's direction to a strategy on purpose, and its Sharpe
  ratio is above 3. That proves cheating leaves a mark. It doesn't prove cheating is blocked.
- The day labels in `regime.py` don't change when later days are cut off.

**Found.** Five imported indicators looked into the future: `VHM`, `ZIGZAGD`, `ZIGZAGS`, `ZIGZAGV`
and `CDL_INSIDE`. A zigzag marks a price low as a turning point only after the price has risen again, but
it writes the mark on the day of the low. `VHM` compares each day's trading volume with how much
volume varies over the *whole* history, later days included. Indicators are calculated over the
whole history first, so a rule saw these values on days when nobody could have known them.

They came over marked "verified". In the old project that meant "it runs and reacts to its
settings". Nobody had checked it for lookahead.

**Proved.** The check is simple: calculate the indicator with the later days cut off, then again
with all days, and compare every day they share. The first version of the check caught four:

```
VHM: bar 856 is -0.2990652121457243 when the data ends at bar 856, but -0.3000919998914679 once later bars are added
ZIGZAGS: bar 597 is nan when the data ends at bar 600, but 1.0 once later bars are added
```

A review then showed a gap: the shortest history tried was 601 days. An indicator that fills in its
missing first days from later ones is finished long before day 601, so it passed. Two things were
added: much shorter histories (from 2 days up), and a second comparison that keeps the length but
replaces the later days with very different prices, once higher and once lower. That caught a fifth:

```
CDL_INSIDE: bar 0 is 0.0, but 100.0 when the bars after bar 1 are removed
```

`CDL_INSIDE` asks whether a day's price range fits inside the previous day's. The first day has no
previous day, so a bug in the pandas-ta library compares it with the *last* day of the history. It
is true lookahead, but small: only the very first day is wrong.

A second review found a sixth case that depends on a setting. `HT_TRENDLINE` averages up to 50 days
back. Around day 40 there aren't 50 days yet, and the library then reads from the *end* of the
history. It normally hides its first 63 days, which covers all of this. But the setting that hides
them, `prenan`, could be changed by a rule. With `prenan` at 1 and steadily rising prices:

```
bar 40 is 123.74615384615386, but 120.05384615384617 when the bars after bar 59 are removed
```

It doesn't happen on the prices the permanent test normally uses, so that test had passed it.

The damage from the zigzags is large. On random prices, where nothing should work, a "buy at the zigzag low" rule
passed the luck test in 7 of 8 tries, with the best p-value possible. **Any result the old project
got from a rule using one of these five would have been invalid.** I didn't look for such results.

**Blocked.** A rule that names one of them is refused, with this message:

```
indicator 'VHM' is blocked: it uses later prices to compute earlier values (lookahead), so a backtest with it would see the future
```

Two things keep it that way:

- A permanent test runs the check on all 151 usable indicators, main and generated. Each is tried
  with the library's own settings, and with its settings at their lowest, middle and highest values.
  Every setting has to give values at three or more cut points, so a check that skipped its work
  can't pass. The same check is also given nine indicators built to cheat, and catches each one.
- `HT_TRENDLINE` stays usable, but a rule can no longer set `prenan`, so the 63 days stay hidden. No
  other usable indicator offers such a setting. A test on steadily rising prices guards this one.
- The script that marks indicators as verified now runs the check too, so rebuilding the list can't
  let the five back in.

What this check can't promise: it samples. It uses one set of made-up prices, two kinds of replaced
future (much higher and much lower prices) and a limited number of settings. An indicator that peeks
only at a setting in between, or only when prices do something these don't, would get through.
`HT_TRENDLINE` did exactly that, and was found by reading its code. So a pass is strong evidence, not
a proof. As a one-off, the check was also run on six other price shapes, including steady rises, steady
falls and waves. It found no other indicator that looks ahead. On some of those
shapes, four indicators (`CRSI`, `HILOL`, `HILOS`, `QQES`) gave too few values to be fully checked.

### Also not proven

- Real prices. The tests use made-up ones.
- Real trading costs. A commission is charged, but not the gap between buying and selling prices
  (spread), nor the worse price a large order gets (slippage). Until both are added, every result has
  to be read as **"before trading costs"**.
- Adjusted prices. The backtester reads prices adjusted for later splits and dividends. A rule about
  percentages isn't affected by a split. A rule like "buy below $50" is, because the old prices were
  rewritten afterwards.
- The date limit. `load_price_data` returns everything unless the caller gives an end date. Nothing
  forces the caller to stop at the decision date yet.

## 6. Interview defense

**How do you know a good backtest isn't luck?** Three layers. The rule is compared with 300 random
versions of itself that sell the same way. The line it has to beat gets stricter with every idea
tested. And too little evidence is reported as such: no trades means no p-value.

**Can your backtester see the future? (hard)** It could, through five imported indicators, and I
found that by removing or replacing later data and checking whether earlier values changed. They are
blocked now, and the check is a permanent test over every indicator a rule can use. The lesson is that "runs
without errors" and "safe to use" are different checks. The honest limit: the check samples settings
and uses made-up prices, so it is strong evidence, not a proof.

**Why didn't you just use a t-test?** A t-test assumes that results are independent and roughly
bell-shaped. Daily prices aren't: calm days cluster together, and so do wild ones. Random entries on
the same real price path need neither assumption.

**What is the weakest part of the luck test?** The count of ideas. The line and the number of random
runs both follow from `n_tests`, and the caller has to supply it. Nothing in Fathom counts yet. A
caller that leaves it out is judged as if this were the first idea.

## 7. What comes next

The Phase 1 gate checks the no-trades answer again. Later, the backtest lab and the AI agents call
this code. Before that, something has to count the tests that were run.
