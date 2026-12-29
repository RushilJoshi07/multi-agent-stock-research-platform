"""Download companies' filings and figures from the SEC and store them.

Each company is downloaded first and then stored in one short transaction of its own. Nothing is
ever overwritten, so running it again only adds what is new.
"""

import logging
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from data_sources.client import Answer, NotFound, SourceUnavailable
from data_sources.edgar.client import TICKER_LIST, EdgarClient
from data_sources.edgar.companies import find_company
from data_sources.edgar.figures import (
    ALL_ZERO,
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
    """Every ticker asked for is in exactly one of the four."""

    stored: dict[str, Stored] = field(default_factory=dict)
    not_covered: dict[str, str] = field(default_factory=dict)
    unavailable: dict[str, str] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)  # the kind of error; details in the log


def fetch_financials(
    tickers: Iterable[str], session_factory: sessionmaker[Session], client: EdgarClient
) -> FetchSummary:
    summary = FetchSummary()
    try:
        listed, no_list = client.tickers(), ""
    except SourceUnavailable as exc:
        listed, no_list = None, str(exc)

    for ticker in dict.fromkeys(ticker.strip().upper() for ticker in tickers):
        try:
            found = find_company(ticker, listed, session_factory)
            if found:
                submissions = client.submissions(found.cik)
                facts = _facts(client, found.cik)
                with session_factory.begin() as session:
                    stored = store_company(session, found.cik, found.rows, submissions, facts)
                summary.stored[ticker] = stored
            elif listed:
                reason = "the SEC's list has no such ticker"
                client.lists.record_not_covered(TICKER_LIST, {"ticker": ticker}, reason)
                summary.not_covered[ticker] = reason
            else:
                summary.unavailable[ticker] = no_list
        except SourceUnavailable as exc:
            summary.unavailable[ticker] = str(exc)
        except Exception as exc:
            # Anything else: an odd answer, or one the database refuses. It must not stop the other
            # companies, so it is named, counted and makes the command fail.
            logger.exception("%s: the SEC's answer could not be stored", ticker)
            summary.failed[ticker] = type(exc).__name__
    return summary


def _facts(client: EdgarClient, cik: str) -> Answer | None:
    try:
        return client.facts(cik)
    except NotFound:
        return None  # a new company that hasn't reported yet


def store_company(
    session: Session,
    cik: str,
    companies: list[dict[str, Any]],
    submissions: Answer,
    facts: Answer | None,
) -> Stored:
    # Two runs at once would both see "not stored yet".
    session.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"edgar {cik}"))))
    stored = Stored()
    _add_companies(session, companies)

    listed = read_filings(submissions.data)
    stated = by_filing(facts.data) if facts else {}
    _skip_unlisted(session, cik, listed, stated, stored)
    read = {number: read_filing(filing) for number, filing in stated.items()}
    filings = _add_filings(session, cik, listed, submissions, stated, read, facts, stored)
    if facts is None:
        stored.notes.append("the SEC has no figures for this company yet")
        return stored

    rows: dict[str, list[FactRead]] = {}
    for number, (found, doubts) in read.items():
        end = None
        if number in listed and listed[number].form in ANNUAL_OR_QUARTERLY:
            dated = [(f.figure, f.period_end) for f in found]
            dated += [(figure, day) for figure, (_, day) in doubts]
            end = period_about(listed[number].period_end, dated)
        # Not for an amendment: it often repeats only a part, so what it leaves out isn't missing.
        rows[number] = found + missing_figures(found, doubts, end)
        if found and all(fact.value == 0 for fact in found):
            stored.notes.append(f"{number}: {ALL_ZERO}")
        for (figure, (start, day)), doubt in doubts.items():
            period = f"{start} to {day}" if start else f"{day}"
            stored.notes.append(f"{number}: {figure} for {period} left out: {doubt.reason}")
    _note_reports_without_figures(listed, read, stored)

    kept = _add_facts(session, cik, rows, filings, facts, stored)
    _add_margins(session, cik, kept, stored)
    return stored


def _add_companies(session: Session, companies: list[dict[str, Any]]) -> None:
    # The former owner of a ticker can be stored by another company's run at the same time.
    if companies:
        session.execute(insert(Company).values(companies).on_conflict_do_nothing())


def _skip_unlisted(
    session: Session,
    cik: str,
    listed: dict[str, FilingRead],
    stated: dict[str, FilingFacts],
    stored: Stored,
) -> None:
    """Leave out a filing that the list should have but doesn't have yet. Rows are never changed, so
    stored now, without its time, it would never get it."""
    oldest = min((filing.filed_date for filing in listed.values()), default=None)
    known = set(session.scalars(select(Filing.accession_number).where(Filing.cik == cik)))
    for number in stated.keys() - listed.keys() - known:
        if oldest and stated[number].filed_date > oldest:
            del stated[number]
            stored.notes.append(f"{number}: skipped this time, not in the SEC's filing list yet")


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
    for number, (found, doubts) in read.items():
        if (found or doubts) and number not in wanted:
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


def _note_reports_without_figures(
    listed: dict[str, FilingRead], read: dict[str, tuple], stored: Stored
) -> None:
    """Only those newer than the newest report with figures: before 2009 there were none."""
    reports = [f for f in listed.values() if f.form in ANNUAL_OR_QUARTERLY]
    with_figures = [f.filed_date for f in reports if f.accession_number in read]
    newest = max(with_figures, default=None)
    if newest is None:
        stored.notes.append("the SEC has no figures from any annual or quarterly report")
    for filing in reports:
        if newest and filing.filed_date > newest:
            stored.notes.append(
                f"{filing.accession_number}: the SEC has no figures yet from this {filing.form} "
                f"of {filing.filed_date}"
            )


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
    same: dict[tuple, list[FinancialFact]] = defaultdict(list)
    for row in known.values():
        same[row.accession_number, row.figure, row.period_start, row.period_end].append(row)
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
                if fact.concept and value is None:
                    stored.notes += [
                        f"{number}: {fact.figure} up to {fact.period_end}: the stored value "
                        f"{old.value} is now doubtful"
                        for old in same[key[:-1]]
                        if old.value is not None
                    ]
            elif row.value != value:
                # The same filing can't say something else later. Kept as first read, and named.
                stored.notes.append(
                    f"{number}: {fact.figure} up to {fact.period_end} is now {value} at the SEC, "
                    f"stored is {row.value}"
                )
            elif fact.concept:
                # Read as before, but another reading of it came in between. Rows are never added
                # twice, so the later one stays the one that counts.
                last = max(same[key[:-1]], key=lambda other: (other.stored_at, other.id))
                if last is not row:
                    stored.notes.append(
                        f"{number}: {fact.figure} up to {fact.period_end}: read as {value}, but "
                        f"{last.value} ({last.concept}) was stored later and still shown"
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
