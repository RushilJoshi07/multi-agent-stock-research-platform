"""Which company a ticker means. The SEC's own number stays the same when the ticker changes."""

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
