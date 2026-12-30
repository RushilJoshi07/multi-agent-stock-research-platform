"""Figures from the SEC's list of everything a company reported (companyfacts).

Each filing is read on its own, so a figure that a later filing states differently gives two rows.
Nothing is calculated here, and nothing is chosen silently: a doubtful figure is left out and named.
"""

from collections import Counter, defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from data_sources.edgar.company_labels import (
    ALL_PROFIT,
    FOR_COMMON_SHARES,
    OTHERS_SHARE,
    WOULD_INCLUDE,
    company_label,
)
from data_sources.edgar.debt import CALCULATED, PARTS, why_no_total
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
    # Every label, also the ones Fathom doesn't read, by the day its amounts end on.
    labels_on: dict[date, set[str]] = field(default_factory=lambda: defaultdict(set))

    def last_day(self, given: Collection[date] = ()) -> date | None:
        """The last day of the period the report is about, from its amounts alone: the latest day
        with at least half as many labels as the busiest one. The year before can have more labels,
        and an event after the period has only a few.

        None if that is uncertain: if Fathom read figures in the report (`given` are their days) but
        none on that day, or if the day is more than a year before the filing.
        """
        days = {day: len(on) for day, on in self.labels_on.items() if day <= self.filed_date}
        enough = max(days.values(), default=0) / 2
        last = max((day for day, labels in days.items() if labels >= enough), default=None)
        if last is None or (given and last not in given):
            return None
        return last if self.filed_date - last <= timedelta(days=366) else None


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
                filing.labels_on[end].add(label)
                if label in LABELS_READ and row["val"] is not None:
                    start = date.fromisoformat(row["start"]) if "start" in row else None
                    filing.stated[start, end][label].add((Decimal(str(row["val"])), unit))
    return filings


def read_filing(filing: FilingFacts, cik: str | None = None) -> tuple[list[FactRead], Doubts]:
    """The figures, and the ones that were left out because the filing contradicts itself. `cik` is
    needed for the labels that are accepted for one company only."""
    facts: list[FactRead] = []
    doubts: Doubts = {}
    for period, labels in filing.stated.items():
        start, end = period
        for figure, accepted in ACCEPTED.items():
            if (figure in ON_ONE_DAY) != (start is None):
                continue
            found = _first_label(figure, accepted, labels)
            others: tuple[str, ...] = ()
            contradiction: str | None = None
            if found is None and figure is Figure.NET_INCOME:
                found = _profit_for_common_shares(labels)
            if found is None and (label := company_label(cik, figure, filing.filed_date)):
                if end == _last_day(filing, label):
                    found = _first_label(figure, (label,), labels)
                    others = WOULD_INCLUDE[label]
                    if figure is Figure.NET_INCOME:
                        contradiction = _two_profits(labels)
            if found is None:
                continue
            # The first label decides, also when it is doubtful: the next one would hide that.
            label, values = found
            doubt = (
                _doubt(label, values, labels)
                or _shown_apart(filing, label, others)
                or contradiction
            )
            if doubt:
                doubts[figure, period] = Doubt(doubt, label)
            else:
                [(value, unit)] = values
                facts.append(FactRead(figure, value, start, end, unit, label))
    _doubt_totals(filing, cik, facts, doubts)
    return facts, doubts


def _doubt_totals(
    filing: FilingFacts, cik: str | None, facts: list[FactRead], doubts: Doubts
) -> None:
    """Note where the two parts of the debt must not be added up (debt.py)."""
    given = {(fact.period_end, fact.unit, fact.figure): fact for fact in facts}
    reported = {fact.period_end for fact in facts if fact.figure is Figure.DEBT}
    for (day, unit, figure), noncurrent in given.items():
        current = given.get((day, unit, Figure.DEBT_CURRENT))
        period = (None, day)
        if figure is not Figure.DEBT_NONCURRENT or current is None:
            continue
        if day in reported or (Figure.DEBT, period) in doubts:
            continue
        parts = ((part.concept, part.value) for part in (current, noncurrent))
        reason = why_no_total(cik, filing.stated[period], *parts, unit)
        if reason:
            doubts[Figure.DEBT, period] = Doubt(reason, CALCULATED)


def _profit_for_common_shares(
    labels: dict[str, set[Stated]],
) -> tuple[str, set[Stated]] | None:
    """Profit for the common shares, only if it is all profit less the share of others. Otherwise
    preferred dividends were taken off too, and it isn't net income."""
    common, everything, others = (
        labels.get(label, set()) for label in (FOR_COMMON_SHARES, ALL_PROFIT, OTHERS_SHARE)
    )
    if len(common) != 1 or len(everything) != 1 or len(others) > 1:
        return None
    [(value, unit)], [(total, its_unit)] = common, everything
    share, share_unit = next(iter(others), (Decimal(0), unit))
    if unit != its_unit or unit != share_unit or value != total - share:
        return None
    return FOR_COMMON_SHARES, common


def _two_profits(labels: dict[str, set[Stated]]) -> str | None:
    """For a filing where the sum above doesn't work out: whether it has both amounts. Then
    something else was taken off, such as preferred dividends, and nobody has read that report."""
    if labels.get(ALL_PROFIT) and labels.get(FOR_COMMON_SHARES):
        return f"{ALL_PROFIT} and {FOR_COMMON_SHARES} differ by more than the share of others"
    return None


def _last_day(filing: FilingFacts, label: str) -> date | None:
    """The report's own day, as far as this label shows it. Older days are there for comparison, and
    may have included something else."""
    return max((end for (_, end), labels in filing.stated.items() if label in labels), default=None)


def _shown_apart(filing: FilingFacts, label: str, others: tuple[str, ...]) -> str | None:
    """For a label accepted for one company: whether the filing now shows, on any day, an amount
    that the label would include."""
    for other in others:
        if any(amount for labels in filing.stated.values() for amount, _ in labels.get(other, ())):
            return f"{label} may include something else: the filing also gives {other}"
    return None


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
    parts = given & set(PARTS)
    for figure in Figure:
        if figure not in given | doubtful:
            reason = ONLY_PARTS if figure is Figure.DEBT and parts else NO_LABEL
            missing.append(FactRead(figure, None, None, end, missing_reason=reason))
    return missing
