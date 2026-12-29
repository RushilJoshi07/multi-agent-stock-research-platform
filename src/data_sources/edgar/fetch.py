"""Download companies' filings and figures from the SEC and store them.

Each company is downloaded first and then stored in one short transaction of its own. Nothing is
ever overwritten, so running it again only adds what is new.
"""

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from data_sources.client import Answer, NotFound, SourceUnavailable
from data_sources.edgar.client import TICKER_LIST, EdgarClient
from data_sources.edgar.companies import find_company
from data_sources.edgar.figures import (
    FactRead,
    FilingFacts,
    by_filing,
    missing_figures,
    period_about,
    read_filing,
)
from data_sources.edgar.filings import (
    ANNUAL_OR_QUARTERLY,
    REPORTS,
    FilingRead,
    index_url,
    read_filings,
)
from data_sources.edgar.margins import margins
from data_sources.models import Company, Filing, FinancialFact, FinancialRatio

logger = logging.getLogger(__name__)

SIX_PLACES = Decimal("0.000001")  # as the database keeps them


@dataclass
class Stored:
    """What was added for one company, and what needs a look."""

    filings: int = 0
    facts: int = 0
    missing: int = 0
    margins: int = 0
    notes: list[str] = field(default_factory=list)


@dataclass
class FetchSummary:
    """Every ticker asked for is in exactly one of the three."""

    stored: dict[str, Stored] = field(default_factory=dict)
    not_covered: dict[str, str] = field(default_factory=dict)
    unavailable: dict[str, str] = field(default_factory=dict)


def fetch_financials(
    tickers: Iterable[str], session_factory: sessionmaker[Session], client: EdgarClient
) -> FetchSummary:
    summary = FetchSummary()
    try:
        listed, no_list = client.tickers(), ""
    except SourceUnavailable as exc:
        listed, no_list = None, str(exc)

    for ticker in dict.fromkeys(ticker.strip().upper() for ticker in tickers):
        found = find_company(ticker, listed, session_factory)
        if found is None and listed is None:
            summary.unavailable[ticker] = no_list
        elif found is None:
            reason = "the SEC's list has no such ticker"
            client.lists.record_not_covered(TICKER_LIST, {"ticker": ticker}, reason)
            summary.not_covered[ticker] = reason
        else:
            try:
                submissions = client.submissions(found.cik)
                facts = _facts(client, found.cik)
                with session_factory.begin() as session:
                    summary.stored[ticker] = store_company(
                        session, found.cik, found.rows, submissions, facts
                    )
            except SourceUnavailable as exc:
                summary.unavailable[ticker] = str(exc)
            except (KeyError, TypeError, ValueError) as exc:
                # One odd answer must not stop the other companies.
                logger.exception("%s: the SEC's answer could not be read", ticker)
                summary.unavailable[ticker] = f"the answer could not be read ({type(exc).__name__})"
    return summary


def _facts(client: EdgarClient, cik: str) -> Answer | None:
    try:
        return client.facts(cik)
    except NotFound:
        return None  # a new company that hasn't reported yet


def store_company(
    session: Session,
    cik: str,
    companies: list[Company],
    submissions: Answer,
    facts: Answer | None,
) -> Stored:
    # Two runs at once would both see "not stored yet".
    session.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"edgar {cik}"))))
    stored = Stored()
    _add_companies(session, cik, companies)

    listed = read_filings(submissions.data)
    stated = by_filing(facts.data) if facts else {}
    read = {number: read_filing(filing) for number, filing in stated.items()}
    filings = _add_filings(session, cik, listed, submissions, stated, read, facts, stored)
    if facts is None:
        stored.notes.append("the SEC has no figures for this company yet")
        return stored

    # A new list, so that a second look at the same answer doesn't find the rows twice.
    rows = {number: list(found) for number, (found, _) in read.items()}
    newest = _newest_report(listed, stated, stored)
    if newest:
        end = period_about(listed[newest].period_end, stated[newest].ends)
        if end is None:
            stored.notes.append(f"{newest}: it isn't clear which period it is about")
        else:
            rows[newest] += missing_figures(*read[newest], end)
    for number, (_, doubts) in read.items():
        for (figure, (start, end)), reason in doubts.items():
            period = f"{start} to {end}" if start else f"{end}"
            stored.notes.append(f"{number}: {figure} for {period} left out: {reason}")

    kept = _add_facts(session, cik, rows, filings, facts, stored)
    _add_margins(session, cik, kept, stored)
    return stored


def _add_companies(session: Session, cik: str, companies: list[Company]) -> None:
    known = {
        (row.ticker, row.valid_from, row.valid_to)
        for row in session.scalars(select(Company).where(Company.cik == cik))
    }
    session.add_all(
        row for row in companies if (row.ticker, row.valid_from, row.valid_to) not in known
    )
    session.flush()


def _add_filings(
    session: Session,
    cik: str,
    listed: dict[str, FilingRead],
    submissions: Answer,
    stated: dict[str, FilingFacts],
    read: dict[str, tuple],
    facts: Answer | None,
    stored: Stored,
) -> dict[str, Filing]:
    """The company's reports, and any other filing that a figure comes from."""
    wanted = {number: (f, submissions) for number, f in listed.items() if f.form in REPORTS}
    for number, (found, _) in read.items():
        if found and number not in wanted:
            filing = stated[number]
            older = FilingRead(number, filing.form, filing.filed_date, None, None)
            wanted[number] = (listed[number], submissions) if number in listed else (older, facts)
    filings = {
        row.accession_number: row
        for row in session.scalars(select(Filing).where(Filing.cik == cik))
    }
    for number, (filing, answer) in wanted.items():
        if number in filings:
            continue
        filings[number] = Filing(
            cik=cik,
            accession_number=number,
            form=filing.form,
            filed_date=filing.filed_date,
            accepted_at=filing.accepted_at,
            period_end=filing.period_end,
            url=index_url(cik, number),
            available_at=filing.available_at,
            fetched_at=answer.fetched_at,
            fetch_id=answer.fetch_id,
        )
        session.add(filings[number])
        stored.filings += 1
    session.flush()
    return filings


def _newest_report(
    listed: dict[str, FilingRead], stated: dict[str, FilingFacts], stored: Stored
) -> str | None:
    """The newest annual or quarterly report that has figures. Not an amendment: that often repeats
    only a part, so a figure it leaves out isn't missing."""
    reports = [f for f in listed.values() if f.form in ANNUAL_OR_QUARTERLY]
    reports.sort(key=lambda f: (f.period_end or f.filed_date, f.filed_date), reverse=True)
    found = next((f for f in reports if f.accession_number in stated), None)
    if found is None:
        stored.notes.append("the SEC has no figures from any annual or quarterly report")
        return None
    for filing in reports[: reports.index(found)]:
        stored.notes.append(
            f"{filing.accession_number}: the SEC has no figures yet from this {filing.form} "
            f"of {filing.filed_date}"
        )
    return found.accession_number


def _add_facts(
    session: Session,
    cik: str,
    rows: dict[str, list[FactRead]],
    filings: dict[str, Filing],
    answer: Answer,
    stored: Stored,
) -> list[FinancialFact]:
    """The stored row of every figure in `rows`, new or not."""
    known = {
        (row.accession_number, row.figure, row.period_start, row.period_end, row.concept): row
        for row in session.scalars(select(FinancialFact).where(FinancialFact.cik == cik))
    }
    kept = []
    for number, facts in rows.items():
        for fact in facts:
            key = (number, fact.figure, fact.period_start, fact.period_end, fact.concept)
            value = None if fact.value is None else fact.value.quantize(SIX_PLACES)
            row = known.get(key)
            if row is None:
                row = FinancialFact(
                    cik=cik,
                    accession_number=number,
                    figure=fact.figure,
                    value=value,
                    missing_reason=fact.missing_reason,
                    unit=fact.unit,
                    concept=fact.concept,
                    period_start=fact.period_start,
                    period_end=fact.period_end,
                    # When the filing was public, not when the SEC added it to this list.
                    available_at=filings[number].available_at,
                    fetched_at=answer.fetched_at,
                    fetch_id=answer.fetch_id,
                )
                session.add(row)
                stored.facts += value is not None
                stored.missing += value is None
            elif row.value != value:
                # The same filing can't say something else later. Kept as first read, and named.
                stored.notes.append(
                    f"{number}: {fact.figure} up to {fact.period_end} is now {value} at the SEC, "
                    f"stored is {row.value}"
                )
            kept.append(row)
    session.flush()
    return kept


def _add_margins(session: Session, cik: str, facts: list[FinancialFact], stored: Stored) -> None:
    known = {
        (row.ratio, row.numerator_id, row.denominator_id)
        for row in session.scalars(select(FinancialRatio).where(FinancialRatio.cik == cik))
    }
    new = [r for r in margins(facts) if (r.ratio, r.numerator_id, r.denominator_id) not in known]
    session.add_all(new)
    session.flush()
    stored.margins = len(new)
