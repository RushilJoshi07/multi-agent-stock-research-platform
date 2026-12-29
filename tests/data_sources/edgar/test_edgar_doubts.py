"""Doubtful figures: which row wins, what a margin says about them, and restated figures."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from data_sources.as_of import BacktestReader
from data_sources.edgar.fetch import fetch_financials
from data_sources.edgar.labels import AT_LEAST
from data_sources.edgar.read import figure_history, latest_figure, latest_margin, margin_history
from data_sources.formats import Figure, Margin
from data_sources.models import FinancialFact

LATER = datetime(2027, 6, 1, 12, 0, tzinfo=UTC)
QUARTER = ("2026-07-01", "2026-09-30")
YEAR_SO_FAR = ("2026-01-01", "2026-09-30")
END = QUARTER[1]
FIRST = ("first", "10-Q", "2026-10-30", "2026-10-30T20:42:14.000Z", END)
SECOND = ("second", "10-K", "2027-02-26", "2027-02-26T21:00:00.000Z", "2026-12-31")
DEBT = (("DebtCurrent", 112, None, END), ("LongTermDebtCurrent", 782, None, END))


@pytest.fixture
def fetch(web, edgar, tickers, session_factory, tmp_path):
    """Ask for Oracle again, with these answers."""

    def run(*answers):
        for file in tmp_path.rglob("*.json.gz"):
            file.unlink()
        web.reply(tickers, *answers)
        summary = fetch_financials(["ORCL"], session_factory, edgar)
        assert list(summary.stored) == ["ORCL"], summary
        return summary.stored["ORCL"]

    return run


@pytest.fixture
def read(session_factory):
    """One of the reading functions, for Oracle."""

    def run(function, what, at=LATER):
        with session_factory() as session:
            return function(BacktestReader(session, at), "ORCL", what)

    return run


def test_a_doubt_gives_way_to_a_value_accepted_later(
    fetch, read, submissions, company_facts, session_factory, monkeypatch
) -> None:
    answers = submissions("1341439", FIRST), company_facts(*DEBT, number="first")
    fetch(*answers)
    with session_factory() as session:
        concepts = session.scalars(
            select(FinancialFact.concept).where(FinancialFact.figure == "debt_current")
        )
        assert concepts.all() == ["doubtful:DebtCurrent"]
    assert latest_reason(read) is not None

    monkeypatch.setitem(AT_LEAST, "DebtCurrent", ())  # the rule turned out to be wrong
    fetch(*answers)
    [row] = read(latest_figure, Figure.DEBT_CURRENT).rows
    assert (row.value, row.concept) == (112, "DebtCurrent")


def latest_reason(read) -> str | None:
    return read(latest_figure, Figure.DEBT_CURRENT).missing_reason


def test_a_value_gives_way_to_a_doubt_found_later(
    fetch, read, submissions, company_facts, monkeypatch
) -> None:
    answers = submissions("1341439", FIRST), company_facts(*DEBT, number="first")
    with monkeypatch.context() as before:
        before.setitem(AT_LEAST, "DebtCurrent", ())
        fetch(*answers)
        assert latest_reason(read) is None
    notes = fetch(*answers).notes
    assert any("the stored value 112.000000 is now doubtful" in note for note in notes)
    assert "smaller than LongTermDebtCurrent" in latest_reason(read)

    # Back again: the value has its row already, so the doubt stays the last one. Said, not hidden.
    monkeypatch.setitem(AT_LEAST, "DebtCurrent", ())
    assert any("stored later and still shown" in note for note in fetch(*answers).notes)


@pytest.mark.parametrize(
    ("earlier_label", "shown"), [("DebtCurrent", None), ("NotesPayableCurrent", 700)]
)
def test_a_later_filings_doubt_hides_only_a_value_with_the_same_label(
    fetch, read, submissions, company_facts, joined, earlier_label, shown
) -> None:
    fetch(
        submissions("1341439", SECOND, FIRST),
        joined(
            company_facts((earlier_label, 700, None, END), number="first", filed=FIRST[2]),
            company_facts(*DEBT, number="second", form="10-K", filed=SECOND[2]),
        ),
    )
    rows = read(figure_history, Figure.DEBT_CURRENT)
    [row] = [row for row in rows if row.period_end == date.fromisoformat(END)]
    assert row.value == shown
    if shown:
        [note] = row.notes
        assert note.startswith("the 10-K of 2027-02-26 is doubtful about it: DebtCurrent")


def test_a_doubt_from_the_same_filing_hides_a_value_with_any_label(
    fetch, read, submissions, company_facts
) -> None:
    # The filing was read again, and what was used before isn't its best label any more.
    listed, notes = submissions("1341439", FIRST), ("NotesPayableCurrent", 700, None, END)
    fetch(listed, company_facts(notes, number="first"))
    assert latest_reason(read) is None
    fetch(listed, company_facts(notes, *DEBT, number="first"))
    assert "smaller than LongTermDebtCurrent" in latest_reason(read)


# Margins


def test_a_margin_says_when_a_later_filing_restated_a_figure(fetch, read, oracle) -> None:
    """Oracle, year to May 2018: gross profit and revenue as filed in 2018 give 0.6098. The report
    of June 2019 has another revenue, but no gross profit."""
    fetch(*oracle)
    year = date(2018, 5, 31)

    def margin(kind, at=LATER):
        [row] = [r for r in read(margin_history, kind, at) if r.period_end == year]
        return row

    gross = margin(Margin.GROSS)
    assert gross.value == Decimal("0.609751")
    [note] = gross.notes
    assert note == (
        "made from figures filed on 2018-06-22; the 10-K of 2019-06-21 gives another revenue"
    )
    assert margin(Margin.GROSS, datetime(2019, 1, 1, tzinfo=UTC)).notes == ()
    assert margin(Margin.NET).notes == ()  # that report restates both


@pytest.mark.parametrize("doubtful", ["Revenues", "NetIncomeLoss"])
def test_a_margin_with_a_doubtful_quarter_is_missing_beside_the_year_so_far(
    fetch, read, submissions, company_facts, doubtful
) -> None:
    fetch(
        submissions("1341439", FIRST),
        company_facts(
            ("Revenues", 100, *QUARTER),
            ("NetIncomeLoss", 10, *QUARTER),
            (doubtful, 11, *QUARTER),
            ("Revenues", 300, *YEAR_SO_FAR),
            ("NetIncomeLoss", 60, *YEAR_SO_FAR),
            number="first",
        ),
    )
    latest = read(latest_margin, Margin.NET)
    [quarter, year] = latest.rows
    assert (quarter.name, quarter.value) == ("net_margin", None)
    assert f"2 different values for {doubtful}" in quarter.missing_reason
    assert quarter.period_start == date(2026, 7, 1)
    assert (year.value, latest.missing_reason) == (Decimal("0.2"), None)


def test_a_margin_from_a_value_that_became_doubtful_is_not_shown(
    fetch, read, submissions, company_facts
) -> None:
    good = (("Revenues", 100, *QUARTER), ("NetIncomeLoss", 10, *QUARTER))
    listed = submissions("1341439", FIRST)
    fetch(listed, company_facts(*good, number="first"))
    assert read(latest_margin, Margin.NET).missing_reason is None
    fetch(listed, company_facts(*good, ("Revenues", 120, *QUARTER), number="first"))
    latest = read(latest_margin, Margin.NET)
    assert [row.value for row in latest.rows] == [None]
    assert "2 different values for Revenues" in latest.missing_reason
