"""Total debt, added up here by code, never by an AI, if a filing gives only the two parts.

A total that the company reports always wins. There is no sum if a part is missing or doubtful, or
if a label we know shows debt that the parts may lack: it would look like the total and be too low.
"""

from collections.abc import Iterable, Mapping
from decimal import Decimal

from data_sources.edgar.labels import (
    LONG_LOANS,
    NOT_IN_THE_PARTS,
    OTHER_LOANS,
    OTHER_SHORT_DEBT,
    SHORT_LOANS,
)
from data_sources.formats import Figure
from data_sources.models import DebtTotal, FinancialFact

CALCULATED = "calculated by Fathom"
LEASES = "Leases are in it only if the company counts them in these two"
PARTS = (Figure.DEBT_CURRENT, Figure.DEBT_NONCURRENT)
_ALL_DUE_SOON = "DebtCurrent"  # short-term loans too
_LONG_TERM_ONLY = "LongTermDebtCurrent"
_NOTES = "NotesPayableCurrent"

Stated = tuple[Decimal, str]  # value and unit


def why_no_total(
    cik: str | None,
    labels: Mapping[str, set[Stated]],
    current: tuple[str, Decimal],
    noncurrent: tuple[str, Decimal],
    unit: str,
) -> str | None:
    """Why the two parts, each a label and its value, can't be all the debt. None: they can."""
    if cik in OTHER_LOANS:
        return f"not added up: the balance sheet also has {OTHER_LOANS[cik]}"
    for loan in NOT_IN_THE_PARTS:
        if any(amount for amount, _ in labels.get(loan, ())):
            return f"not added up: the filing also gives {loan}"
    (label, value), (_, rest) = current, noncurrent
    total = value + rest

    def amounts(other: str) -> set[Decimal]:
        return {amount for amount, its_unit in labels.get(other, ()) if its_unit == unit}

    def apart(loan: str, part: Decimal, up_to: Decimal = Decimal(0)) -> bool:
        """Whether the filing gives an amount for this loan that `part`, the one it belongs to,
        doesn't have for certain: not the same amount under another name, or in another currency. Up
        to `up_to` the part has it."""
        return any(
            amount and (its_unit != unit or (amount > up_to and amount not in (part, total)))
            for amount, its_unit in labels.get(loan, ())
        )

    long_term, long_term_due = amounts("LongTermDebt"), amounts(_LONG_TERM_ONLY)
    for amount in long_term:
        if amount > total:
            return f"not added up: LongTermDebt is larger than the parts, {amount:f} to {total:f}"
        if label == _LONG_TERM_ONLY and amount < total:
            return f"not added up: LongTermDebt is smaller than the parts, {amount:f} to {total:f}"
        if label == _NOTES and amount not in (rest, total):
            return f"not added up: LongTermDebt is {amount:f}, so {label} may be without a part"
    # A company can use the wide label for long-term debt alone.
    with_loans = label == _ALL_DUE_SOON and value not in long_term_due
    for loan in (*SHORT_LOANS, *OTHER_SHORT_DEBT, "LinesOfCreditCurrent", _NOTES):
        if loan != label and apart(loan, value, up_to=value if with_loans else Decimal(0)):
            return f"not added up: {label} may be without {loan}, which the filing also gives"
    if not long_term & {total, *(rest + due for due in long_term_due or {Decimal(0)})}:
        for loan in LONG_LOANS:
            if apart(loan, rest):
                return f"not added up: the later part may be without {loan}, given beside it"
    return None


def totals(facts: Iterable[FinancialFact]) -> list[DebtTotal]:
    """Only from two parts of the same filing, day and currency, and only if there is no reported
    total and no doubt about one. The rows must be stored already: a total points to both."""
    facts = list(facts)
    settled = {
        (fact.accession_number, fact.period_end)
        for fact in facts
        if fact.figure == Figure.DEBT and fact.concept is not None
    }
    given = {
        (fact.accession_number, fact.period_end, fact.unit, fact.figure): fact
        for fact in facts
        if fact.value is not None
    }
    found = []
    for (*where, figure), current in given.items():
        noncurrent = given.get((*where, Figure.DEBT_NONCURRENT))
        if figure != Figure.DEBT_CURRENT or noncurrent is None or tuple(where[:2]) in settled:
            continue
        found.append(
            DebtTotal(
                cik=current.cik,
                value=current.value + noncurrent.value,
                unit=current.unit,
                current_id=current.id,
                noncurrent_id=noncurrent.id,
                period_end=current.period_end,
                available_at=max(current.available_at, noncurrent.available_at),
                fetched_at=max(current.fetched_at, noncurrent.fetched_at),
                fetch_id=current.fetch_id,
            )
        )
    return found
