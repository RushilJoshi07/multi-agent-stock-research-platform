"""The newest figure is never an old one in disguise, and nothing doubtful comes without a note."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from data_pipeline.db.models import CorporateActionLog
from data_sources.as_of import BacktestReader, LiveReader
from data_sources.edgar.fetch import fetch_financials
from data_sources.edgar.figures import NO_LABEL, ONLY_PARTS
from data_sources.edgar.read import (
    ALL_ZERO,
    AS_FILED,
    figure_history,
    latest_figure,
    latest_margin,
)
from data_sources.formats import Figure, Margin
from data_sources.models import FinancialFact

DECEMBER = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
AUGUST = date(2026, 8, 31)
MAY = date(2026, 5, 31)
QUARTER = ("2026-07-04", "2026-10-02")
REPORT = ("made-up-1", "10-Q", "2026-10-30", "2026-10-30T20:42:14.000Z", "2026-10-02")
LATER = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)


@pytest.fixture
def fetch(web, edgar, tickers, session_factory):
    """Store the answers for one company, and give a session."""

    def run(ticker: str, *answers):
        web.reply(tickers, *answers)
        summary = fetch_financials([ticker], session_factory, edgar)
        assert list(summary.stored) == [ticker], (summary.unavailable, summary.failed)
        return summary.stored[ticker]

    return run


# Oracle on 1 December 2026: its newest report is the one for August.


@pytest.mark.parametrize(
    ("figure", "reason", "last_known"),
    [
        (Figure.GROSS_PROFIT, NO_LABEL, {date(2018, 5, 31)}),
        (Figure.DEBT, ONLY_PARTS, {MAY}),
    ],
)
def test_a_figure_the_newest_report_lacks_is_missing_and_the_old_one_is_apart(
    fetch, oracle, session_factory, figure, reason, last_known
) -> None:
    fetch("ORCL", *oracle)
    with session_factory() as session:
        latest = latest_figure(BacktestReader(session, DECEMBER), "ORCL", figure)
    assert (latest.report.form, latest.report.period_end) == ("10-Q", AUGUST)
    assert latest.missing_reason == reason
    assert all(row.value is None for row in latest.rows)
    assert {row.period_end for row in latest.last_known} == last_known
    assert all(row.value for row in latest.last_known)


def test_a_figure_the_newest_report_gives_has_nothing_beside_it(
    fetch, oracle, session_factory
) -> None:
    fetch("ORCL", *oracle)
    with session_factory() as session:
        latest = latest_figure(BacktestReader(session, DECEMBER), "ORCL", Figure.REVENUE)
    assert {row.period_end for row in latest.rows} == {AUGUST}
    assert (latest.missing_reason, latest.last_known) == (None, [])


def test_a_margin_is_compared_with_the_newest_report_too(fetch, oracle, session_factory) -> None:
    fetch("ORCL", *oracle)
    with session_factory() as session:
        reader = BacktestReader(session, DECEMBER)
        gross = latest_margin(reader, "ORCL", Margin.GROSS)
        net = latest_margin(reader, "ORCL", Margin.NET)
    assert (gross.rows, gross.missing_reason) == ([], f"gross_profit: {NO_LABEL}")
    assert {row.period_end for row in gross.last_known} == {date(2018, 5, 31)}
    assert {row.period_end for row in net.rows} == {AUGUST}
    assert (net.missing_reason, net.last_known) == (None, [])


def test_every_listed_report_says_what_it_lacks(fetch, oracle, session_factory) -> None:
    fetch("ORCL", *oracle)
    query = select(FinancialFact.accession_number).where(
        FinancialFact.figure == "gross_profit", FinancialFact.value.is_(None)
    )
    with session_factory() as session:
        found = set(session.scalars(query))
    assert {"0001193125-26-497485", "0001193125-26-389274", "0001193125-26-277521"} <= found


def test_a_report_without_figures_at_the_sec_makes_the_older_one_old(
    fetch, submissions, company_facts, session_factory
) -> None:
    # As with Duke Energy in December 2026: two reports are listed, but the SEC has no figures.
    fetch(
        "ORCL",
        submissions(
            "1341439",
            ("made-up-2", "10-Q", "2026-12-15", "2026-12-15T21:00:00.000Z", "2026-11-30"),
            REPORT,
        ),
        company_facts(("Revenues", 9, *QUARTER), filed="2026-10-30"),
    )
    with session_factory() as session:
        latest = latest_figure(BacktestReader(session, LATER), "ORCL", Figure.REVENUE)
        margin = latest_margin(BacktestReader(session, LATER), "ORCL", Margin.NET)
    assert (latest.rows, latest.report.period_end) == ([], date(2026, 11, 30))
    assert "no figures from this report" in latest.missing_reason
    assert [row.value for row in latest.last_known] == [9]
    assert margin.rows == [] and "no figures from this report" in margin.missing_reason


def test_an_amendment_is_not_the_newest_report_and_lacks_nothing(
    fetch, submissions, company_facts, joined, session_factory
) -> None:
    # Skydance's 10-K/A of April 2026 has no figures at all; others repeat only some.
    amendments = [
        (name, "10-Q/A", "2026-11-20", "2026-11-20T21:00:00.000Z", REPORT[4])
        for name in ("amended-1", "amended-2")
    ]
    fetch(
        "ORCL",
        submissions("1341439", *amendments, REPORT),
        joined(
            company_facts(("Revenues", 9, *QUARTER), ("GrossProfit", 4, *QUARTER)),
            company_facts(("Revenues", 8, *QUARTER), number="amended-1", form="10-Q/A"),
        ),
    )
    with session_factory() as session:
        reader = BacktestReader(session, LATER)
        revenue = latest_figure(reader, "ORCL", Figure.REVENUE)
        gross = latest_figure(reader, "ORCL", Figure.GROSS_PROFIT)
        gaps = select(FinancialFact.accession_number).where(FinancialFact.value.is_(None))
        assert set(session.scalars(gaps)) == {"made-up-1"}
    assert revenue.report.form == "10-Q"
    # The amended value, and the one that the amendment didn't repeat.
    assert ([r.value for r in revenue.rows], [r.value for r in gross.rows]) == ([8], [4])


def test_the_last_known_value_is_never_from_after_the_period(
    fetch, submissions, company_facts, session_factory
) -> None:
    fetch(
        "ORCL",
        submissions("1341439", REPORT),
        company_facts(
            ("Revenues", 9, *QUARTER),
            ("CashAndCashEquivalentsAtCarryingValue", 3, None, QUARTER[1]),
            ("StockholdersEquity", 1, None, "2026-07-03"),
            ("StockholdersEquity", 2, None, "2026-10-09"),  # a stray date
        ),
    )
    with session_factory() as session:
        equity = latest_figure(BacktestReader(session, LATER), "ORCL", Figure.EQUITY)
    assert equity.missing_reason == NO_LABEL
    assert [row.value for row in equity.last_known] == [1]


def test_before_the_first_report_nothing_is_known(fetch, oracle, session_factory) -> None:
    fetch("ORCL", *oracle)
    with session_factory() as session:
        reader = BacktestReader(session, datetime(2005, 1, 1, tzinfo=UTC))
        latest = latest_figure(reader, "ORCL", Figure.CASH)
    assert (latest.rows, latest.last_known, latest.report) == ([], [], None)
    assert latest.missing_reason


def test_a_report_too_old_for_the_list_is_still_the_newest_of_its_time(
    fetch, oracle, session_factory
) -> None:
    fetch("ORCL", *oracle)
    with session_factory() as session:
        reader = BacktestReader(session, datetime(2012, 1, 1, tzinfo=UTC))
        cash = latest_figure(reader, "ORCL", Figure.CASH)
        profit = latest_figure(reader, "ORCL", Figure.NET_INCOME)
    assert [(row.period_end, row.value) for row in cash.rows] == [(date(2011, 5, 31), 16163000000)]
    # That report has ProfitLoss only, so net income is there as missing, not absent.
    [row] = profit.rows
    assert (row.period_end, row.value) == (date(2011, 5, 31), None)
    assert row.missing_reason == profit.missing_reason == NO_LABEL


def test_a_doubtful_quarter_is_read_as_missing_beside_the_year_so_far(
    fetch, submissions, company_facts, session_factory
) -> None:
    fetch(
        "ORCL",
        submissions("1341439", REPORT),
        company_facts(
            ("Revenues", 100, *QUARTER),
            ("Revenues", 120, *QUARTER),
            ("Revenues", 300, "2026-01-03", QUARTER[1]),
            filed="2026-10-30",
        ),
    )
    with session_factory() as session:
        latest = latest_figure(BacktestReader(session, LATER), "ORCL", Figure.REVENUE)
    [quarter, year] = latest.rows
    assert (quarter.period_start, quarter.value) == (date(2026, 7, 4), None)
    assert "2 different values" in quarter.missing_reason
    assert (year.value, latest.missing_reason) == (300, None)


# Earnings per share and later splits

SPLIT_DAY = date(2026, 11, 16)


@pytest.fixture
def before_the_split(fetch, submissions, company_facts, session_factory):
    """The shape of Sandisk's report of 30 October 2026, before its 8-for-1 split."""
    fetch(
        "SNDK",
        submissions("2023554", REPORT),
        company_facts(
            ("EarningsPerShareDiluted", 52.60, *QUARTER),
            ("NetIncomeLoss", 8101000000, *QUARTER),
            cik=2023554,
            filed="2026-10-30",
        ),
    )

    def add(day=SPLIT_DAY, ratio="8", kind="split", ticker="SNDK", seen=None) -> None:
        with session_factory.begin() as session:
            session.add(
                CorporateActionLog(
                    ticker=ticker,
                    action_type=kind,
                    action_date=day,
                    value=Decimal(ratio),
                    detected_at=seen or datetime.now(tz=UTC),
                )
            )

    return add


def eps(session_factory, at=LATER, reader=BacktestReader, ticker="SNDK"):
    with session_factory() as session:
        [row] = latest_figure(reader(session, at), ticker, Figure.EPS_DILUTED).rows
    return row


def test_earnings_per_share_name_a_later_split(before_the_split, session_factory) -> None:
    before_the_split()
    row = eps(session_factory)
    assert row.value == Decimal("52.60")  # as filed
    assert row.notes == (AS_FILED, "since the filing: 8-for-1 split on 2026-11-16")


@pytest.mark.parametrize(
    ("ratio", "text"), [("0.1", "1-for-10"), ("1.5", "3-for-2"), ("0.333333", "1-for-3")]
)
def test_other_ratios(before_the_split, session_factory, ratio, text) -> None:
    before_the_split(ratio=ratio)
    assert f"{text} split" in eps(session_factory).notes[1]


@pytest.mark.parametrize(
    "action",
    [
        pytest.param({"day": date(2026, 10, 30)}, id="on the filing date"),
        pytest.param({"day": date(2026, 12, 30)}, id="after the moment"),
        pytest.param({"kind": "dividend"}, id="a dividend"),
        pytest.param({"ticker": "ORCL"}, id="another company"),
    ],
)
def test_only_a_split_between_filing_and_moment_is_named(
    before_the_split, session_factory, action
) -> None:
    before_the_split(**action)
    assert eps(session_factory).notes == (AS_FILED,)


def test_a_live_reader_names_only_a_split_that_fathom_had_seen(
    before_the_split, session_factory
) -> None:
    now = datetime.now(tz=UTC)
    before_the_split(seen=now + timedelta(days=2))
    soon, later = (now + timedelta(days=days) for days in (1, 3))
    assert eps(session_factory, max(soon, LATER), LiveReader).notes == (AS_FILED,)
    assert len(eps(session_factory, max(later, LATER) + timedelta(days=3), LiveReader).notes) == 2


def test_only_earnings_per_share_carry_the_note(before_the_split, session_factory) -> None:
    before_the_split()
    with session_factory() as session:
        reader = BacktestReader(session, LATER)
        assert [row.notes for row in figure_history(reader, "SNDK", Figure.NET_INCOME)] == [()]


# Skydance before its merger


def test_an_empty_company_before_a_merger_is_noted(
    fetch, skydance, skydance_facts, session_factory
) -> None:
    result = fetch("SKYD", skydance, skydance_facts)
    assert sum(ALL_ZERO in note for note in result.notes) == 2
    with session_factory() as session:
        before, after = (
            latest_figure(BacktestReader(session, at), "SKYD", Figure.REVENUE)
            for at in (
                datetime(2025, 9, 1, tzinfo=UTC),
                datetime(2025, 12, 1, tzinfo=UTC),
            )
        )
    assert {(row.value, row.notes) for row in before.rows} == {(0, (ALL_ZERO,))}
    assert {row.notes for row in after.rows} == {()}
    assert all(row.value > 0 for row in after.rows)
