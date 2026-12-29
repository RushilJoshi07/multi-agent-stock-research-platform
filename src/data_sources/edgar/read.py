"""What a company reported, as known at the reader's moment.

A reader (as_of.LiveReader or BacktestReader) carries the moment, so nothing here can ask for later
data. Results from a BacktestReader must be shown with its label, and every result with its notes.
"""

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction

from sqlalchemy import Select, and_, exists, func, or_, select

from core.market_calendar import NEW_YORK
from data_pipeline.db.models import CorporateActionLog
from data_sources.as_of import BacktestReader, LiveReader, company_number, newest_version
from data_sources.edgar.companies import TICKER_CHANGES
from data_sources.edgar.figures import ALL_ZERO, period_about
from data_sources.edgar.filings import ANNUAL_OR_QUARTERLY
from data_sources.edgar.margins import NUMERATORS
from data_sources.formats import Figure, Margin
from data_sources.models import Filing, FinancialFact, FinancialRatio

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
    row_id: int  # in financial_facts, or financial_ratios for a margin
    form: str
    filed_date: date
    available_at: datetime
    url: str
    label: str | None  # must be shown with the value if there is one
    notes: tuple[str, ...] = ()  # the same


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
    """
    cik = _cik(reader, ticker)
    fact, given, filing = (reader.rows(t) for t in (FinancialFact, FinancialFact, Filing))
    # As as_of.newest_facts, with one difference: a doubtful value (missing, with the label it had)
    # stays visible for its own period, even if the year so far, with the same end, is fine.
    is_given = exists().where(
        given.cik == fact.cik,
        given.figure == fact.figure,
        given.period_end == fact.period_end,
        given.value.is_not(None),
    )
    query = newest_version(fact, fact.period_start, fact.period_end).where(
        fact.cik == cik,
        fact.figure == figure,
        or_(fact.value.is_not(None), fact.concept.is_not(None), ~is_given),
    )
    rows = reader.session.execute(_with_filing(query, fact, filing)).all()
    empty = _all_zero(reader, cik)
    splits = _splits(reader, ticker, cik) if figure in EPS else []
    found = []
    for row, source in rows:
        notes = [ALL_ZERO] if row.accession_number in empty else []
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


def latest_figure(reader: Reader, ticker: str, figure: Figure) -> Latest:
    """What the newest report says about the figure. Never an older value in its place."""
    report, end = _newest_report(reader, _cik(reader, ticker))
    history = figure_history(reader, ticker, figure)
    if report is None:
        return Latest(None, [], "no annual or quarterly report was known yet")
    if end is None:
        reason = f"the SEC has no figures from this report, the {report.form} of "
        return _latest(report, None, history, reason + f"{report.filed_date}")
    return _latest(report, end, history, "the newest report doesn't give it")


def margin_history(reader: Reader, ticker: str, margin: Margin) -> list[Reported]:
    """The same as figure_history. The link is that of the filing both figures come from."""
    ratio, fact, filing = (reader.rows(t) for t in (FinancialRatio, FinancialFact, Filing))
    query = newest_version(ratio, ratio.period_start, ratio.period_end)
    query = query.where(ratio.cik == _cik(reader, ticker), ratio.ratio == margin)
    query = query.join(fact, fact.id == ratio.numerator_id)
    rows = reader.session.execute(_with_filing(query, fact, filing)).all()
    return _newest_first([_reported(reader, r.ratio, r, f, None, None, None, []) for r, f in rows])


def latest_margin(reader: Reader, ticker: str, margin: Margin) -> Latest:
    """The margin for the period of the newest report, or why there is none."""
    history = margin_history(reader, ticker, margin)
    report, end = _newest_report(reader, _cik(reader, ticker))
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


def _newest_report(reader: Reader, cik: str) -> tuple[Report | None, date | None]:
    """The newest report, and the end of the period it is about as its figures have it. None for
    the end if the SEC has no figures from it."""
    filing, fact = reader.rows(Filing), reader.rows(FinancialFact)
    newest = reader.session.scalar(
        select(filing)
        .where(filing.cik == cik, filing.form.in_(ANNUAL_OR_QUARTERLY))
        # Older reports are stored without the period they are about.
        .order_by(
            func.coalesce(filing.period_end, filing.filed_date).desc(), filing.available_at.desc()
        )
        .limit(1)
    )
    if newest is None:
        return None, None
    report = Report(newest.form, newest.filed_date, newest.period_end, newest.url)
    query = select(fact.figure, fact.period_end).where(
        fact.cik == cik, fact.accession_number == newest.accession_number
    )
    dated = reader.session.execute(query.distinct()).all()
    if newest.period_end:
        return report, period_about(newest.period_end, dated)
    ends = Counter(end for _, end in dated)
    return report, max(ends, key=lambda end: (ends[end], end), default=None)


def _all_zero(reader: Reader, cik: str) -> set[str]:
    """The filings in which every figure is zero."""
    fact = reader.rows(FinancialFact)
    query = select(fact.accession_number).where(fact.cik == cik, fact.value.is_not(None))
    query = query.group_by(fact.accession_number).having(func.bool_and(fact.value == 0))
    return set(reader.session.scalars(query))


def _splits(reader: Reader, ticker: str, cik: str) -> list[CorporateActionLog]:
    names = {name for c in TICKER_CHANGES if c.cik == cik for name in (c.old, c.new)} | {ticker}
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


def _cik(reader: Reader, ticker: str) -> str:
    cik = company_number(reader.session, ticker, _day(reader))
    if cik is None:
        raise UnknownCompany(ticker)
    return cik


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
        period_start=row.period_start,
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
