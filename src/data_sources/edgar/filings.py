"""The company's reports: which there are, when each became public, and where to read it."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from core.market_calendar import NEW_YORK
from data_sources.as_of import end_of_day

ANNUAL_OR_QUARTERLY = frozenset({"10-K", "10-Q", "10-KT", "10-QT", "20-F", "40-F"})
REPORTS = ANNUAL_OR_QUARTERLY | {f"{form}/A" for form in ANNUAL_OR_QUARTERLY}
# Kept only if a figure comes from it: a company sometimes restates old years in one. Other forms
# are left out. A proxy statement (DEF 14A) repeats net income, and would pass for a restatement.
FIGURES_FROM = REPORTS | {"8-K", "8-K/A"}


@dataclass(frozen=True)
class FilingRead:
    accession_number: str
    form: str
    filed_date: date
    accepted_at: datetime | None
    period_end: date | None

    @property
    def available_at(self) -> datetime:
        return available_at(self.accepted_at, self.filed_date)


def available_at(accepted_at: datetime | None, filed_date: date) -> datetime:
    """When the world could read the filing.

    One sent after 17:30 in New York gets the next working day as its filing date, and is public
    only then. The hour isn't known, so it counts from the end of that day.
    """
    if accepted_at is None or filed_date > accepted_at.astimezone(NEW_YORK).date():
        return end_of_day(filed_date)
    return accepted_at


def read_filings(submissions: dict[str, Any]) -> dict[str, FilingRead]:
    """Every filing in the answer, of any form, by its number.

    Only the newest 1,000 (or a year, if that is more). Older ones are in extra files, 73 of them
    for JPM. Those are not fetched: an older filing counts from the end of its filing date, which is
    a few hours late and never early.
    """
    recent = submissions["filings"]["recent"]
    columns = ("accessionNumber", "form", "filingDate", "acceptanceDateTime", "reportDate")
    rows = zip(*(recent[name] for name in columns), strict=True)
    return {
        number: FilingRead(number, form, date.fromisoformat(filed), _moment(accepted), _day(period))
        for number, form, filed, accepted, period in rows
    }


def report_day(period_end: date | None, filed_date: date) -> date | None:
    """The SEC's date for the period, if it can be right. For some reports it is the day of filing,
    and no report can be written on the last day of its period."""
    return None if period_end == filed_date else period_end


def index_url(cik: str, accession_number: str) -> str:
    """The page on sec.gov that lists the filing's documents."""
    folder = f"{int(cik)}/{accession_number.replace('-', '')}"
    return f"https://www.sec.gov/Archives/edgar/data/{folder}/{accession_number}-index.html"


def _day(text: str | None) -> date | None:
    return date.fromisoformat(text) if text else None


def _moment(text: str | None) -> datetime | None:
    """The SEC gives UTC, with a Z. A time without a zone counts as unknown."""
    moment = datetime.fromisoformat(text) if text else None
    return moment if moment and moment.utcoffset() is not None else None
