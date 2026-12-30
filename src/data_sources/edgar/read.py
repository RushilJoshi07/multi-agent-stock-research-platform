"""What a company reported, as known at the reader's moment.

A reader (as_of.LiveReader or BacktestReader) carries the moment, so nothing here can ask for later
data. Results from a BacktestReader must be shown with its label, and every result with its notes.
"""

from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
from itertools import takewhile

from sqlalchemy import Select, and_, func, select

from core.market_calendar import NEW_YORK
from data_pipeline.db.models import CorporateActionLog
from data_sources.as_of import BacktestReader, LiveReader, company_number, newest_version
from data_sources.edgar.companies import TICKER_CHANGES, numbers
from data_sources.edgar.debt import CALCULATED, LEASES, PARTS
from data_sources.edgar.figures import ALL_ZERO, DOUBTFUL, period_about
from data_sources.edgar.filings import ANNUAL_OR_QUARTERLY, report_day
from data_sources.edgar.margins import NUMERATORS
from data_sources.formats import Figure, Margin
from data_sources.models import DebtTotal, Filing, FinancialFact, FinancialRatio

Reader = LiveReader | BacktestReader

AS_FILED = "as filed, not adjusted for later share splits"
EPS = (Figure.EPS_BASIC, Figure.EPS_DILUTED)


class UnknownCompany(LookupError):
    """No company number is stored for the ticker: fetch it first."""


@dataclass(frozen=True)
class Reported:
    """One figure or margin, for one period, with the page it can be checked on."""

    name: str
    value: Decimal | None  # None: missing, see missing_reason
    missing_reason: str | None
    unit: str | None
    concept: str | None
    period_start: date | None
    period_end: date
    # In financial_facts. But a margin with a value is in financial_ratios, and total debt with the
    # concept "calculated by Fathom" in debt_totals, also if it is hidden.
    row_id: int
    form: str
    filed_date: date
    available_at: datetime
    url: str
    label: str | None  # must be shown with the value if there is one
    notes: tuple[str, ...] = ()  # the same
    source_rows: tuple[int, ...] = ()  # of a calculated total: its two rows in financial_facts


@dataclass(frozen=True)
class Report:
    """The newest annual or quarterly report that was public."""

    form: str
    filed_date: date
    period_end: date | None
    url: str


@dataclass(frozen=True)
class Latest:
    """What the newest report says about a figure or margin.

    `rows` are only from the period that report is about: often two, the quarter and the year so
    far. If none of them has a value, `missing_reason` says why, and `last_known` has the newest
    earlier value, to be shown only together with its own period.
    """

    report: Report | None
    rows: list[Reported]
    missing_reason: str | None = None
    last_known: list[Reported] = field(default_factory=list)


def figure_history(reader: Reader, ticker: str, figure: Figure) -> list[Reported]:
    """The newest version of the figure for every period, newest period first.

    A quarter, the year so far and a full year are separate rows: look at period_start. An empty
    list means that nothing was known at that moment, not that the company has none.

    Only what companies reported. For total debt, total_debt_history also has the sums Fathom made.
    """
    ciks = _ciks(reader, ticker)
    empty = _all_zero(reader, ciks)
    splits = _splits(reader, ticker, ciks) if figure in EPS else []
    found = []
    for row, source, passed in _newest_versions(reader, ciks, figure):
        notes = [
            f"the {later.form} of {later.filed_date} is doubtful about it: {doubt.missing_reason}"
            for doubt, later in passed
        ]
        if row.accession_number in empty:
            notes.append(ALL_ZERO)
        if figure in EPS:
            notes.append(AS_FILED)
            notes += [
                f"since the filing: {_ratio(split.value)} split on {split.action_date}"
                for split in splits
                if split.action_date > source.filed_date
            ]
        found.append(
            _reported(
                reader, row.figure, row, source, row.missing_reason, row.unit, row.concept, notes
            )
        )
    return _newest_first(found)


def total_debt_history(reader: Reader, ticker: str) -> list[Reported]:
    """The total debt for every day, newest first: the reported total if any filing gives one,
    otherwise the sum of the two parts. A sum has the label "calculated by Fathom"."""
    ciks = _ciks(reader, ticker)
    reported = {row.period_end: row for row, *_ in _newest_versions(reader, ciks, Figure.DEBT)}
    calculated = _calculated_totals(reader, ticker, ciks, reported, _all_zero(reader, ciks))
    others = figure_history(reader, ticker, Figure.DEBT)
    kept = [row for row in others if row.period_end not in calculated]
    return _newest_first(kept + list(calculated.values()))


def _calculated_totals(
    reader: Reader,
    ticker: str,
    ciks: tuple[str, ...],
    reported: dict[date, FinancialFact],
    empty: set[str],
) -> dict[date, Reported]:
    """The total debt that Fathom added up, for every day without a reported one.

    Not if a doubt about the total came later than the sum. If one of the two parts is doubtful now,
    the total is missing. If a later filing gives another value for one of them, it is named.
    """
    total, filing = reader.rows(DebtTotal), reader.rows(Filing)
    current, noncurrent = reader.rows(FinancialFact), reader.rows(FinancialFact)
    query = newest_version(total, total.period_end).where(total.cik.in_(ciks))
    query = query.join(current, current.id == total.current_id)
    query = query.join(noncurrent, noncurrent.id == total.noncurrent_id)
    query = _with_filing(query, current, filing).add_columns(current, noncurrent)
    newest_parts = {
        figure: {row.period_end: row for row in figure_history(reader, ticker, figure)}
        for figure in PARTS
    }
    found = {}
    for row, source, *parts in reader.session.execute(query):
        day = row.period_end
        other = reported.get(day)
        if other is not None and (
            other.value is not None or (other.concept and _became_known(other) > _became_known(row))
        ):
            continue
        first, second = parts
        notes = [
            f"{CALCULATED}: {_plain(first.value)} ({first.concept}) + "
            f"{_plain(second.value)} ({second.concept}). {LEASES}"
        ]
        if source.accession_number in empty:
            notes.append(ALL_ZERO)
        if other is not None and other.concept and other.accession_number == first.accession_number:
            notes.append(f"another reading of this report was {other.missing_reason}")
        reason = None
        for figure, used in zip(PARTS, parts, strict=True):
            now = newest_parts[figure].get(day)
            if now is None:
                continue
            notes += [f"{figure}: {note}" for note in now.notes if note != ALL_ZERO]
            if now.value == used.value:
                continue
            if now.value is None:
                reason = reason or f"{figure}: {now.missing_reason}"
            notes.append(
                f"made from figures filed on {source.filed_date}; the {now.form} of "
                f"{now.filed_date} gives another {figure}"
            )
        made = _reported(reader, Figure.DEBT, row, source, reason, row.unit, CALCULATED, notes)
        found[day] = replace(
            made,
            value=None if reason else row.value,
            notes=() if reason else made.notes,
            label=f"{CALCULATED}. {reader.label}" if reader.label else CALCULATED,
            source_rows=(first.id, second.id),
        )
    return found


def _became_known(row: FinancialFact | DebtTotal) -> tuple[datetime, datetime]:
    return row.available_at, row.stored_at


def _plain(value: Decimal) -> str:
    """9924000000.000000 -> 9,924,000,000"""
    text = f"{value:,f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


Version = tuple[FinancialFact, Filing]


def _newest_versions(
    reader: Reader, ciks: tuple[str, ...], figure: Figure
) -> Iterator[tuple[FinancialFact, Filing, list[Version]]]:
    """For every period the version that counts, and the doubts that were passed over for it.

    The newest first, as in as_of.newest_version. The rules for doubts are why this isn't
    as_of.newest_facts:
    - a doubt hides an earlier value of the same filing, which was read again, or one that another
      filing gave under the same label. A value under another label isn't touched by it;
    - "missing", without a label, counts only if nothing else is known for the same end.
    """
    fact, filing = reader.rows(FinancialFact), reader.rows(Filing)
    query = select(fact).where(fact.cik.in_(ciks), fact.figure == figure)
    query = query.order_by(fact.available_at.desc(), fact.stored_at.desc(), fact.id.desc())
    periods: dict[tuple, list[Version]] = defaultdict(list)
    lacking: dict[date, Version] = {}
    for row, source in reader.session.execute(_with_filing(query, fact, filing)):
        if row.concept is None:
            lacking.setdefault(row.period_end, (row, source))
        else:
            periods[row.period_start, row.period_end].append((row, source))
    for versions in periods.values():
        doubts = list(takewhile(lambda version: version[0].value is None, versions))
        value = next(iter(versions[len(doubts) :]), None)
        if value and not any(_hides(doubt, value[0]) for doubt, _ in doubts):
            yield *value, doubts
        else:
            yield *versions[0], []
    known = {end for _, end in periods}
    for end, version in lacking.items():
        if end not in known:
            yield *version, []


def _hides(doubt: FinancialFact, value: FinancialFact) -> bool:
    return (
        doubt.accession_number == value.accession_number
        or doubt.concept == DOUBTFUL + value.concept
    )


def latest_figure(reader: Reader, ticker: str, figure: Figure) -> Latest:
    """What the newest report says about the figure. Never an older value in its place."""
    return _in_newest_report(reader, ticker, figure_history(reader, ticker, figure))


def latest_total_debt(reader: Reader, ticker: str) -> Latest:
    """The total debt in the newest report, added up by Fathom if the report gives only the two
    parts. See total_debt_history."""
    return _in_newest_report(reader, ticker, total_debt_history(reader, ticker))


def _in_newest_report(reader: Reader, ticker: str, history: list[Reported]) -> Latest:
    report, end = _newest_report(reader, _ciks(reader, ticker))
    if report is None:
        return Latest(None, [], "no annual or quarterly report was known yet")
    if end is None:
        reason = f"the SEC has no figures from this report, the {report.form} of "
        return _latest(report, None, history, reason + f"{report.filed_date}")
    return _latest(report, end, history, "the newest report doesn't give it")


def margin_history(reader: Reader, ticker: str, margin: Margin) -> list[Reported]:
    """The same as figure_history. The link is that of the filing both figures come from.

    Two filings are never mixed. So if a later one restated only one of the figures, the margin
    stays as it was, with a note. If one of them is doubtful now, the margin is missing.
    """
    ratio, filing = reader.rows(FinancialRatio), reader.rows(Filing)
    top, bottom = reader.rows(FinancialFact), reader.rows(FinancialFact)
    query = newest_version(ratio, ratio.period_start, ratio.period_end)
    query = query.where(ratio.cik.in_(_ciks(reader, ticker)), ratio.ratio == margin)
    query = query.join(top, top.id == ratio.numerator_id)
    query = query.join(bottom, bottom.id == ratio.denominator_id)
    query = _with_filing(query, top, filing).add_columns(top.value, bottom.value)

    figures = (Figure.REVENUE, NUMERATORS[margin])
    newest = {
        figure: {
            (row.period_start, row.period_end): row
            for row in figure_history(reader, ticker, figure)
        }
        for figure in figures
    }
    found = {
        period: replace(row, name=margin, missing_reason=f"{figure}: {row.missing_reason}")
        for figure in figures
        for period, row in newest[figure].items()
        if row.value is None and row.period_start
    }
    for row, source, profit, revenue in reader.session.execute(query):
        period = (row.period_start, row.period_end)
        if period in found:
            continue
        notes = [
            f"made from figures filed on {source.filed_date}; the {now.form} of {now.filed_date} "
            f"gives another {figure}"
            for figure, used in zip(figures, (revenue, profit), strict=True)
            if (now := newest[figure].get(period)) and now.value != used
        ]
        found[period] = _reported(reader, margin, row, source, None, None, None, notes)
    return _newest_first(list(found.values()))


def latest_margin(reader: Reader, ticker: str, margin: Margin) -> Latest:
    """The margin for the period of the newest report, or why there is none."""
    history = margin_history(reader, ticker, margin)
    report, end = _newest_report(reader, _ciks(reader, ticker))
    reason = (
        f"revenue and {NUMERATORS[margin]} aren't given for the same period and currency, "
        "or revenue isn't above zero"
    )
    for figure in (Figure.REVENUE, NUMERATORS[margin]):
        latest = latest_figure(reader, ticker, figure)
        if latest.missing_reason:
            reason = f"{figure}: {latest.missing_reason}"
            break
    return _latest(report, end, history, reason)


def _latest(
    report: Report | None, end: date | None, history: list[Reported], reason: str
) -> Latest:
    rows = [row for row in history if row.period_end == end]
    if any(row.value is not None for row in rows):
        return Latest(report, rows)
    if rows:
        reason = rows[0].missing_reason or reason
    before = end or (report.period_end if report else None)
    older = [
        row
        for row in history
        if row.value is not None and (before is None or row.period_end < before)
    ]
    last_known = [row for row in older if row.period_end == older[0].period_end]
    return Latest(report, rows, reason, last_known)


def _newest_report(reader: Reader, ciks: tuple[str, ...]) -> tuple[Report | None, date | None]:
    """The newest report, and the end of the period it is about as its figures have it. None for
    the end if the SEC has no figures from it."""
    filing, fact = reader.rows(Filing), reader.rows(FinancialFact)
    newest = reader.session.scalar(
        select(filing)
        .where(filing.cik.in_(ciks), filing.form.in_(ANNUAL_OR_QUARTERLY))
        # Older reports are stored without the period they are about.
        .order_by(
            func.coalesce(filing.period_end, filing.filed_date).desc(), filing.available_at.desc()
        )
        .limit(1)
    )
    if newest is None:
        return None, None
    day = report_day(newest.period_end, newest.filed_date)
    report = Report(newest.form, newest.filed_date, day, newest.url)
    query = select(fact.figure, fact.period_end).where(
        fact.cik == newest.cik, fact.accession_number == newest.accession_number
    )
    dated = reader.session.execute(query.distinct()).all()
    if day:
        return report, period_about(day, dated)
    ends = Counter(end for _, end in dated)
    return report, max(ends, key=lambda end: (ends[end], end), default=None)


def _all_zero(reader: Reader, ciks: tuple[str, ...]) -> set[str]:
    """The filings in which every figure is zero."""
    fact = reader.rows(FinancialFact)
    query = select(fact.accession_number).where(fact.cik.in_(ciks), fact.value.is_not(None))
    query = query.group_by(fact.accession_number).having(func.bool_and(fact.value == 0))
    return set(reader.session.scalars(query))


def _splits(reader: Reader, ticker: str, ciks: tuple[str, ...]) -> list[CorporateActionLog]:
    names = {name for c in TICKER_CHANGES if c.cik in ciks for name in (c.old, c.new)} | {ticker}
    query = select(CorporateActionLog).where(
        CorporateActionLog.ticker.in_(names),
        CorporateActionLog.action_type == "split",
        CorporateActionLog.action_date <= _day(reader),
    )
    if isinstance(reader, LiveReader):
        query = query.where(CorporateActionLog.detected_at <= reader.at)
    return list(reader.session.scalars(query.order_by(CorporateActionLog.action_date)))


def _ratio(value: Decimal) -> str:
    """8 -> 8-for-1, 1.5 -> 3-for-2, 0.1 -> 1-for-10."""
    shares = Fraction(value).limit_denominator(1000)
    return f"{shares.numerator}-for-{shares.denominator}"


def _day(reader: Reader) -> date:
    return reader.at.astimezone(NEW_YORK).date()


def _ciks(reader: Reader, ticker: str) -> tuple[str, ...]:
    """The company's number, and an earlier one that its older reports are under."""
    cik = company_number(reader.session, ticker, _day(reader))
    if cik is None:
        raise UnknownCompany(ticker)
    return numbers(cik)


def _with_filing(query: Select, fact: type[FinancialFact], filing: type[Filing]) -> Select:
    same = and_(filing.cik == fact.cik, filing.accession_number == fact.accession_number)
    return query.join(filing, same).add_columns(filing)


def _reported(reader, name, row, filing, missing_reason, unit, concept, notes) -> Reported:
    return Reported(
        name=name,
        value=row.value,
        missing_reason=missing_reason,
        unit=unit,
        concept=concept,
        period_start=getattr(row, "period_start", None),  # a total is for one day
        period_end=row.period_end,
        row_id=row.id,
        form=filing.form,
        filed_date=filing.filed_date,
        available_at=row.available_at,
        url=filing.url,
        label=reader.label,
        notes=tuple(notes),
    )


def _newest_first(rows: list[Reported]) -> list[Reported]:
    return sorted(rows, key=lambda r: (r.period_end, r.period_start or date.min), reverse=True)
