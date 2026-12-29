"""From the SEC's answers to stored rows, and back out as they were known at a moment."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select

from data_sources.as_of import BACKTEST_LABEL, BacktestReader, LiveReader, company_number
from data_sources.edgar import cli
from data_sources.edgar.fetch import Stored, fetch_financials
from data_sources.edgar.figures import NO_LABEL, ONLY_PARTS
from data_sources.edgar.read import UnknownCompany, figure_history, latest_figure, margin_history
from data_sources.formats import Figure, Margin
from data_sources.models import Company, Filing, FinancialFact, FinancialRatio, SourceFetch

NEWEST = "0001193125-26-497485"
PUBLISHED = datetime(2026, 12, 15, 21, 10, 12, tzinfo=UTC)
SECOND = timedelta(seconds=1)
TABLES = (Company, Filing, FinancialFact, FinancialRatio)
SKYDANCE = "0002041610"
NOT_FOUND = (404, {})


def everything(session_factory) -> list[list[tuple]]:
    """Every column of every row, to show that nothing changed."""
    with session_factory() as session:
        return [
            session.execute(select(t.__table__).order_by(*t.__table__.primary_key)).all()
            for t in TABLES
        ]


def soon() -> datetime:
    return datetime.now(tz=UTC) + timedelta(minutes=1)


def empty_cache(folder: Path) -> None:
    for file in folder.rglob("*.json.gz"):
        file.unlink()


@pytest.fixture
def stored(web, edgar, tickers, oracle, session_factory) -> Stored:
    """Oracle, stored."""
    web.reply(tickers, *oracle)
    summary = fetch_financials(["ORCL"], session_factory, edgar)
    assert (summary.not_covered, summary.unavailable) == ({}, {})
    return summary.stored["ORCL"]


# Companies


def test_a_former_ticker_leads_to_the_same_company(
    web, edgar, tickers, skydance, session_factory
) -> None:
    web.reply(tickers, skydance, NOT_FOUND)
    summary = fetch_financials(["psky"], session_factory, edgar)
    assert list(summary.stored) == ["PSKY"]
    with session_factory() as session:
        rows = session.scalars(select(Company).order_by(Company.ticker)).all()
        assert [(r.ticker, r.cik, r.valid_from, r.valid_to) for r in rows] == [
            ("PSKY", SKYDANCE, None, date(2026, 10, 5)),
            ("SKYD", SKYDANCE, date(2026, 10, 6), None),
        ]
        for ticker in ("PSKY", "SKYD"):
            assert company_number(session, ticker, date(2026, 12, 29)) == SKYDANCE


def test_a_former_ticker_given_to_another_company(
    web, edgar, tickers, submissions, session_factory
) -> None:
    tickers["99"] = {"cik_str": 77, "ticker": "PSKY", "title": "Another Company"}
    web.reply(tickers, submissions("77"), NOT_FOUND)
    fetch_financials(["PSKY"], session_factory, edgar)
    with session_factory() as session:
        found = [company_number(session, "PSKY", date(2026, 10, day)) for day in (5, 6)]
        started = session.scalar(select(Company.valid_from).where(Company.cik == "0000000077"))
    assert found == [SKYDANCE, "0000000077"]
    assert started == date(2026, 10, 6)


def test_an_unknown_ticker_is_not_covered_and_stops_nothing(
    web, edgar, tickers, oracle, session_factory
) -> None:
    web.reply(tickers, *oracle)
    summary = fetch_financials(["NOSUCH", "ORCL"], session_factory, edgar)
    assert (list(summary.not_covered), list(summary.stored)) == (["NOSUCH"], ["ORCL"])
    with session_factory() as session:
        asked = session.scalars(select(SourceFetch).where(SourceFetch.outcome == "not_covered"))
        assert asked.one().params == {"ticker": "NOSUCH"}


def test_no_answer_is_unavailable_and_not_unknown(web, edgar, session_factory, sleeps) -> None:
    web.reply((503, {}))
    summary = fetch_financials(["ORCL"], session_factory, edgar)
    assert (list(summary.unavailable), summary.not_covered) == (["ORCL"], {})
    assert everything(session_factory) == [[], [], [], []]


def test_a_known_company_needs_no_ticker_list(
    stored, web, edgar, oracle, session_factory, sleeps, tmp_path
) -> None:
    empty_cache(tmp_path)
    web.reply(*[(503, {})] * 4, *oracle)
    assert list(fetch_financials(["ORCL"], session_factory, edgar).stored) == ["ORCL"]


def test_an_unreadable_answer_stops_only_that_company(
    web, edgar, tickers, oracle, skydance, session_factory
) -> None:
    del skydance["filings"]["recent"]["form"]
    web.reply(tickers, skydance, NOT_FOUND, *oracle)
    summary = fetch_financials(["SKYD", "ORCL"], session_factory, edgar)
    assert summary.failed == {"SKYD": "KeyError"}
    assert (list(summary.stored), summary.unavailable) == (["ORCL"], {})
    with session_factory() as session:
        assert session.scalar(select(func.count()).where(Company.cik == SKYDANCE)) == 0


def test_an_answer_the_database_refuses_stops_only_that_company(
    web, edgar, tickers, oracle, submissions, company_facts, session_factory, monkeypatch, capsys
) -> None:
    huge = company_facts(("Revenues", 10**30, "2026-09-01", "2026-11-30"), cik=19617)
    report = ("made-up-1", "10-Q", "2026-12-15", "2026-12-15T21:00:00.000Z", "2026-11-30")
    tickers["98"] = {"cik_str": "no number", "ticker": "ODD", "title": "Odd"}
    web.reply(tickers, submissions("19617", report), huge, *oracle)
    monkeypatch.setattr(cli, "get_engine", lambda: session_factory.kw["bind"])
    monkeypatch.setattr(cli, "edgar_client", lambda sessions: edgar)
    assert cli.main(["fetch", "ODD", "JPM", "ORCL"]) == 1
    printed = capsys.readouterr().out
    assert "Failed: ODD: ValueError" in printed and "Failed: JPM: " in printed
    assert "1 stored, 0 not covered, 0 unavailable, 2 failed" in printed


# Storing


def test_what_is_stored_for_oracle(stored, session_factory) -> None:
    with session_factory() as session:
        filings = {f.accession_number: f for f in session.scalars(select(Filing))}
        facts = session.scalars(select(FinancialFact)).all()
        facts_fetch = session.scalar(
            select(SourceFetch).where(SourceFetch.endpoint.contains("companyfacts"))
        )
    # The 8-K has no figures, and the proxy statement isn't a report.
    assert {f.form for f in filings.values()} == {"10-K", "10-Q", "10-Q/A"}
    assert filings[NEWEST].available_at == PUBLISHED
    # Too old for the list with times: the end of its filing date.
    old = filings["0001193125-10-219697"]
    assert (old.accepted_at, old.filed_date) == (None, date(2010, 9, 29))
    assert old.available_at == datetime(2010, 9, 30, 4, 0, tzinfo=UTC)
    for fact in facts:
        assert fact.available_at == filings[fact.accession_number].available_at
        assert (fact.fetched_at, fact.fetch_id) == (facts_fetch.fetched_at, facts_fetch.id)
    missing = {
        (f.figure, f.missing_reason)
        for f in facts
        if f.value is None and f.accession_number == NEWEST
    }
    assert missing == {("gross_profit", NO_LABEL), ("debt", ONLY_PARTS)}


def test_a_filing_the_list_should_have_is_left_for_the_next_time(
    web, edgar, tickers, submissions, company_facts, joined, session_factory, tmp_path
) -> None:
    """The figures can be there before the list is. Stored now, it would never get its time."""
    first = ("made-up-1", "10-Q", "2026-12-15", "2026-12-15T21:00:00.000Z", "2026-11-30")
    second = ("made-up-2", "10-Q", "2027-03-10", "2027-03-10T21:00:00.000Z", "2027-02-28")
    facts = joined(
        company_facts(("Revenues", 1, "2026-09-01", "2026-11-30")),
        company_facts(
            ("Revenues", 2, "2026-12-01", "2027-02-28"), number="made-up-2", filed="2027-03-10"
        ),
        company_facts(
            ("Revenues", 3, "2010-12-01", "2011-02-28"), number="made-up-0", filed="2011-03-10"
        ),
    )
    web.reply(tickers, submissions("1341439", first), facts)
    result = fetch_financials(["ORCL"], session_factory, edgar).stored["ORCL"]
    assert (result.filings, result.facts) == (2, 2)  # the one from 2011 is there
    assert any(note.startswith("made-up-2: skipped") for note in result.notes)

    empty_cache(tmp_path)
    web.reply(tickers, submissions("1341439", second, first), facts)
    fetch_financials(["ORCL"], session_factory, edgar)
    with session_factory() as session:
        filing = session.scalar(select(Filing).where(Filing.accession_number == "made-up-2"))
    assert filing.available_at == datetime(2027, 3, 10, 21, 0, tzinfo=UTC)


def test_storing_the_same_answers_again_changes_nothing(
    stored, web, edgar, session_factory
) -> None:
    before = everything(session_factory)
    asked = len(web.calls)
    again = fetch_financials(["ORCL"], session_factory, edgar).stored["ORCL"]
    assert len(web.calls) == asked  # from the cache
    assert (again.filings, again.facts, again.missing, again.margins) == (0, 0, 0, 0)
    assert everything(session_factory) == before


def test_a_value_that_changes_at_the_sec_is_named_and_not_overwritten(
    stored, web, edgar, tickers, oracle, session_factory, tmp_path
) -> None:
    empty_cache(tmp_path)
    cash = oracle[1]["facts"]["us-gaap"]["CashAndCashEquivalentsAtCarryingValue"]["units"]["USD"]
    [row] = [r for r in cash if r["accn"] == NEWEST and r["end"] == "2026-11-30"]
    row["val"] = 1
    before = everything(session_factory)
    web.reply(tickers, *oracle)
    [note] = fetch_financials(["ORCL"], session_factory, edgar).stored["ORCL"].notes
    assert "cash up to 2026-11-30 is now 1.000000 at the SEC" in note
    assert everything(session_factory) == before


def test_a_report_whose_figures_are_not_there_yet_marks_nothing_as_missing(
    web, edgar, tickers, submissions, company_facts, session_factory
) -> None:
    web.reply(
        tickers,
        submissions(
            "1341439",
            ("made-up-2", "10-Q", "2027-03-10", "2027-03-10T21:00:00.000Z", "2027-02-28"),
            ("made-up-amended", "10-Q/A", "2026-12-20", "2026-12-20T21:00:00.000Z", "2026-11-30"),
            ("made-up-1", "10-Q", "2026-12-15", "2026-12-15T21:00:00.000Z", "2026-11-30"),
        ),
        company_facts(("Revenues", 100, "2026-09-01", "2026-11-30")),
    )
    result = fetch_financials(["ORCL"], session_factory, edgar).stored["ORCL"]
    assert result.notes == ["made-up-2: the SEC has no figures yet from this 10-Q of 2027-03-10"]
    with session_factory() as session:
        facts = session.scalars(select(FinancialFact)).all()
    assert {f.accession_number for f in facts if f.value is None} == {"made-up-1"}


def test_a_company_without_any_figures_keeps_its_filings(
    web, edgar, tickers, skydance, session_factory
) -> None:
    web.reply(tickers, skydance, NOT_FOUND)
    result = fetch_financials(["SKYD"], session_factory, edgar).stored["SKYD"]
    assert (result.filings, result.facts, result.missing) == (8, 0, 0)
    assert result.notes == ["the SEC has no figures for this company yet"]


# Margins


def test_a_margin_points_to_its_two_figures(stored, session_factory) -> None:
    with session_factory() as session:
        ratios = session.scalars(select(FinancialRatio)).all()
        assert len(ratios) == stored.margins > 0
        for ratio in ratios:
            top = session.get_one(FinancialFact, ratio.numerator_id)
            bottom = session.get_one(FinancialFact, ratio.denominator_id)
            for name in ("cik", "accession_number", "period_start", "period_end", "unit"):
                assert getattr(top, name) == getattr(bottom, name)
            assert bottom.figure == "revenue"
            assert ratio.value == round(top.value / bottom.value, 6)
        [margin] = margin_history(LiveReader(session, soon()), "ORCL", Margin.OPERATING)[:1]
    assert (margin.value, margin.period_start) == (Decimal("0.336367"), date(2026, 9, 1))
    assert margin.url.endswith(f"{NEWEST}-index.html")


@pytest.mark.parametrize(
    ("figures", "units"),
    [
        pytest.param([("Revenues", 0, "2026-09-01")], {}, id="no revenue"),
        pytest.param([("Revenues", -5, "2026-09-01")], {}, id="negative revenue"),
        pytest.param([("Revenues", 100, "2026-06-01")], {}, id="another period"),
        pytest.param([("Revenues", 100, "2026-09-01")], {"Revenues": "EUR"}, id="another currency"),
        pytest.param([], {}, id="revenue missing"),
    ],
)
def test_no_margin_without_a_matching_revenue(
    web, edgar, tickers, submissions, company_facts, session_factory, figures, units
) -> None:
    rows = [("NetIncomeLoss", 10, "2026-09-01"), *figures]
    web.reply(
        tickers,
        submissions(
            "1341439",
            ("made-up-1", "10-Q", "2026-12-15", "2026-12-15T21:00:00.000Z", "2026-11-30"),
        ),
        company_facts(*((*row, "2026-11-30") for row in rows), units=units),
    )
    result = fetch_financials(["ORCL"], session_factory, edgar).stored["ORCL"]
    assert (result.facts, result.margins) == (len(rows), 0)


# Reading


def test_the_newest_quarter_appears_when_it_was_published(stored, session_factory) -> None:
    with session_factory() as session:
        before, after = (
            latest_figure(BacktestReader(session, at), "ORCL", Figure.REVENUE).rows
            for at in (PUBLISHED - SECOND, PUBLISHED)
        )
        margins = [
            margin_history(BacktestReader(session, at), "ORCL", Margin.NET)[0].period_end
            for at in (PUBLISHED - SECOND, PUBLISHED)
        ]
    assert {row.period_end for row in before} == {date(2026, 8, 31)}
    assert [(row.value, row.period_start) for row in after] == [
        (22089000000, date(2026, 9, 1)),
        (41434000000, date(2026, 6, 1)),
    ]
    assert margins == [date(2026, 8, 31), date(2026, 11, 30)]
    assert {row.label for row in after} == {BACKTEST_LABEL}
    assert after[0].url.endswith(f"{NEWEST}-index.html")


def test_a_restated_figure_changes_only_from_the_later_filing_on(stored, session_factory) -> None:
    # Oracle's revenue for the year to May 2017: 37,728 million, and 37,792 since 21 June 2019.
    restated = datetime(2019, 6, 21, 20, 29, 5, tzinfo=UTC)
    with session_factory() as session:
        found = [
            row.value
            for at in (restated - SECOND, restated)
            for row in figure_history(BacktestReader(session, at), "ORCL", Figure.REVENUE)
            if (row.period_start, row.period_end) == (date(2016, 6, 1), date(2017, 5, 31))
        ]
    assert found == [37728000000, 37792000000]


def test_a_live_reader_sees_nothing_from_before_it_was_stored(stored, session_factory) -> None:
    with session_factory() as session:
        early = LiveReader(session, PUBLISHED + timedelta(hours=1))
        assert latest_figure(early, "ORCL", Figure.REVENUE).rows == []
        assert margin_history(early, "ORCL", Margin.NET) == []
        now = latest_figure(LiveReader(session, soon()), "ORCL", Figure.REVENUE).rows
        assert (len(now), now[0].label) == (2, None)


def test_a_missing_figure_is_read_as_missing(stored, session_factory) -> None:
    with session_factory() as session:
        reader = LiveReader(session, soon())
        [gross] = latest_figure(reader, "ORCL", Figure.GROSS_PROFIT).rows
        [debt] = latest_figure(reader, "ORCL", Figure.DEBT).rows
    assert (gross.value, gross.missing_reason) == (None, NO_LABEL)
    assert gross.period_end == date(2026, 11, 30)
    assert (debt.value, debt.missing_reason) == (None, ONLY_PARTS)


def test_missing_no_longer_counts_once_the_same_filing_has_a_value(stored, session_factory) -> None:
    # As after adding a label that was forgotten.
    with session_factory.begin() as session:
        gap = session.scalar(
            select(FinancialFact).where(
                FinancialFact.figure == "gross_profit",
                FinancialFact.value.is_(None),
                FinancialFact.accession_number == NEWEST,
            )
        )
        session.add(
            FinancialFact(
                cik=gap.cik,
                accession_number=NEWEST,
                figure="gross_profit",
                value=5,
                unit="USD",
                concept="ForgottenLabel",
                period_start=date(2026, 9, 1),
                period_end=gap.period_end,
                available_at=gap.available_at,
                fetched_at=gap.fetched_at,
                fetch_id=gap.fetch_id,
            )
        )
    with session_factory() as session:
        [row] = latest_figure(LiveReader(session, soon()), "ORCL", Figure.GROSS_PROFIT).rows
    assert (row.value, row.concept) == (5, "ForgottenLabel")


def test_a_company_that_was_never_fetched_is_an_error(session_factory) -> None:
    with session_factory() as session, pytest.raises(UnknownCompany):
        latest_figure(LiveReader(session, soon()), "ORCL", Figure.REVENUE)


def test_the_commands_print_what_was_found(
    web, edgar, tickers, oracle, session_factory, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(cli, "get_engine", lambda: session_factory.kw["bind"])
    monkeypatch.setattr(cli, "edgar_client", lambda sessions: edgar)
    web.reply(tickers, *oracle)
    assert cli.main(["fetch", "ORCL"]) == 0
    assert cli.main(["fetch", "ORCL", "NOSUCH"]) == 1
    assert "Not covered: NOSUCH" in capsys.readouterr().out
    assert cli.main(["coverage", "orcl", "NOSUCH"]) == 0
    printed = capsys.readouterr().out
    assert "cash: 1 of 2 (CashAndCashEquivalentsAtCarryingValue 1)" in printed
    assert f"  ORCL: {ONLY_PARTS}\n  NOSUCH: not stored" in printed
