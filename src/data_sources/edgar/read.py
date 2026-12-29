"""What a company reported, as known at the reader's moment.

A reader (as_of.LiveReader or BacktestReader) carries the moment, so nothing here can ask for later
data. Results from a BacktestReader must be shown with its label.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Select, and_

from core.market_calendar import NEW_YORK
from data_sources.as_of import (
    BacktestReader,
    LiveReader,
    company_number,
    newest_facts,
    newest_version,
)
from data_sources.formats import Figure, Margin
from data_sources.models import Filing, FinancialFact, FinancialRatio

Reader = LiveReader | BacktestReader


class UnknownCompany(LookupError):
    """No company number is stored for the ticker: fetch it first."""


@dataclass(frozen=True)
class Reported:
    """One figure or margin, for one period, with the page it can be checked on."""

    name: str
    value: Decimal | None  # None: the company's newest report doesn't give it, see missing_reason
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


def figure_history(reader: Reader, ticker: str, figure: Figure) -> list[Reported]:
    """The newest version of the figure for every period, newest period first.

    A quarter, the year so far and a full year are separate rows: look at period_start. An empty
    list means that nothing was known at that moment, not that the company has none.
    """
    fact, query = newest_facts(reader)
    filing = reader.rows(Filing)
    query = query.where(fact.cik == _cik(reader, ticker), fact.figure == figure)
    rows = reader.session.execute(_with_filing(query, fact, filing)).all()
    return _newest_first(
        _reported(reader, fact.figure, fact, filing, fact.missing_reason, fact.unit, fact.concept)
        for fact, filing in rows
    )


def latest_figure(reader: Reader, ticker: str, figure: Figure) -> list[Reported]:
    """The rows for the newest period end: often two, the quarter and the year so far. Or one
    without a value, if the newest report doesn't give the figure."""
    rows = figure_history(reader, ticker, figure)
    return [row for row in rows if row.period_end == rows[0].period_end]


def margin_history(reader: Reader, ticker: str, margin: Margin) -> list[Reported]:
    """The same for a margin. Its link is that of the filing both figures come from."""
    ratio, fact, filing = (reader.rows(t) for t in (FinancialRatio, FinancialFact, Filing))
    query = newest_version(ratio, ratio.period_start, ratio.period_end)
    query = query.where(ratio.cik == _cik(reader, ticker), ratio.ratio == margin)
    query = query.join(fact, fact.id == ratio.numerator_id)
    rows = reader.session.execute(_with_filing(query, fact, filing)).all()
    return _newest_first(_reported(reader, r.ratio, r, f, None, None, None) for r, f in rows)


def _cik(reader: Reader, ticker: str) -> str:
    cik = company_number(reader.session, ticker, reader.at.astimezone(NEW_YORK).date())
    if cik is None:
        raise UnknownCompany(ticker)
    return cik


def _with_filing(query: Select, fact: type[FinancialFact], filing: type[Filing]) -> Select:
    same = and_(filing.cik == fact.cik, filing.accession_number == fact.accession_number)
    return query.join(filing, same).add_columns(filing)


def _reported(reader, name, row, filing, missing_reason, unit, concept) -> Reported:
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
    )


def _newest_first(rows) -> list[Reported]:
    return sorted(rows, key=lambda r: (r.period_end, r.period_start or date.min), reverse=True)
