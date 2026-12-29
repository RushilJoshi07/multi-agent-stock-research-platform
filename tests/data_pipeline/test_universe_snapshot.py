"""The S&P 500 snapshot: two sources, compared, stored as a new snapshot each time.

Both sources are hand-made in the real format, not captured: the Wikipedia page is in fixtures/, and
State Street's spreadsheet is built below so its rows can be read here.
"""

import io
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pytest
from fake_yahoo import FakeYahoo
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from data_pipeline import cli, universe_snapshot
from data_pipeline.db.models import PriceBar, UniverseSnapshot
from data_pipeline.fetch.client import FetchError
from data_pipeline.ingest.runner import DEFAULT_START, ingest_daily
from data_pipeline.ingest.upsert import upsert_metadata
from data_pipeline.universe import all_tickers
from data_pipeline.universe_snapshot import take_snapshot

Sessions = sessionmaker[Session]
PAGE = (Path(__file__).parent / "fixtures" / "wikipedia_sp500_handmade.html").read_text()
NOW = datetime(2026, 11, 16, 19, 0, tzinfo=UTC)


def holdings_file(tickers: list[str | None]) -> bytes:
    """State Street's layout as the old project recorded it: four title rows, a header, one row per
    holding, then blank rows and a disclaimer."""
    book = openpyxl.Workbook()
    sheet = book.active
    for title in ("Fund Name:", "Ticker Symbol:", "Holdings:", ""):
        sheet.append([title, "x"])
    sheet.append(["Name", "Ticker", "Identifier", "SEDOL", "Weight", "Sector", "Shares Held"])
    for ticker in tickers:
        sheet.append([f"{ticker} INC", ticker, "id", "sedol", 0.1, "-", 1])
    sheet.append([None])
    sheet.append(["Past performance is not a reliable indicator of future performance."])
    file = io.BytesIO()
    book.save(file)
    return file.getvalue()


class Web:
    """Answers `requests.get` for the two sources."""

    def __init__(self) -> None:
        self.page = PAGE
        # The odd ticker is a real kind of row: a leftover from a merger, not a holding.
        self.holdings = holdings_file(["MMM", "BRK.B", "ORCL", "2602335D", "-"])
        self.headers: list[dict[str, str]] = []

    def get(self, url: str, headers: dict[str, str], timeout: float) -> SimpleNamespace:
        self.headers.append(headers)
        if "wikipedia.org" in url:
            return SimpleNamespace(text=self.page, raise_for_status=lambda: None)
        assert "ssga.com" in url
        return SimpleNamespace(content=self.holdings, raise_for_status=lambda: None)


@pytest.fixture
def web(monkeypatch: pytest.MonkeyPatch) -> Web:
    fake = Web()
    monkeypatch.setattr("requests.get", fake.get)
    monkeypatch.setattr(universe_snapshot, "SP500_COMPANIES", 3)
    return fake


def members(session_factory: Sessions) -> dict[datetime, set[str]]:
    found: dict[datetime, set[str]] = {}
    with session_factory() as session:
        for row in session.scalars(select(UniverseSnapshot)):
            found.setdefault(row.snapshot_at, set()).add(row.ticker)
    return found


def test_a_snapshot_stores_members_in_yahoos_spelling(session_factory: Sessions, web: Web) -> None:
    summary = take_snapshot(NOW, session_factory)

    assert members(session_factory) == {NOW: {"MMM", "BRK-B", "ORCL"}}
    assert (summary.snapshot_at, summary.members) == (NOW, ["BRK-B", "MMM", "ORCL"])
    assert (summary.only_wikipedia, summary.only_spy) == ([], [])
    with session_factory() as session:
        row = session.get_one(UniverseSnapshot, (NOW, "BRK-B"))
        assert row.security_name == "Berkshire Hathaway"
        assert (row.gics_sector, row.gics_sub_industry) == ("Financials", "Multi-Sector Holdings")


def test_each_run_adds_a_snapshot_and_keeps_the_earlier_ones(
    session_factory: Sessions, web: Web
) -> None:
    take_snapshot(NOW, session_factory)
    web.page = PAGE.replace("ORCL", "NEWCO")
    web.holdings = holdings_file(["MMM", "BRK.B", "NEWCO"])
    later = NOW + timedelta(days=1)

    summary = take_snapshot(later, session_factory)

    assert members(session_factory) == {
        NOW: {"MMM", "BRK-B", "ORCL"},
        later: {"MMM", "BRK-B", "NEWCO"},
    }
    assert (summary.joined, summary.left) == (["NEWCO"], ["ORCL"])


def test_disagreements_are_printed_and_wikipedias_list_is_stored(
    session_factory: Sessions, web: Web, capsys: pytest.CaptureFixture[str]
) -> None:
    web.holdings = holdings_file(["MMM", "BRK.B", "HOOD"])
    assert cli.main(["universe-snapshot"], now=NOW, session_factory=session_factory) == 0
    output = capsys.readouterr().out
    assert "On Wikipedia, not held by SPY: ORCL" in output
    assert "Held by SPY, not on Wikipedia: HOOD" in output
    assert members(session_factory) == {NOW: {"MMM", "BRK-B", "ORCL"}}


@pytest.mark.parametrize(
    "break_it",
    [
        pytest.param(
            lambda web: setattr(web, "page", PAGE.replace("Symbol", "Code")), id="column-renamed"
        ),
        pytest.param(
            lambda web: setattr(web, "page", PAGE.replace(">MMM<", "><")), id="ticker-missing"
        ),
        pytest.param(
            lambda web: setattr(web, "page", PAGE.replace("ORCL", "MMM")), id="ticker-twice"
        ),
        pytest.param(
            lambda web: setattr(web, "page", PAGE.replace("ORCL", "see note")), id="not-a-ticker"
        ),
        pytest.param(lambda web: setattr(web, "page", "<p>Sorry</p>"), id="no-table"),
        pytest.param(lambda web: setattr(web, "holdings", holdings_file([])), id="no-holdings"),
        pytest.param(lambda web: setattr(web, "holdings", b"<p>Sorry</p>"), id="not-a-sheet"),
    ],
)
def test_a_broken_source_stores_nothing(
    session_factory: Sessions, web: Web, capsys: pytest.CaptureFixture[str], break_it
) -> None:
    break_it(web)
    with pytest.raises(FetchError):
        take_snapshot(NOW, session_factory)
    assert members(session_factory) == {}

    assert cli.main(["universe-snapshot"], now=NOW, session_factory=session_factory) == 1
    assert "No snapshot was stored" in capsys.readouterr().out


def test_a_list_too_short_to_be_the_sp500_stores_nothing(
    session_factory: Sessions, web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(universe_snapshot, "SP500_COMPANIES", 4)
    with pytest.raises(FetchError, match="3"):
        take_snapshot(NOW, session_factory)
    assert members(session_factory) == {}


def test_requests_do_not_say_who_is_asking(session_factory: Sessions, web: Web) -> None:
    take_snapshot(NOW, session_factory)
    assert len(web.headers) == 2
    for headers in web.headers:
        assert list(headers) == ["User-Agent"]
        assert "@" not in headers["User-Agent"]
        assert "rushil" not in headers["User-Agent"].lower()


# What ingest does with the newest snapshot


def test_new_members_are_backfilled_and_everything_else_stays_tracked(
    session_factory: Sessions,
    web: Web,
    yahoo: FakeYahoo,
    week: list[date],
    monday_evening: datetime,
) -> None:
    """ORCL is stored and leaves the index. SPY was never a member. The other three are new."""
    for ticker in ("ORCL", "SPY"):
        yahoo.add(ticker, week[:-1])
    ingest_daily(["ORCL", "SPY"], monday_evening - timedelta(days=3), session_factory)
    web.page = PAGE.replace("ORCL", "NEWCO")
    take_snapshot(NOW, session_factory)
    yahoo.tables.clear()
    yahoo.price_calls.clear()
    for ticker in ("ORCL", "SPY", "MMM", "BRK-B", "NEWCO"):
        yahoo.add(ticker, week)

    assert cli.main(["ingest"], now=monday_evening, session_factory=session_factory) == 0

    starts = {call["ticker"]: call["start"] for call in yahoo.price_calls}
    assert starts == {
        "BRK-B": DEFAULT_START,
        "MMM": DEFAULT_START,
        "NEWCO": DEFAULT_START,
        # The day after the last stored one, a Saturday.
        "ORCL": date(2026, 11, 14),
        "SPY": date(2026, 11, 14),
    }
    with session_factory() as session:
        counts = dict(
            session.execute(select(PriceBar.ticker, func.count()).group_by(PriceBar.ticker)).all()
        )
    assert counts == dict.fromkeys(starts, 5)


def test_only_the_newest_snapshot_adds_tickers(session_factory: Sessions) -> None:
    """A company that left before its prices were ever stored isn't started now."""
    with session_factory.begin() as session:
        for at, ticker in ((NOW, "GONE"), (NOW + timedelta(days=1), "MEMBER")):
            session.add(UniverseSnapshot(snapshot_at=at, ticker=ticker, security_name=ticker))
        upsert_metadata(session, "SPY", {})
    with session_factory() as session:
        assert all_tickers(session) == ["MEMBER", "SPY"]
