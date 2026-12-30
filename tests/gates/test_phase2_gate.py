"""Phase 2 gate (docs/plan.md, Phase 2 "Done when", and the Phase 2 proposal, section 8):
1. the five test companies have real rows from each source, with available_at and fetched_at;
2. "as of last month" returns no newer row, for every new table and for prices, live and backtest;
3. a source that is down gives "unavailable": not an empty result, and not a crash;
4. no agent code can import the orders module, and a live Alpaca address is refused.

Run with `make gate PHASE=2`. Conditions 1 and 2 read the stored rows of `fathom_phase2` and the
prices of `fathom`, read-only. The gate makes no request. Two things only a person can do, and the
user did both on 2026-12-30. The gate checks that the stored rows still say the same:
- comparing three Oracle figures with the filing on sec.gov;
- sending one paper order (`make first-paper-order`).
"""

import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
import requests
from pydantic import SecretStr
from sqlalchemy import func, make_url, select, text
from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings, get_settings
from core.db import make_engine
from core.market_calendar import last_completed_session
from data_pipeline.db.models import Base, PriceBar
from data_sources import client as shared_client
from data_sources.alpaca.connection import PAPER_URL, DataClient, NotPaper, PaperClient
from data_sources.alpaca.orders import PaperOrders
from data_sources.alpaca.positions import fetch_positions
from data_sources.alpaca.quotes import fetch_quotes
from data_sources.as_of import backtest_rows, company_number, live_rows, price_rows
from data_sources.client import SourceUnavailable
from data_sources.edgar.client import edgar_client
from data_sources.edgar.fetch import fetch_financials
from data_sources.finnhub.client import FinnhubClient
from data_sources.finnhub.fetch import fetch_news
from data_sources.formats import TEST_COMPANIES, Outcome, Source
from data_sources.models import (
    FinancialFact,
    NewsArticleTicker,
    PaperOrder,
    PositionSnapshot,
    Quote,
    SourceFetch,
    SourceRow,
)

pytestmark = pytest.mark.gate

ROOT = Path(__file__).resolve().parents[2]
SOURCE_DATABASE = "fathom_phase2"
MONTH = timedelta(days=30)
# Positions are empty until an order is filled, and there is only one order so far.
FILLED_BY_ORDERS = {PaperOrder, PositionSnapshot}
# fetched_at is the Mac's clock and stored_at that of the database, which can lag a little.
CLOCKS_MAY_DIFFER = timedelta(seconds=1)


def read_only(database: str) -> Iterator[Session]:
    engine = make_engine(make_url(get_settings().database_url).set(database=database))
    with Session(engine) as session:
        # One picture of the database for the whole test, also while a download is adding rows.
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        session.execute(text("SELECT 1"))
        yield session
    engine.dispose()


@pytest.fixture
def stored() -> Iterator[Session]:
    yield from read_only(SOURCE_DATABASE)


@pytest.fixture
def prices() -> Iterator[Session]:
    yield from read_only("fathom")


# 1. Real rows from each source.


def rows_from(session: Session, source: Source, ticker: str) -> int:
    """Rows about `ticker` that came from an answered question to `source`."""
    if source is Source.SEC:
        cik = company_number(session, ticker, datetime.now(UTC).date())
        query = select(FinancialFact.fetch_id).where(
            FinancialFact.cik == cik, FinancialFact.value.is_not(None)
        )
    elif source is Source.FINNHUB:
        query = select(NewsArticleTicker.fetch_id).where(NewsArticleTicker.ticker == ticker)
    else:
        query = select(Quote.fetch_id).where(Quote.ticker == ticker)
    rows = query.subquery()
    answered = (
        select(func.count())
        .select_from(rows)
        .join(SourceFetch, SourceFetch.id == rows.c.fetch_id)
        .where(SourceFetch.source == source, SourceFetch.outcome == Outcome.OK)
        .where(SourceFetch.http_status == 200)
    )
    return session.scalar(answered)


@pytest.mark.parametrize("source", list(Source))
def test_every_test_company_has_real_rows(stored: Session, source: Source) -> None:
    counts = {ticker: rows_from(stored, source, ticker) for ticker in TEST_COMPANIES}
    print(f"{source}: {counts}")
    assert min(counts.values()) > 0


# Compared by the user with Oracle's 10-Q on sec.gov on 2026-12-30: they match. In dollars.
CHECKED_REPORT, CHECKED_QUARTER = "0001193125-26-497485", (date(2026, 9, 1), date(2026, 11, 30))
CHECKED_BY_A_PERSON = {
    "revenue": 22_089_000_000,
    "operating_profit": 7_430_000_000,
    "net_income": 4_958_000_000,
}


def test_the_figures_a_person_compared_are_the_stored_ones(stored: Session) -> None:
    rows = stored.execute(
        select(FinancialFact.figure, FinancialFact.value).where(
            FinancialFact.accession_number == CHECKED_REPORT,
            FinancialFact.figure.in_(CHECKED_BY_A_PERSON),
            FinancialFact.period_start == CHECKED_QUARTER[0],
            FinancialFact.period_end == CHECKED_QUARTER[1],
        )
    ).all()
    assert {figure: value for figure, value in rows} == CHECKED_BY_A_PERSON
    print("PASS, compared by the user on 2026-12-30: three Oracle figures against sec.gov")


PAPER_ORDER = "fathom-52fc1dc0-425a-472a-a831-6f5b48504974"


def test_the_paper_order_a_person_sent_is_stored_as_it_went(stored: Session) -> None:
    rows = stored.scalars(
        select(PaperOrder).where(PaperOrder.client_order_id == PAPER_ORDER).order_by(PaperOrder.id)
    ).all()
    assert [row.status for row in rows[:3]] == ["intended", "sending", "pending_new"]
    assert {
        (r.ticker, r.side, r.quantity, r.order_type, r.limit_price, r.time_in_force) for r in rows
    } == {("ORCL", "buy", 1, "limit", 50, "day")}
    assert rows[2].broker_order_id

    asked = stored.scalars(
        select(SourceFetch).where(SourceFetch.source == Source.ALPACA).order_by(SourceFetch.id)
    ).all()
    sent = [
        fetch
        for fetch in asked
        if fetch.endpoint == "/v2/orders" and fetch.params["client_order_id"] == PAPER_ORDER
    ]
    # Taken once, and the same number refused.
    assert [fetch.http_status for fetch in sent] == [200, 422]
    assert "client_order_id must be unique" in sent[1].error
    # A number that nobody ever sent.
    assert any(
        fetch.endpoint == "/v2/orders:by_client_order_id"
        and fetch.http_status == 404
        and fetch.params["client_order_id"] != PAPER_ORDER
        for fetch in asked
    )
    print("PASS, sent by the user on 2026-12-30: one paper order, and its number refused again")
    print(f"the order's newest stored status: {rows[-1].status}")


def test_a_company_nobody_fetched_has_none(stored: Session) -> None:
    """The check above can fail."""
    assert [rows_from(stored, source, "NOBODY") for source in Source] == [0, 0, 0]


def test_every_stored_row_has_its_times(stored: Session) -> None:
    """The columns can't be empty, so this looks for times that make no sense."""
    now = datetime.now(UTC)
    for model in source_tables():
        wrong = select(func.count()).where(
            (model.fetched_at > now + CLOCKS_MAY_DIFFER)
            | (model.stored_at < model.fetched_at - CLOCKS_MAY_DIFFER)
            | (model.available_at < datetime(1993, 1, 1, tzinfo=UTC))  # before the SEC's system
        )
        assert stored.scalar(wrong) == 0, model.__tablename__


# 2. "As of last month".


def source_tables() -> list[type[SourceRow]]:
    return [m.class_ for m in Base.registry.mappers if issubclass(m.class_, SourceRow)]


def test_as_of_last_month_shows_nothing_newer_in_the_real_rows(stored: Session) -> None:
    then = datetime.now(UTC) - MONTH
    for model in source_tables():
        rows = backtest_rows(model, then)
        assert not_after(stored.scalar(select(func.max(rows.available_at))), then), model
        rows = live_rows(model, then)
        for column in (rows.available_at, rows.fetched_at, rows.stored_at):
            assert not_after(stored.scalar(select(func.max(column))), then), model


def not_after(moment: datetime | None, limit: datetime) -> bool:
    return moment is None or moment <= limit


def test_the_real_rows_give_the_as_of_filters_something_to_hide(stored: Session) -> None:
    """So the check above can fail. The moments come from the rows, so this also works next year."""
    tables = set(source_tables()) - FILLED_BY_ORDERS
    for model in tables:
        everything = count(stored, model)
        newest, first_stored = stored.execute(
            select(func.max(model.available_at), func.min(model.stored_at))
        ).one()
        just_before = newest - timedelta(microseconds=1)
        assert 0 <= count(stored, backtest_rows(model, just_before)) < everything
        # Before Fathom had stored anything, a live question finds nothing.
        assert count(stored, live_rows(model, first_stored - timedelta(microseconds=1))) == 0
        print(f"{model.__tablename__}: {everything} real rows checked")
    for model in FILLED_BY_ORDERS:
        print(f"{model.__tablename__}: {count(stored, model)} real rows, checked with planted ones")


def count(session: Session, model: type[SourceRow]) -> int:
    return session.scalar(select(func.count()).select_from(model))


def test_as_of_last_month_shows_no_newer_price(prices: Session) -> None:
    then = datetime.now(UTC) - MONTH
    newest = prices.scalar(select(func.max(price_rows(then).date)))
    assert newest == last_completed_session(then)
    assert prices.scalar(select(func.max(PriceBar.date))) > newest
    print(f"prices: newest day visible on {then:%Y-%m-%d} is {newest}")


# What the real rows can't show, such as a restatement, is planted by these tests.
PLANTED = {
    "test_no_table_with_an_availability_time_is_left_out_of_these_tests",
    "test_as_of_last_month_hides_newer_rows_in_every_table",
    "test_the_filter_holds_however_the_table_is_used",
    "test_a_restatement_does_not_change_an_earlier_answer",
    "test_a_late_filing_for_an_old_quarter_stays_hidden_until_it_is_filed",
    "test_a_price_becomes_visible_two_hours_after_its_close",
    # 4. No agent code can import the orders module.
    "test_nothing_in_src_can_reach_the_orders_module",
    "test_nothing_in_src_goes_around_the_orders_module",
    "test_an_agent_that_imports_it_is_found",
    "test_an_agent_that_goes_around_it_is_found",
}


def test_every_data_source_test_passes_with_nothing_skipped(tmp_path: Path) -> None:
    xml = tmp_path / "suite.xml"
    env = {k: v for k, v in os.environ.items() if k not in ("FATHOM_GATE", "FATHOM_ALLOW_LIVE")}
    command = [sys.executable, "-m", "pytest", "-q", f"--junitxml={xml}", "tests/data_sources"]
    result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout[-3000:]
    report = ET.parse(xml).getroot()
    totals = report.find("testsuite").attrib
    assert (totals["failures"], totals["errors"], totals["skipped"]) == ("0", "0", "0")
    ran = {case.get("name", "").split("[")[0] for case in report.iter("testcase")}
    assert PLANTED - ran == set()
    print(f"{totals['tests']} data source tests ran and passed")


# 3. A source that is down.


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        sec_edgar_user_agent=SecretStr("Fathom gate test@fathom.invalid"),
        finnhub_api_key=SecretStr("made-up"),
        alpaca_api_key_id=SecretStr("made-up"),
        alpaca_api_secret_key=SecretStr("made-up"),
        alpaca_paper="true",
        alpaca_trading_url=PAPER_URL,
        source_cache_dir=tmp_path,
    )


@pytest.fixture
def everything_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args, **kwargs):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(requests, "request", refuse)
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    for source in Source:
        monkeypatch.setitem(shared_client.PACERS, source, shared_client.Pacer(1_000_000))


def test_a_source_that_is_down_is_unavailable(
    session_factory: sessionmaker[Session], settings: Settings, everything_is_down: None
) -> None:
    today = datetime.now(UTC).date()
    filings = fetch_financials(["ORCL"], session_factory, edgar_client(session_factory, settings))
    assert list(filings.unavailable) == ["ORCL"]
    assert (filings.stored, filings.not_covered, filings.failed) == ({}, {}, {})

    finnhub = FinnhubClient(settings, session_factory)
    news = fetch_news(["ORCL"], session_factory, finnhub, today - timedelta(days=7), today)
    assert (news["ORCL"].outcome, news["ORCL"].complete) == (Outcome.UNAVAILABLE, False)

    with pytest.raises(SourceUnavailable):
        fetch_quotes(["ORCL"], session_factory, DataClient(settings, session_factory))
    with pytest.raises(SourceUnavailable):
        fetch_positions(session_factory, PaperClient(settings, session_factory))

    with session_factory() as session:
        asked = session.execute(select(SourceFetch.source, SourceFetch.outcome)).all()
        kept = [session.scalar(select(func.count()).select_from(m)) for m in source_tables()]
    assert {source for source, _ in asked} == set(Source)
    assert {outcome for _, outcome in asked} == {Outcome.UNAVAILABLE}
    assert set(kept) == {0}


# 4. Orders: only the paper account.


@pytest.mark.parametrize(
    "change",
    [
        {"alpaca_trading_url": "https://api.alpaca.markets"},
        {"alpaca_paper": "false"},
        {"alpaca_paper": ""},
    ],
)
def test_a_live_account_is_refused(
    session_factory: sessionmaker[Session], settings: Settings, change: dict[str, str]
) -> None:
    PaperOrders(settings, session_factory)  # the paper one is accepted; nothing is sent
    with pytest.raises(NotPaper):
        PaperOrders(settings.model_copy(update=change), session_factory)
