"""Store today's S&P 500 members as a new snapshot.

The list comes from Wikipedia, which also gives S&P's own sector names. State Street's holdings file
for SPY, the fund that tracks the index, is a second opinion: differences are reported and never
settled automatically, because neither source is always right.
"""

import io
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from zipfile import BadZipFile

import pandas as pd
import requests
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from core.market_calendar import NEW_YORK
from data_pipeline.db.models import UniverseSnapshot
from data_pipeline.fetch.client import FetchError, retry_on_failure

WIKIPEDIA_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
SPY_HOLDINGS_URL = (
    "https://www.ssga.com/us/en/individual/library-content/products/fund-data/"
    "etfs/us/holdings-daily-us-en-spy.xlsx"
)
# Says nothing about who is asking.
HEADERS = {"User-Agent": "Mozilla/5.0 (research use)"}
TIMEOUT_S = 30

# The index is 500 companies by definition, and a few have two share classes. A shorter list means
# the page was damaged or its layout changed.
SP500_COMPANIES = 500
# Letters, then possibly one share-class letter (BRK-B). SPY's file also has rows for cash and for
# leftovers of mergers, such as "2602335D".
TICKER = re.compile(r"[A-Z]{1,5}(-[A-Z])?")
# The nightly job refreshes a list this old. The Phase 1 gate refuses one of seven days, and nothing
# runs between Saturday 07:30 and Monday 23:30. With four, there is always a day to spare.
REFRESH_AFTER = timedelta(days=4)
WIKIPEDIA_COLUMNS = {
    "Symbol": "ticker",
    "Security": "security_name",
    "GICS Sector": "gics_sector",
    "GICS Sub-Industry": "gics_sub_industry",
}


@dataclass(frozen=True)
class SnapshotSummary:
    snapshot_at: datetime
    members: list[str]
    only_wikipedia: list[str]
    only_spy: list[str]
    # Compared with the snapshot before this one. Empty if there was none.
    joined: list[str]
    left: list[str]


class SourcesDisagree(FetchError):
    pass


def list_age(now: datetime, session_factory: sessionmaker[Session]) -> timedelta | None:
    """How old the newest list is, in whole days, so a job that starts a few seconds earlier than
    last week still counts a week. None if there is no list."""
    with session_factory() as session:
        newest = session.scalar(select(func.max(UniverseSnapshot.snapshot_at)))
    if newest is None:
        return None
    return now.astimezone(NEW_YORK).date() - newest.astimezone(NEW_YORK).date()


def refresh_is_due(now: datetime, session_factory: sessionmaker[Session]) -> bool:
    """False if there is no list yet: the first one is taken by a person, who can look at it."""
    age = list_age(now, session_factory)
    return age is not None and age >= REFRESH_AFTER


def take_snapshot(
    now: datetime, session_factory: sessionmaker[Session], require_agreement: bool = False
) -> SnapshotSummary:
    """Fetch both sources and store the members under `now`. Earlier snapshots are never changed.

    Raises FetchError, having stored nothing, if either source fails or doesn't look right. With
    `require_agreement`, for when no person is looking, also if the two lists differ.
    """
    wikipedia = fetch_wikipedia_members()
    members = set(wikipedia["ticker"])
    spy = fetch_spy_tickers()
    if require_agreement and members != spy:
        raise SourcesDisagree(
            f"only on Wikipedia: {sorted(members - spy)}; only held by SPY: {sorted(spy - members)}"
        )

    with session_factory.begin() as session:
        previous = newest_members(session) or members
        session.add_all(
            UniverseSnapshot(snapshot_at=now, **row) for row in wikipedia.to_dict("records")
        )
    return SnapshotSummary(
        snapshot_at=now,
        members=sorted(members),
        only_wikipedia=sorted(members - spy),
        only_spy=sorted(spy - members),
        joined=sorted(members - previous),
        left=sorted(previous - members),
    )


def newest_members(session: Session) -> set[str]:
    """The tickers in the newest snapshot. Empty if there is none."""
    newest = select(func.max(UniverseSnapshot.snapshot_at)).scalar_subquery()
    return set(
        session.scalars(
            select(UniverseSnapshot.ticker).where(UniverseSnapshot.snapshot_at == newest)
        )
    )


def fetch_wikipedia_members() -> pd.DataFrame:
    """One row per member: ticker, security_name, gics_sector, gics_sub_industry."""
    page = _get(WIKIPEDIA_URL).text
    try:
        # The members are the first table on the page.
        table = pd.read_html(io.StringIO(page), flavor="lxml")[0]
    except ValueError as exc:
        raise FetchError(f"Wikipedia's page can't be read: {exc}") from exc
    absent = set(WIKIPEDIA_COLUMNS) - set(table.columns)
    if absent:
        raise FetchError(f"Wikipedia's table has no column {sorted(absent)}; its layout changed")

    table = table[list(WIKIPEDIA_COLUMNS)].rename(columns=WIKIPEDIA_COLUMNS)
    if table.isna().any(axis=None):
        raise FetchError("Wikipedia's table has an empty cell in a column Fathom stores")
    table["ticker"] = table["ticker"].map(_yahoo_spelling)

    odd = [ticker for ticker in table["ticker"] if not TICKER.fullmatch(ticker)]
    twice = sorted(set(table["ticker"][table["ticker"].duplicated()]))
    if odd or twice:
        raise FetchError(f"Wikipedia's table has odd tickers {odd} or repeated ones {twice}")
    if len(table) < SP500_COMPANIES:
        raise FetchError(f"Wikipedia's table has {len(table)} members, not {SP500_COMPANIES}")
    return table


def fetch_spy_tickers() -> set[str]:
    """The tickers SPY holds, without cash and leftovers."""
    file = _get(SPY_HOLDINGS_URL).content
    try:
        # Four title rows, then the header.
        table = pd.read_excel(io.BytesIO(file), skiprows=4)
    except (ValueError, BadZipFile) as exc:
        raise FetchError(f"State Street's file is not a readable spreadsheet: {exc}") from exc
    if "Ticker" not in table.columns:
        raise FetchError("State Street's file has no Ticker column; its layout changed")
    tickers = {_yahoo_spelling(str(value)) for value in table["Ticker"].dropna()}
    held = {ticker for ticker in tickers if TICKER.fullmatch(ticker)}
    if not held:
        raise FetchError("State Street's file lists no tickers")
    return held


def _yahoo_spelling(ticker: str) -> str:
    """Both sources write BRK.B where Yahoo wants BRK-B."""
    return ticker.strip().upper().replace(".", "-")


@retry_on_failure
def _request(url: str) -> requests.Response:
    response = requests.get(url, headers=HEADERS, timeout=TIMEOUT_S)
    response.raise_for_status()
    return response


def _get(url: str) -> requests.Response:
    try:
        return _request(url)
    except requests.RequestException as exc:
        raise FetchError(f"{url}: {exc}") from exc
