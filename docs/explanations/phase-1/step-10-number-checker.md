# Phase 1 · Step 10: The number checker

Built in worktree C (`number-checker`) alongside the main session, per "Changes from review"
item 4 of [the Phase 1 plan](../../../plans/phase-1-import-foundations.md). Step plan:
[phase-1-step-10-number-checker.md](../../../plans/phase-1-step-10-number-checker.md).
Commits `68bacdf` (extraction) and `03bdc7e`, `419c10b`, `e8f9d92`, `22214c6`, `b433732`,
`c9f3783`, `5f99f94` and the final fix that ships with this explainer (zero, single-digit
integers, spaced-minus runs).

## 1. What this does, and what it doesn't

Sacred Gate 2 says every number shown to the user traces to a stored source, and a code check
rejects any number that doesn't. This step builds that check as two plain functions in
`src/fact_check/checker.py`:

- **`validate_claims(claims, traces)`** takes the structured claims an agent made ("Sharpe was
  0.771, from tool call 101, metric `sharpe_ratio`") and the stored tool calls of the run. Each
  claim must cite a tool call from that run, which didn't error, which recorded that metric as a
  real finite number, and that number must **equal** the claim.
- **`scan_for_unreferenced_numbers(narrative, claims, allowed, ...)`** reads the prose the agent
  wrote and finds every number in it. Each number must be a **correct rounding** of a claim's
  value or of a value the caller explicitly allows (window count, a threshold), or be an echo
  of a digit in the hypothesis's own name ("52-week" for `52W_High_...`).

Both return a list of human-readable errors; an empty list means the text is clean. Neither
touches a database, the network or an LLM. They take ordinary Python objects, so they're tested
with no Postgres at all.

What it does **not** do, and these are real gaps the reader must know:

1. **The scan doesn't know which metric a number belongs to.** With a valid Sharpe claim of
   0.771, the prose "a 0.77% win rate" passes, because 0.77 is a correct rounding of *some*
   claim. Fixing that means parsing what each number is about, which is a Phase 3 problem.
2. **The scan trusts the claims it's given.** If a caller runs the scan without first running
   `validate_claims` (or ignores its errors), an invented number passes as long as it's also in
   an invented claim. The old project's `render_verdict` ran both and rejected on either; there
   is no such single entry point yet. Phase 3 must add one.
3. **Numbers written as words** ("fifty-two percent") are invisible to the scan.
4. **Nothing calls it yet.** There are no agents until Phase 3. This step delivers the tested
   check, not its use.

Items 1–3 were deliberately left for Phase 3 and handed to the main session to record.

## 2. The code, explained

### Where it came from: extraction, not copy

The old project's `src/agentic_core/verdict.py` (commit `73ae58e`, 789 lines) contained this
check, tangled with the hypothesis verdict: SQLAlchemy models, the LLM client, prompt
building, caveats and database writes. Copying the file would have dragged all of that in (and
through `agentic_core.schemas`, `StrategyRule` and pandas-ta). So the first commit (`68bacdf`)
took only `validate_claims`, `scan_for_unreferenced_numbers` and their helpers, with
**identical logic**, and left behind `render_verdict`, `_verdict_prompt`,
`_structural_allowlist`, `mandatory_caveats`, `decide_status`, `evaluate_windows`, `_fails_bar`,
`corrected_threshold` and the rest. A reviewer compared the two token for token before anything
was changed. Only then did the later commits change behaviour, each one test-first. That order
matters: if the extraction and the fixes had been one commit, nobody could tell an accidental
change from a deliberate one.

### `src/fact_check/models.py`

Plain copies of the two models the functions use. `Claim` has `statement`, `tool_call_trace_id`,
`metric` and `value: float`. `metric` is the field that makes the check exact: without it, the
checker would have to accept a claim if *any* number in the cited tool call matched, so a
Sharpe claim could validate against a p-value that happened to be close.
`FalsificationCondition` (metric, comparison, threshold, and a validator keeping a p-value
threshold in [0, 1]) is used only to word one error message.

### `SourceRecord`, the one interface change

```python
class SourceRecord(Protocol):
    @property
    def id(self) -> int: ...
    @property
    def tool_name(self) -> str: ...
    @property
    def is_error(self) -> bool: ...
    @property
    def result(self) -> Mapping[str, Any]: ...
```

The old `validate_claims` took a list of `ToolCallTraceRow`, an ORM class. Fathom has no such
table yet. A `Protocol` (structural typing: "anything with these attributes") lets a future
stored row, a dataclass in a test, or anything else be passed in, and the checker never imports
the database. The alternative, a concrete dataclass the caller must convert into, would add a
copying step for no safety gain.

### `validate_claims`, check by check

```python
by_id = {t.id: t for t in traces}
```
The lookup is built **only from the traces passed in**, which must be this run's. That's the
cross-run check: a claim citing a real tool call from a *different* run resolves to nothing and
is rejected ("does not exist in this study run"). Without that scoping a model could prop up a
claim with another run's evidence and the reference would look perfectly valid.

Then, in order, each producing its own message:
1. trace not found → rejected;
2. `is_error` → rejected (an errored call has no valid output);
3. `result` isn't a mapping (e.g. `None`) → rejected, instead of crashing on `.get`;
4. metric key absent → "absent from trace";
5. metric present but `None` → "recorded no value (null)". A no-trades backtest stores
   `sharpe_ratio=None`; calling that "absent" would send whoever debugs it looking for a
   missing field instead of a missing value;
6. `bool`, string, list, dict → "which is not a number". `bool` needs its own check because in
   Python `True` *is* an `int` (`isinstance(True, int)` is `True`), so it would count as 1.0.
   Numeric strings like `"1.0"` are rejected too: stored results are JSON numbers, and a string
   there means something upstream broke;
7. an `int` too large for a float (JSON keeps big integers exact) → "integer too large to
   compare". The message deliberately doesn't print the value: `str()` of an int with more than
   4300 digits raises in Python 3.13, so printing it would crash the error path itself;
8. `inf` / `nan` → "not a finite number";
9. finally:

```python
if not math.isclose(claim.value, actual, rel_tol=_CLAIM_REL_TOLERANCE, abs_tol=0.0):
```
with `_CLAIM_REL_TOLERANCE = 1e-9`. **A claim must equal its source.** The only slack is float
noise: `0.1 + 0.2` is `0.30000000000000004`, and a claim of 0.3 against it must pass. A claim of
0.77 against a stored 0.771 fails. Section 3 explains why there is no rounding here.

### The prose scan: finding numbers

```python
_NUMBER_RE = re.compile(
    r"[-+]?"
    r"(?:(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.\d+)?|\.\d+)"
    r"(?:[eE][-+]?\d+)?"
)
```
An optional sign, then either an integer part with an optional fraction, or a bare fraction
(`.65`), then an optional exponent. The integer part is **either** comma-grouped thousands
(`\d{1,3}(?:,\d{3})+` with `(?!\d)`, "no digit follows") **or** plain digits. So `1,234,567.5`
is one number, but `1,2,3` (a list) and `1,2345` (not a valid grouping) split into separate
numbers. Before commit `e8f9d92`, `.65` read as 65 and `1,234` as two numbers, 1 and 234; both
are wrong numbers that would be checked against the wrong thing. Commas are stripped before
conversion (`_to_float`).

### The prose scan: signs

A dropped minus sign is the worst failure here, because the flipped number is a *real* number
from the source: a stored Sharpe of +0.941 and prose saying "−0.941" (U+2212, the typographic
minus) used to pass, because the regex only knows ASCII `-`.

```python
_MINUS_LIKE = str.maketrans({"−": "-", "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", ...})
narrative = narrative.translate(_MINUS_LIKE)
```
Eight minus-like characters (minus sign, hyphen, non-breaking hyphen, figure dash, en dash, em
dash, small and fullwidth hyphen-minus) are mapped to `-` **one character for one**, so every
position in the text stays the same. That matters because the self-reference check reads the
text right after each match by position; a replacement that changed lengths would shift every
later position. The cost: an en-dash range "2019–2021" now reads as −2021 and gets flagged, the
same as an ASCII "2019-2021" always did. That's failing closed: honest prose is rejected and
rewritten; a flipped sign accepted is a false statement shown to the user.

```python
_SIGN_GAP = " \t "  # space, tab, non-breaking space

def _is_spaced_minus(text: str, start: int) -> bool:
    gap_start = start
    while gap_start > 0 and text[gap_start - 1] in _SIGN_GAP:
        gap_start -= 1
    if gap_start == start or gap_start == 0 or text[gap_start - 1] != "-":
        return False
    dash = gap_start - 1
    line_start = text.rfind("\n", 0, dash) + 1
    before = text[line_start:dash].rstrip(_SIGN_GAP)
    return before != "" and not before[-1].isdigit()
```
"Sharpe of - 0.941" (a dash, a gap, a number) also dropped the sign. Now a dash followed by any
run of spaces, tabs or non-breaking spaces before an unsigned number makes it negative. The
loop walks back from the number over the gap; `gap_start == start` means there was no gap (an
attached sign like "-0.941" is already read by the regex). Two exceptions where the dash is not
a sign: a **list bullet** (nothing but gap characters before the dash on its line:
`before == ""`), and **subtraction** (a digit is the last non-space character before the dash:
"3 - 0.941"). `_numbers_in` folds the sign into the token, so the error message shows
`'-0.941'`. The first version (`b433732`) accepted exactly one ASCII space; the review showed
that two spaces, a tab or a non-breaking space still dropped the sign, so the final commit
widened it to any run of those three characters. A newline between the dash and the number is
not a gap.

### The prose scan: matching a number to its source

```python
def _prose_matches(token: str, stored: float) -> bool:
    ...
    written = Decimal(token.replace(",", ""))
    _, written_digits, written_exponent = written.as_tuple()
    if written.is_zero() or (written_exponent == 0 and len(written_digits) == 1):
        return as_float == float(written)
    with localcontext() as ctx:
        ctx.prec = _PROSE_DECIMAL_PRECISION
        try:
            rounded = Decimal(repr(as_float)).quantize(
                Decimal(1).scaleb(written.as_tuple().exponent), rounding=ROUND_HALF_UP
            )
        except InvalidOperation:
            return False
    return rounded == written
```
Prose keeps its decimals: "0.65" says two decimal places. So the rule is: **round the stored
value to the decimals the prose shows; the result must equal the prose number.** For a stored
0.6519, "0.7", "0.65", "0.652" and "0.65190" pass; "0.66", "0.651" and "0.6520" fail.

Line by line: `written.as_tuple().exponent` is −2 for "0.65", so `Decimal(1).scaleb(-2)` is
0.01, the rounding step. `repr(as_float)` is Python's shortest decimal form of the stored float
("0.6519", not the 50-digit binary expansion). `ROUND_HALF_UP` in the `decimal` module rounds
exact halves **away from zero**, so 0.125 → "0.13" and −0.125 → "−0.13". The precision of 400
digits is enough to quantize any float without the context overflowing; anything that still
can't be quantized (a prose token like `1e-999999`) raises `InvalidOperation`, which means "no
match", not a crash. Before the rounding: `bool`, non-numbers, ints beyond the float range and
non-finite values never match.

**Two exceptions, where rounding is too coarse to mean anything.** A prose **zero** ("0",
"0.0", "0.00", "0e5", "−0.00") matches only a stored value of exactly zero, and a prose
**single-digit integer** ("1" to "9", no decimals) matches only a stored value equal to it. The
plain rule would let "It made 0 trades" pass for any source in (−0.5, 0.5), which covers most
p-values; "0e5" would round to the nearest 100,000 and pass for 123; "−0.00" would pass for a
positive 0.001 (a flipped sign at zero); and "Sharpe of 1" would pass for 0.6. `is_zero()`
catches every way of writing zero; `written_exponent == 0 and len(written_digits) == 1` is
exactly a one-digit number with no decimal places. "5 trades" passes for a stored 5, "52%"
(two digits) still passes for 52.3 by normal rounding, and "1.0" (has a decimal) still passes
for 0.96.

The same function is used for claims, for `allowed` values and for the prediction hint (below),
so there is one rule for every number in prose.

### Self-references and the prediction hint (unchanged from the old code)

A hypothesis named `52W_High_Proximity_Momentum` is naturally described as "the 52-week-high
strategy". That 52 isn't a new claim. `_self_reference_digit_letters` maps each digit run
followed by a letter in the name (`{52.0: "w"}`), and `_is_self_reference` accepts a flagged
number only if the word right after it (skipping up to two spaces or hyphens) is a **whole**
time-unit word (`week`, `weeks`, `day`, ...) starting with that letter. "52 winning trades"
fails (not a time-unit word); "52 weekend" fails (whole-word match, not prefix); a fabricated
"52%" elsewhere in the same text still fails, because the check is per occurrence.

`prediction` and `condition` change only the *message*: if an orphaned number also appears in
the hypothesis's pre-testing prediction, the error names the real pre-registered bar. This came
from a real old-project run where the model called the prediction's informal "> 0.5" the
threshold when the bar was 0.0. The number is rejected either way.

## 3. Decisions and rejected alternatives

**Extract, then fix in separate commits, rather than rewrite or copy.** Copying would import the
old database models, LLM client and pandas-ta. Rewriting from scratch would lose the old code's
tested edge cases (the self-reference rules came from real bugs). Extracting with identical
logic first, reviewed token for token, then fixing one hole per commit, test-first, keeps every
behaviour change visible and individually revertible.

**Claims must equal their source; prose must round correctly. Not one flat tolerance.** The old
code used `|a − b| ≤ max(0.01, 1% of b)` for both. Its failure was concrete: a claim of
`p_value = 0.045` validated against a stored 0.054, so a result that isn't significant at 5%
could be reported as significant, with a passing fact check. Alternatives considered:
- *Tighter flat tolerance* (e.g. 0.001): still lets 0.0495 stand in for 0.0504; any fixed
  tolerance has a line it lets numbers cross.
- *Rounding for claims too* (the claim's stated decimals decide): a `Claim.value` is a float,
  which loses trailing zeros (0.50 arrives as 0.5), so "decimals stated" isn't knowable, and a
  claim of 0.0 would match a stored 0.04. More fundamentally, a structured claim *points at* a
  stored value; there's no reason for it to differ. So exact, with 1e-9 only for float noise.
- *Prose exact too*: honest prose rounds ("Sharpe of 0.65" for 0.6519), and rejecting it would
  make every retry fail for no benefit. Prose is where rounding belongs, and prose text keeps
  its decimals, so the rounding can be checked exactly.

**Half-up on the decimal form, ties away from zero, not Python's `round()`.** `round()` works on
the binary float: `round(2.675, 2)` is 2.67 because 2.675 is stored as 2.67499999.... A person
checking "2.68" by hand would call the checker wrong. Banker's rounding (half to even) gives
0.125 → 0.12, also surprising to a reader. Half-up on the shortest decimal form matches how
people round a printed number. The user chose ties away from zero for negatives too.

**Exact matching for zero and single-digit integers, not rounding.** The second review showed
the rounding rule is meaningless at its coarsest: "0" covers the whole interval (−0.5, 0.5),
where most p-values live, and "1" covers 0.6. Alternatives: *a minimum number of decimals for
every prose number* would reject honest "52 trades" and "a 52% win rate"; *exact matching for
all integers* would reject "52%" for a stored 52.3, which is honest prose. Zero and one-digit
integers are where a rounded number stops carrying information, so only they must be exact. The
cost: "Sharpe of 1" for a stored 0.96 is rejected and must be written "1.0".

**Fail closed on signs.** Every sign rule (dash characters, spaced minus) prefers flagging honest
prose over passing a flipped sign. A rejected narrative costs a retry; an accepted flipped sign
is a false statement with a passing audit. The two exceptions (bullets, subtraction) were added
because they're common honest forms the rule would otherwise reject constantly.

**Reject every unusual stored value with its own message, not just "invalid".** The old code
crashed on a stored string and accepted `True` as 1.0. A crash fails closed but stops the whole
check without saying which claim or why; distinct messages let a retry or a person fix the
right thing. Distinguishing "absent" from "null" matters for the no-trades case.

**`_fails_bar` was not carried over.** In the old code, a NaN metric made `value < threshold`
False, so NaN meant "not falsified". It belonged to the verdict logic, which stays behind. In
what did come over, NaN can never match: the claim side rejects non-finite values explicitly,
and the prose side treats them as no match. Two tests lock that in.

## 4. Concepts introduced

**Sacred Gate 2 as two checks.** A model can fabricate in two places: in its structured claims
(caught by `validate_claims`) or in its prose while keeping the claims honest (caught by the
scan). Either check alone leaves the other hole open. Example: claims list says Sharpe 0.771
from trace 101 (true); prose says "and it returned 42.7% a year" (invented). Only the scan sees
42.7.

**Provenance scoping.** A reference is only valid if it points into *this* run's evidence. A
real trace id from another run is still a fabrication: the number is true somewhere, but not
about this result.

**Failing closed.** When unsure, reject. In a fact check the two error types aren't symmetric:
a false rejection costs a rewrite, a false acceptance shows the user an invented number.

**Binary floats vs decimal rounding.** Floats store base-2 fractions, so many short decimals
(2.675, 0.1) aren't exact. `repr()` gives the shortest decimal string that maps back to the same
float, which is what a human means by "the number"; `Decimal(repr(x))` rounds that.

**Structural typing (`Protocol`).** A type defined by the attributes an object has, not the class
it inherits from. It keeps the checker independent of the database layer.

## 5. Verification

`uv run pytest tests/fact_check -q`: **54 passed** (no database fixture used; the suite needs no
Postgres). `make lint` (ruff check, ruff format, the web half after `npm ci`): exit 0.

- **18 ported tests** (6 `validate_claims`, 12 scan) from the old `test_verdict.py`, with the
  same inputs and assertions; the old file's other 15 tests (10 `decide_status`, 3 threshold, 2
  caveats) test code that stayed behind. The old `_real_traces()` was built from the left-behind
  `WindowEvaluation`; it's now a literal list of the same 8 traces (ids 101–108, same values).
- **36 new tests**, each written before its fix and shown failing first: NaN (2), non-ASCII minus
  (2), unusual stored values (7, one of which, integers, already passed and guards the fix),
  number parsing (3, one guard), exact claims (3), spaced minus (4, two guards: bullet and
  subtraction), the prose rounding rule (8, one guard: the hint), the second review (3), and the
  final fix (4: zero, single-digit integers, any run of spaces after a minus, and a guard that
  bullets and subtraction still hold with tabs and non-breaking spaces).
- Two code reviews: one after the extraction (found no regression, listed the holes fixed
  later), one after the fixes (found the huge-int crash, two more hyphen characters and a stale
  docstring, fixed in `5f99f94`), plus a re-review of that commit. The final fix (zero,
  single-digit integers, spaced-minus runs) came from that review's rule-level findings and, by
  the user's decision, had no further review round.

**What this proves:** for every input in the tests, a mismatched claim or an unsourced or
mis-rounded prose number is rejected, and odd inputs produce messages instead of crashes.
A planted wrong number is caught in both places (`test_a_claim_whose_value_does_not_match...`,
`test_a_fabricated_number_in_the_prose...`).

**What it does not prove, stated loudly:** Sacred Gate 2 is only **partly** verified by this
step. The scan matches values, not meanings (gap 1 in section 1), so a correctly rounded number
attributed to the wrong metric passes. Nothing enforces that the scan runs on validated claims
(gap 2). There's no end-to-end test with a real agent, because there are no agents yet. And the
rules have known coarse spots, accepted as written: a prose integer of two or more digits
matches any source that rounds to it ("73 trades" passes for 73.4, "52%" for 52.3); other
exponent forms still widen the rounding step ("1e5" passes for 123,456); a dash followed by a
newline or a Unicode space other than the non-breaking space (e.g. a thin space) still drops
the sign; minus characters outside the eight mapped ones are dropped; "In 2023 - 0.941" is
read as subtraction because the year ends in a digit; a stored `Decimal` is rejected rather
than compared (fails closed; matters only if results ever come from a NUMERIC column). Two more
from the re-review, both near-impossible in practice: a hypothesis name with a digit run of 309+
digits becomes `inf` in the self-reference map, so any equally huge prose number followed by a
matching time-unit word passes as a self-reference; and a huge `Fraction` stored value (never
produced by JSON) gets the message "integer too large to compare" although it isn't an integer.

## 6. Interview defense

**"Why not one tolerance for everything, like the old code?"** Because any flat tolerance has a
line it lets numbers cross, and the line that matters most is 0.05. The old 0.01 tolerance let a
claim of p = 0.045 validate against a stored 0.054: not significant reported as significant,
with a passing fact check. Claims point at stored values, so they must equal them; prose
rounds, and prose keeps its decimals, so I check the rounding exactly.

**"Why didn't you just use Python's `round()`?"** It rounds the binary float, so `round(2.675, 2)`
is 2.67. Anyone checking the prose "2.68" against the stored 2.675 by hand would say the checker
is wrong. I round the shortest decimal form with `decimal`, half-up, ties away from zero.

**"Your scan passes 'a 0.77% win rate' when 0.771 is a Sharpe. Isn't that Gate 2 failing?"**
(hard) Yes, partly, and it's documented. The scan proves every number in the prose is a correct
rounding of *some* stored, validated value; it doesn't prove it's attributed to the right metric.
Closing that needs to know what each number in a sentence refers to, which is a parsing or
structured-output problem I deferred to Phase 3, where the agents' output format is designed.
What I didn't do is pretend: the gap is in the explainer, the commit notes and the handoff.

**"Why extract instead of copying the file?"** The file imported the old database models, the
LLM client and, through the schemas, pandas-ta. Copying would have made a pure check depend on
all of that. And I did the extraction as a separate commit with identical logic, reviewed against
the original, before changing behaviour, so every later change is visible and revertible.

**"Why reject a numeric string like "1.0" instead of converting it?"** Stored results are JSON
numbers. A string there means something upstream wrote the wrong type, and converting would hide
that. Rejecting with "recorded '1.0' (str), which is not a number" surfaces it.

**Honest weaknesses, stated plainly:** the scan checks values, not meanings; nothing yet forces
the scan to run only after `validate_claims`; numbers in words are invisible; the sign rules
fail closed and will flag some honest prose (en-dash ranges, a parenthetical "strategy - 52-week
high"). Each is a trade I made knowingly, toward rejecting rather than accepting.

## 7. What comes next

Worktree C merges to `main` (`git merge --no-ff`) once the main session has run the full suite;
then worktrees A and B start. In Phase 3 the checker gets its first caller, and with it: one
entry point that runs `validate_claims` first and rejects the narrative if any claim fails, a way
to tie each prose number to its metric, and the retry-with-feedback loop that feeds these error
messages back to the model.
