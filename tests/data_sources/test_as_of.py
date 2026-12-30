"""Sacred Gate 1 for source data: a question about a moment never shows anything from after it.

Every check plants something older that must come back and something newer that must not. If the
filter is removed, the newer one appears and the test fails.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import exists, func, select, union_all
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from data_pipeline.db.models import Base, PriceBar
from data_sources import as_of
from data_sources.as_of import (
    BACKTEST_LABEL,
    BacktestReader,
    LiveReader,
    backtest_rows,
    company_number,
    end_of_day,
    latest_fetch,
    live_rows,
    newest_facts,
    price_rows,
)
from data_sources.formats import Outcome, Source
from data_sources.models import (
    Company,
    DebtTotal,
    Filing,
    FinancialFact,
    FinancialRatio,
    NewsArticle,
    NewsArticleTicker,
    PaperOrder,
    PositionSnapshot,
    Quote,
    SourceFetch,
    SourceRow,
)

NEW_YORK = ZoneInfo("America/New_York")
T = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)  # "last month"
SECOND = timedelta(seconds=1)
HOUR = timedelta(hours=1)
LATER = T + timedelta(days=30)
CIK = "0001341439"


@pytest.fixture
def fetch(db_session: Session) -> int:
    row = SourceFetch(
        source="sec",
        endpoint="/x",
        params={},
        outcome="ok",
        attempts=1,
        requested_at=T,
        fetched_at=T,
    )
    db_session.add(row)
    db_session.flush()
    return row.id


def found(session: Session, rows: type) -> list:
    return list(session.scalars(select(rows)))


def filing(number: str, available_at: datetime, fetched_at: datetime, fetch: int) -> Filing:
    return Filing(
        accession_number=number,
        cik=CIK,
        form="10-Q",
        filed_date=available_at.date(),
        accepted_at=available_at,
        period_end=date(2026, 8, 31),
        url="https://www.sec.gov/x",
        available_at=available_at,
        fetched_at=fetched_at,
        stored_at=fetched_at,
        fetch_id=fetch,
    )


def revenue(
    number: str,
    value: int,
    available_at: datetime,
    fetched_at: datetime,
    fetch: int,
    period_start: date = date(2026, 6, 1),
    concept: str = "Revenues",
) -> FinancialFact:
    return FinancialFact(
        cik=CIK,
        accession_number=number,
        figure="revenue",
        value=value,
        unit="USD",
        concept=concept,
        period_start=period_start,
        period_end=date(2026, 8, 31),
        available_at=available_at,
        fetched_at=fetched_at,
        stored_at=fetched_at,
        fetch_id=fetch,
    )


# Every table, both functions


def make_rows(session: Session, fetch: int, name: str, available: datetime, fetched: datetime):
    """One row in every table with these two times. Returns {model: a value that names the row}."""
    times = {
        "available_at": available,
        "fetched_at": fetched,
        "stored_at": fetched,
        "fetch_id": fetch,
    }
    day = date(2026, 8, 31)
    number = f"doc-{name}"
    session.add(filing(number, available, fetched, fetch))
    session.flush()
    fact = revenue(number, 100, available, fetched, fetch)
    session.add(fact)
    session.flush()
    article = {"older": 1, "newer": 2, "stored-later": 3}[name]
    session.add(NewsArticle(article_id=article, headline=name, url="https://x", **times))
    session.flush()
    session.add_all(
        [
            Company(ticker=name, cik=CIK, name="Oracle", **times),
            FinancialRatio(
                cik=CIK,
                ratio="net_margin",
                value=1,
                numerator_id=fact.id,
                denominator_id=fact.id,
                period_start=day,
                period_end=day,
                **times,
            ),
            DebtTotal(
                cik=CIK,
                value=1,
                unit="USD",
                current_id=fact.id,
                noncurrent_id=fact.id,
                period_end=day,
                **times,
            ),
            NewsArticleTicker(article_id=article, ticker=name, **times),
            Quote(ticker=name, feed="IEX", bid_price=1, **times),
            PositionSnapshot(ticker=name, quantity=1, average_entry_price=1, **times),
            PaperOrder(
                client_order_id=name,
                status="intended",
                ticker=name,
                side="buy",
                quantity=1,
                order_type="market",
                time_in_force="day",
                **times,
            ),
        ]
    )
    session.flush()


NAMED_BY = {
    Company: "ticker",
    Filing: "accession_number",
    FinancialFact: "accession_number",
    FinancialRatio: "numerator_id",
    DebtTotal: "current_id",
    NewsArticle: "headline",
    NewsArticleTicker: "ticker",
    Quote: "ticker",
    PositionSnapshot: "ticker",
    PaperOrder: "client_order_id",
}
MODELS = pytest.mark.parametrize("model", NAMED_BY, ids=lambda model: model.__tablename__)


def test_no_table_with_an_availability_time_is_left_out_of_these_tests() -> None:
    assert {m.class_ for m in Base.registry.mappers if issubclass(m.class_, SourceRow)} == set(
        NAMED_BY
    )


@MODELS
def test_as_of_last_month_hides_newer_rows_in_every_table(
    db_session: Session, fetch: int, model: type
) -> None:
    make_rows(db_session, fetch, "older", T - SECOND, T - SECOND)
    [older] = [getattr(row, NAMED_BY[model]) for row in found(db_session, live_rows(model, T))]
    make_rows(db_session, fetch, "newer", T + SECOND, T + SECOND)
    # Public in time, but Fathom only stored it afterwards.
    make_rows(db_session, fetch, "stored-later", T - SECOND, LATER)

    def names(query) -> list:
        return [getattr(row, NAMED_BY[model]) for row in found(db_session, query)]

    assert names(live_rows(model, T)) == [older]
    assert len(names(backtest_rows(model, T))) == 2
    assert older in names(backtest_rows(model, T))
    assert len(names(live_rows(model, LATER))) == len(names(backtest_rows(model, LATER))) == 3


def test_a_row_is_visible_from_its_exact_moment_on(db_session: Session, fetch: int) -> None:
    db_session.add(filing("a", T, T, fetch))
    db_session.flush()
    assert len(found(db_session, live_rows(Filing, T))) == 1
    assert found(db_session, live_rows(Filing, T - SECOND)) == []


def test_an_item_with_only_a_date_stays_hidden_that_day_even_if_it_is_already_stored(
    db_session: Session, fetch: int
) -> None:
    """Fetched at noon. The source gives only the date, so nobody can say it was out by noon."""
    noon = datetime(2026, 11, 27, 12, tzinfo=NEW_YORK)
    db_session.add(filing("a", end_of_day(noon.date()), noon, fetch))
    db_session.flush()
    afternoon = noon + timedelta(hours=4)
    assert found(db_session, live_rows(Filing, afternoon)) == []
    assert found(db_session, backtest_rows(Filing, afternoon)) == []
    assert len(found(db_session, live_rows(Filing, noon + timedelta(hours=12)))) == 1


def test_a_row_stored_late_from_the_cache_was_not_there_before(
    db_session: Session, fetch: int
) -> None:
    """Fetched at 09:00, then the run crashed. Repeated at 15:00, it takes the answer from the
    cache, with its real fetch time. A decision made at 12:00 had nothing."""
    row = filing("a", T - 3 * HOUR, T - 3 * HOUR, fetch)
    row.stored_at = T + 3 * HOUR
    db_session.add(row)
    db_session.flush()
    assert found(db_session, live_rows(Filing, T)) == []
    assert len(found(db_session, live_rows(Filing, T + 3 * HOUR))) == 1


def test_the_database_sets_the_time_of_storing(db_session: Session, fetch: int) -> None:
    row = filing("a", T, T, fetch)
    row.stored_at = None
    del row.stored_at
    db_session.add(row)
    db_session.flush()
    assert abs(datetime.now(UTC) - row.stored_at) < timedelta(minutes=1)


@pytest.mark.parametrize("rows", [live_rows, backtest_rows])
def test_the_filter_holds_however_the_table_is_used(db_session: Session, fetch: int, rows) -> None:
    """The article was stored for JPM in time. That it is also about ORCL was found later. Each of
    these queries showed too much in an earlier version, where the filter was a query option."""
    times = {"available_at": T, "fetched_at": T, "stored_at": T, "fetch_id": fetch}
    later = {**times, "available_at": LATER, "fetched_at": LATER, "stored_at": LATER}
    db_session.add(NewsArticle(article_id=7, headline="x", url="https://x", **times))
    db_session.flush()
    db_session.add(NewsArticleTicker(article_id=7, ticker="JPM", **times))
    db_session.add(NewsArticleTicker(article_id=7, ticker="ORCL", **later))
    db_session.flush()

    def counts(ticker: str, at: datetime) -> set[int]:
        article, link = rows(NewsArticle, at), rows(NewsArticleTicker, at)
        same = link.article_id == article.article_id
        links = select(link.article_id).where(link.ticker == ticker)
        cte = links.cte()
        queries = {
            "join": select(article.article_id).join(link, same).where(link.ticker == ticker),
            "named in where only": select(article.article_id).where(same, link.ticker == ticker),
            "exists": select(article.article_id).where(exists().where(same, link.ticker == ticker)),
            "in": select(article.article_id).where(article.article_id.in_(links)),
            "alone": links,
            "cte": select(cte.c.article_id),
            "union": union_all(links, links.where(False)),
        }
        return {
            db_session.scalar(select(func.count()).select_from(query.subquery()))
            for query in queries.values()
        }

    assert (counts("JPM", T), counts("ORCL", T), counts("ORCL", LATER)) == ({1}, {0}, {1})


# How a question ended


def test_the_last_answer_before_a_moment(db_session: Session) -> None:
    for minutes, outcome, symbol in [(0, "ok", "ORCL"), (1, "unavailable", "ORCL"), (2, "ok", "A")]:
        moment = T + timedelta(minutes=minutes)
        db_session.add(
            SourceFetch(
                source="finnhub",
                endpoint="/news",
                params={"symbol": symbol, "to": "x"},
                outcome=outcome,
                attempts=1,
                requested_at=moment,
                fetched_at=moment,
            )
        )
    db_session.flush()

    def last(at: datetime, *outcomes: Outcome) -> str | None:
        query = latest_fetch(at, Source.FINNHUB, "/news", *outcomes, symbol="ORCL")
        row = db_session.scalar(query)
        return row and row.outcome

    assert last(T - SECOND) is None
    assert last(T) == "ok"
    assert last(LATER) == "unavailable"
    assert last(LATER, Outcome.OK, Outcome.EMPTY) == "ok"


# What the tables accept


def test_the_tables_enforce_what_the_clients_promise(db_session: Session, fetch: int) -> None:
    times = {"available_at": T, "fetched_at": T, "fetch_id": fetch}
    order = {"client_order_id": "mine", "ticker": "ORCL", "side": "buy", "quantity": 1}
    order |= {"order_type": "market", "time_in_force": "day", **times}
    missing = {"cik": CIK, "accession_number": "a", "figure": "gross_profit", **times}

    def accepts(*rows) -> bool:
        with db_session.begin_nested() as savepoint:
            try:
                db_session.add_all(rows)
                db_session.flush()
            except IntegrityError:
                savepoint.rollback()
                return False
        return True

    assert accepts(filing("a", T, T, fetch))
    assert accepts(FinancialFact(**missing, missing_reason="a bank has none"))
    assert not accepts(FinancialFact(**missing)), "missing without a reason"
    assert not accepts(revenue("not-filed", 1, T, T, fetch)), "a figure without its filing"
    assert accepts(PaperOrder(status="intended", **order))
    assert accepts(PaperOrder(status="filled", **order))
    assert not accepts(PaperOrder(status="intended", **order)), "the same order meant twice"
    # The company number stays when the ticker changes.
    companies = [Company(ticker=t, cik="0002041610", name="x", **times) for t in ("PSKY", "SKYD")]
    assert accepts(*companies)


# Restatements and late filings


def newest_revenue(session: Session, reader: type, at: datetime) -> list[Decimal | None]:
    fact, newest = newest_facts(reader(session, at))
    return [row.value for row in session.scalars(newest.where(fact.figure == "revenue"))]


def test_three_months_and_the_year_so_far_are_different_figures(
    db_session: Session, fetch: int
) -> None:
    """Both end on 31 August and stand in the same report. Mixing them up triples the revenue."""
    db_session.add(filing("a", T, T, fetch))
    db_session.flush()
    db_session.add(revenue("a", 100, T, T, fetch))
    db_session.add(revenue("a", 290, T, T, fetch, period_start=date(2025, 12, 1)))
    db_session.flush()
    assert sorted(newest_revenue(db_session, LiveReader, T)) == [100, 290]


def test_a_figure_read_again_correctly_replaces_the_mistake_only_from_then_on(
    db_session: Session, fetch: int
) -> None:
    filed, noticed = T - timedelta(days=60), T + timedelta(days=1)
    db_session.add(filing("a", filed, filed, fetch))
    db_session.flush()
    db_session.add(revenue("a", 7, filed, filed, fetch, concept="WrongLabel"))
    db_session.flush()
    right = revenue("a", 100, filed, filed, fetch)
    right.stored_at = noticed
    db_session.add(right)
    db_session.flush()
    assert newest_revenue(db_session, LiveReader, T) == [7]
    assert newest_revenue(db_session, LiveReader, noticed) == [100]


@pytest.mark.parametrize("reader", [LiveReader, BacktestReader])
def test_a_restatement_does_not_change_an_earlier_answer(
    db_session: Session, fetch: int, reader
) -> None:
    first, restated = T - timedelta(days=60), T + timedelta(days=10)
    db_session.add_all([filing("a", first, first, fetch), filing("b", restated, restated, fetch)])
    db_session.flush()
    db_session.add(revenue("a", 100, first, first, fetch))
    db_session.flush()
    before = newest_revenue(db_session, reader, T)

    db_session.add(revenue("b", 90, restated, restated, fetch))
    db_session.flush()

    assert before == newest_revenue(db_session, reader, T) == [100]
    assert newest_revenue(db_session, reader, LATER) == [90]


@pytest.mark.parametrize("reader", [LiveReader, BacktestReader])
def test_a_late_filing_for_an_old_quarter_stays_hidden_until_it_is_filed(
    db_session: Session, fetch: int, reader
) -> None:
    """The quarter ended on 31 August. The filing came on 9 December."""
    filed = datetime(2026, 12, 9, 21, 30, tzinfo=UTC)
    db_session.add(filing("late", filed, filed, fetch))
    db_session.flush()
    db_session.add(revenue("late", 100, filed, filed, fetch))
    db_session.flush()
    assert newest_revenue(db_session, reader, T) == []
    assert newest_revenue(db_session, reader, filed - SECOND) == []
    assert newest_revenue(db_session, reader, filed) == [100]


def test_missing_gives_way_to_a_figure_for_the_same_period(db_session: Session, fetch: int) -> None:
    """First read as "missing", because its label wasn't known yet. Then found."""
    quarter = {"period_start": None, "period_end": date(2026, 8, 31)}
    times = {"available_at": T, "fetched_at": T, "stored_at": T, "fetch_id": fetch}
    none = {"figure": "revenue", "missing_reason": "no known label", **quarter, **times}
    db_session.add(filing("a", T, T, fetch))
    db_session.flush()
    db_session.add(FinancialFact(cik=CIK, accession_number="a", **none))
    db_session.flush()
    assert newest_revenue(db_session, LiveReader, T) == [None]
    db_session.add(revenue("a", 100, T, LATER, fetch))
    db_session.flush()
    assert newest_revenue(db_session, LiveReader, T) == [None]
    assert newest_revenue(db_session, LiveReader, LATER) == [100]


def test_a_doubtful_quarter_stays_missing_beside_a_good_year_so_far(
    db_session: Session, fetch: int
) -> None:
    """Both end on the same day. The good one says nothing about the other."""
    quarter = {"period_start": date(2026, 6, 1), "period_end": date(2026, 8, 31)}
    times = {"available_at": T, "fetched_at": T, "stored_at": T, "fetch_id": fetch}
    reason = {"figure": "revenue", "missing_reason": "two different values"}
    db_session.add(filing("a", T, T, fetch))
    db_session.flush()
    db_session.add(FinancialFact(cik=CIK, accession_number="a", **reason, **quarter, **times))
    db_session.add(revenue("a", 290, T, T, fetch, period_start=date(2025, 12, 1)))
    db_session.flush()
    assert set(newest_revenue(db_session, LiveReader, T)) == {None, 290}


def test_a_ticker_leads_to_its_company(db_session: Session, fetch: int) -> None:
    times = {"available_at": T, "fetched_at": T, "stored_at": T, "fetch_id": fetch}
    began = date(2026, 10, 6)
    for ticker, cik, start, end in [
        ("PSKY", "0002041610", None, began - timedelta(days=1)),
        ("SKYD", "0002041610", began, None),
        ("SKYD", "0000000001", None, date(2020, 1, 1)),
    ]:
        db_session.add(
            Company(ticker=ticker, cik=cik, name="x", valid_from=start, valid_to=end, **times)
        )
    db_session.flush()
    now, before, long_ago = date(2026, 12, 29), date(2026, 9, 1), date(2019, 1, 1)
    asked = [("PSKY", now), ("PSKY", before), ("SKYD", now), ("SKYD", long_ago), ("NONE", now)]
    assert [company_number(db_session, *question) for question in asked] == [
        "0002041610",
        "0002041610",
        "0002041610",
        "0000000001",
        None,
    ]


# The decision time


@pytest.mark.parametrize(
    "ask",
    [
        lambda at: live_rows(Filing, at),
        lambda at: backtest_rows(Filing, at),
        price_rows,
        lambda at: LiveReader(None, at),
        lambda at: BacktestReader(None, at),
    ],
    ids=["live", "backtest", "prices", "live-reader", "backtest-reader"],
)
@pytest.mark.parametrize("at", [datetime(2026, 11, 29, 12), date(2026, 11, 29), None])
def test_a_decision_time_without_a_time_zone_is_refused(ask, at) -> None:
    with pytest.raises(ValueError, match="time zone"):
        ask(at)


@pytest.mark.parametrize("name", ["live_rows", "backtest_rows", "price_rows"])
def test_the_decision_time_has_no_default(name: str) -> None:
    arguments = [] if name == "price_rows" else [Filing]
    with pytest.raises(TypeError, match="at"):
        getattr(as_of, name)(*arguments)


def test_an_item_with_only_a_date_becomes_visible_at_the_end_of_that_day() -> None:
    assert end_of_day(date(2026, 7, 1)) == datetime(2026, 7, 2, 4, 0, tzinfo=UTC)
    assert end_of_day(date(2026, 12, 9)) == datetime(2026, 12, 10, 5, 0, tzinfo=UTC)
    with pytest.raises(TypeError):
        end_of_day(datetime(2026, 12, 9, 12, tzinfo=UTC))


# Prices


def bar(day: date) -> PriceBar:
    prices = {f"{kind}_{p}": 1 for kind in ("raw", "adj") for p in ("open", "high", "low", "close")}
    return PriceBar(ticker="AAA", date=day, raw_volume=1, adj_volume=1, fetched_at=LATER, **prices)


@pytest.mark.parametrize(
    ("at", "newest"),
    [
        pytest.param((2026, 12, 23, 17, 59), date(2026, 12, 22), id="too-soon-after-the-close"),
        pytest.param((2026, 12, 23, 18, 0), date(2026, 12, 23), id="two-hours-after-the-close"),
        pytest.param((2026, 12, 24, 14, 59), date(2026, 12, 23), id="early-close-too-soon"),
        pytest.param((2026, 12, 24, 15, 0), date(2026, 12, 24), id="early-close"),
    ],
)
def test_a_price_becomes_visible_two_hours_after_its_close(
    db_session: Session, at: tuple[int, ...], newest: date
) -> None:
    """`fetched_at` is later than every moment asked about: a correction moves it, so for prices it
    can't be used (decision 0012)."""
    db_session.add_all([bar(date(2026, 12, day)) for day in (21, 22, 23, 24)])
    db_session.flush()
    rows = found(db_session, price_rows(datetime(*at, tzinfo=NEW_YORK)))
    assert max(row.date for row in rows) == newest


# Readers for agent tools


def test_a_reader_is_bound_to_its_moment(db_session: Session, fetch: int) -> None:
    db_session.add_all([filing("a", T, LATER, fetch), filing("b", LATER, LATER, fetch)])
    db_session.flush()
    live, backtest = LiveReader(db_session, T), BacktestReader(db_session, T)
    assert found(db_session, live.rows(Filing)) == []
    assert [f.accession_number for f in found(db_session, backtest.rows(Filing))] == ["a"]
    assert (live.label, backtest.label) == (None, BACKTEST_LABEL)
    with pytest.raises(AttributeError):
        live.at = LATER
