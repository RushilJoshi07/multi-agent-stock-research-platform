"""Figures from the SEC's list of everything a company reported (companyfacts).

Each filing is read on its own, so a figure that a later filing states differently gives two rows.
Nothing is calculated, and nothing is chosen silently: a doubtful figure is left out and named.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from data_sources.edgar.filings import FIGURES_FROM
from data_sources.edgar.labels import (
    ACCEPTED,
    AT_LEAST,
    LABELS_READ,
    ON_ONE_DAY,
    ONLY_A_PART_BESIDE,
    ONLY_A_PART_BESIDE_ANOTHER,
    right_unit,
)
from data_sources.formats import Figure

NO_LABEL = "the filing has none of the labels accepted for this figure"
ONLY_PARTS = "given only in parts"
# Before the label of a doubtful figure, so that its row never has the key of an accepted one. If a
# rule changes, both rows exist, and the one stored last counts.
DOUBTFUL = "doubtful:"
ALL_ZERO = "every figure in this filing is zero, as from a company without a business yet"

Period = tuple[date | None, date]
Stated = tuple[Decimal, str]  # value and unit


@dataclass(frozen=True)
class Doubt:
    """A figure that was left out, with the label that would have been used."""

    reason: str
    label: str


Doubts = dict[tuple[Figure, Period], Doubt]


@dataclass(frozen=True)
class FactRead:
    figure: Figure
    value: Decimal | None
    period_start: date | None
    period_end: date
    unit: str | None = None
    concept: str | None = None
    missing_reason: str | None = None


@dataclass
class FilingFacts:
    """What one filing states."""

    form: str
    filed_date: date
    # period -> label -> its values. A set: more than one value is a contradiction.
    stated: dict[Period, dict[str, set[Stated]]] = field(
        default_factory=lambda: defaultdict(lambda: defaultdict(set))
    )


def by_filing(company_facts: dict[str, Any]) -> dict[str, FilingFacts]:
    filings: dict[str, FilingFacts] = {}
    for label, content in company_facts["facts"].get("us-gaap", {}).items():
        for unit, rows in content["units"].items():
            for row in rows:
                if row["form"] not in FIGURES_FROM:
                    continue
                filing = filings.setdefault(
                    row["accn"], FilingFacts(row["form"], date.fromisoformat(row["filed"]))
                )
                end = date.fromisoformat(row["end"])
                if label in LABELS_READ and row["val"] is not None:
                    start = date.fromisoformat(row["start"]) if "start" in row else None
                    filing.stated[start, end][label].add((Decimal(str(row["val"])), unit))
    return filings


def read_filing(filing: FilingFacts) -> tuple[list[FactRead], Doubts]:
    """The figures, and the ones that were left out because the filing contradicts itself."""
    facts: list[FactRead] = []
    doubts: Doubts = {}
    for period, labels in filing.stated.items():
        start, end = period
        for figure, accepted in ACCEPTED.items():
            if (figure in ON_ONE_DAY) != (start is None):
                continue
            found = _first_label(figure, accepted, labels)
            if found is None:
                continue
            # The first label decides, also when it is doubtful: the next one would hide that.
            label, values = found
            doubt = _doubt(label, values, labels)
            if doubt:
                doubts[figure, period] = Doubt(doubt, label)
            else:
                [(value, unit)] = values
                facts.append(FactRead(figure, value, start, end, unit, label))
    return facts, doubts


def _first_label(
    figure: Figure, accepted: tuple[str, ...], labels: dict[str, set[Stated]]
) -> tuple[str, set[Stated]] | None:
    for label in accepted:
        values = {stated for stated in labels.get(label, ()) if right_unit(figure, stated[1])}
        if values:
            return label, values
    return None


def _doubt(label: str, values: set[Stated], labels: dict[str, set[Stated]]) -> str | None:
    if len(values) > 1:
        return f"the filing gives {len(values)} different values for {label}"
    [(value, unit)] = values
    for other in ONLY_A_PART_BESIDE.get(label, ()):
        if any(amount for amount, _ in labels.get(other, ())):
            return f"{label} is only a part of it: the filing also gives {other}"
    for other in ONLY_A_PART_BESIDE_ANOTHER.get(label, ()):
        if any(amount and amount != value for amount, _ in labels.get(other, ())):
            return f"{label} is only a part of it: the filing also gives {other}"
    for part in AT_LEAST.get(label, ()):
        if any(amount > value for amount, its_unit in labels.get(part, ()) if its_unit == unit):
            return f"{label} is smaller than {part}, which it should include"
    return None


def period_about(report_date: date | None, dated: Iterable[tuple[Figure, date]]) -> date | None:
    """The last day of the period a filing is about, from its figures and the days they end on.

    The SEC's report date can be a few days off, for a company whose quarters end on, say, a Friday.
    So it is the day near it with the most figures: a single stray date can't move it.
    """
    if report_date is None:
        return None
    ends = Counter(day for _, day in set(dated) if abs(day - report_date) <= timedelta(days=10))
    return max(ends, key=lambda day: (ends[day], day == report_date, day), default=None)


def missing_figures(facts: list[FactRead], doubts: Doubts, end: date | None) -> list[FactRead]:
    """A row without a value for every doubtful figure, and for every other one that the filing
    doesn't give for its own period, ending on `end`. None if that period isn't known."""
    missing = [
        FactRead(
            figure, None, start, day, concept=DOUBTFUL + doubt.label, missing_reason=doubt.reason
        )
        for (figure, (start, day)), doubt in doubts.items()
    ]
    if end is None:
        return missing
    given = {fact.figure for fact in facts if fact.period_end == end}
    doubtful = {fact.figure for fact in missing if fact.period_end == end}
    parts = given & {Figure.DEBT_CURRENT, Figure.DEBT_NONCURRENT}
    for figure in Figure:
        if figure not in given | doubtful:
            reason = ONLY_PARTS if figure is Figure.DEBT and parts else NO_LABEL
            missing.append(FactRead(figure, None, None, end, missing_reason=reason))
    return missing
