"""Which company a ticker means. The SEC's own number stays the same when the ticker changes, but
not when a new parent company takes the old one's place."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from data_sources.as_of import company_number
from data_sources.client import Answer


@dataclass(frozen=True)
class TickerChange:
    old: str
    new: str
    cik: str
    name: str
    first_day: date  # the first day of trading under the new ticker
    source: str


# The SEC lists only current tickers, so a former one has to be written down here, with its source.
TICKER_CHANGES = (
    TickerChange(
        old="PSKY",
        new="SKYD",
        cik="0002041610",
        name="Skydance Corp",
        first_day=date(2026, 10, 6),
        source="https://www.sec.gov/Archives/edgar/data/2041610/000110465926113913/"
        "tm2626659d7_ex99-1.htm",
    ),
)


@dataclass(frozen=True)
class EarlierNumber:
    ticker: str  # to read this list by; the numbers decide
    cik: str
    earlier_cik: str
    first_day: date  # reports filed before this day count from the earlier number
    source: str  # the new company's first filing (8-K12B), which names it as the successor


# The SEC doesn't link the two. The filings name the old company, and Sysco's gives both numbers.
# For the others the earlier number was matched by name and by its reports.
EARLIER_NUMBERS = (
    EarlierNumber(
        ticker="XOM",
        cik="0002115436",
        earlier_cik="0000034088",
        first_day=date(2026, 7, 1),
        source="https://www.sec.gov/Archives/edgar/data/2115436/000119312526291990/"
        "d71068d8k12b.htm",
    ),
    EarlierNumber(
        ticker="BLK",
        cik="0002012383",
        earlier_cik="0001364742",
        first_day=date(2024, 10, 1),
        source="https://www.sec.gov/Archives/edgar/data/2012383/000119312524229601/"
        "d856271d8k12b.htm",
    ),
    EarlierNumber(
        ticker="SYY",
        cik="0002134688",
        earlier_cik="0000096021",
        first_day=date(2026, 12, 15),
        source="https://www.sec.gov/Archives/edgar/data/2134688/000110465926137625/"
        "tm2631345d27_8k12b.htm",
    ),
)


def earlier_number(cik: str) -> EarlierNumber | None:
    return next((change for change in EARLIER_NUMBERS if change.cik == cik), None)


def numbers(cik: str) -> tuple[str, ...]:
    """The company's number, and the earlier one if it had another."""
    earlier = earlier_number(cik)
    return (cik, earlier.earlier_cik) if earlier else (cik,)


@dataclass(frozen=True)
class CompanyFound:
    cik: str
    rows: list[dict[str, Any]]  # to store in companies; empty if the number was already known


def find_company(
    ticker: str, listed: Answer | None, session_factory: sessionmaker[Session]
) -> CompanyFound | None:
    """`listed` is the SEC's ticker list, or None if it is unavailable: then only what is already
    stored can help. None means the ticker is unknown."""
    if listed:
        by_ticker = {row["ticker"]: row for row in listed.data.values()}
        former = next((c for c in TICKER_CHANGES if c.old == ticker), None)
        if ticker in by_ticker:
            cik = f"{int(by_ticker[ticker]['cik_str']):010d}"
            return CompanyFound(cik, _rows(ticker, cik, by_ticker[ticker]["title"], listed))
        if former:
            return CompanyFound(former.cik, _rows(ticker, former.cik, former.name, listed))
    with session_factory() as session:
        stored = company_number(session, ticker, datetime.now(tz=UTC).date())
    return CompanyFound(stored, []) if stored else None


def _rows(ticker: str, cik: str, name: str, listed: Answer) -> list[dict[str, Any]]:
    """The company under this ticker and its other known ones, and who had the ticker before."""

    def row(
        ticker: str, cik: str, name: str, valid_from: date | None, valid_to: date | None
    ) -> dict[str, Any]:
        return {
            "ticker": ticker,
            "cik": cik,
            "name": name,
            "valid_from": valid_from,
            "valid_to": valid_to,
            # The list has no dates: it says what is true at the moment of the download.
            "available_at": listed.fetched_at,
            "fetched_at": listed.fetched_at,
            "fetch_id": listed.fetch_id,
        }

    def until_the_change(change: TickerChange) -> dict[str, Any]:
        last_day = change.first_day - timedelta(days=1)
        return row(change.old, change.cik, change.name, None, last_day)

    known = [change for change in TICKER_CHANGES if change.cik == cik]
    rows = [until_the_change(c) for c in known]
    rows += [row(c.new, cik, c.name, c.first_day, None) for c in known]
    if ticker not in {stored["ticker"] for stored in rows}:
        # A former ticker that now belongs to another company can't have done so before the change.
        before = next((c for c in TICKER_CHANGES if c.old == ticker), None)
        rows.append(row(ticker, cik, name, before.first_day if before else None, None))
        if before:
            rows.append(until_the_change(before))
    return rows
