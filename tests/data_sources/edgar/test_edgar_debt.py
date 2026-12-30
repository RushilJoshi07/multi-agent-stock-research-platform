"""Total debt, added up by Fathom from the two parts of one filing."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from data_sources.as_of import BACKTEST_LABEL, BacktestReader, LiveReader
from data_sources.edgar.cli import print_coverage
from data_sources.edgar.debt import CALCULATED
from data_sources.edgar.fetch import fetch_financials
from data_sources.edgar.figures import ONLY_PARTS, by_filing, read_filing
from data_sources.edgar.labels import NOT_IN_THE_PARTS
from data_sources.edgar.read import (
    figure_history,
    latest_figure,
    latest_total_debt,
    total_debt_history,
)
from data_sources.formats import Figure
from data_sources.models import DebtTotal, FinancialFact

LATER = datetime(2027, 6, 1, 12, 0, tzinfo=UTC)
END = "2026-09-30"
FIRST = ("first", "10-Q", "2026-10-30", "2026-10-30T20:42:14.000Z", END)
SECOND = ("second", "10-K", "2027-02-26", "2027-02-26T21:00:00.000Z", "2026-12-31")
CURRENT, NONCURRENT = "DebtCurrent", "LongTermDebtNoncurrent"
REPORTED = "DebtLongtermAndShorttermCombinedAmount"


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
def debt(session_factory):
    """The total debt of Oracle in its newest report, or in all of them."""

    def run(function=latest_total_debt, at=LATER, reader=BacktestReader):
        with session_factory() as session:
            return function(reader(session, at), "ORCL")

    return run


@pytest.fixture
def one_report(fetch, debt, submissions, company_facts):
    """Total debt after one report with these amounts on its last day."""

    def run(units=None, **amounts):
        figures = [(label, value, None, END) for label, value in amounts.items()]
        fetch(submissions("1341439", FIRST), company_facts(*figures, number="first", units=units))
        return debt()

    return run


def test_oracles_two_parts_are_added_up_and_can_be_traced(
    fetch, debt, oracle, session_factory
) -> None:
    """30 November 2026: 9,924 million due within a year, and 124,927 later."""
    assert fetch(*oracle).totals > 0
    latest = debt()
    [row] = latest.rows
    assert (row.value, row.unit, row.period_end) == (134_851_000_000, "USD", date(2026, 11, 30))
    assert (row.form, row.filed_date) == ("10-Q", latest.report.filed_date)
    assert (latest.missing_reason, row.missing_reason) == (None, None)
    assert row.concept == CALCULATED == "calculated by Fathom"
    assert row.label == f"{CALCULATED}. {BACKTEST_LABEL}"
    with session_factory() as session:
        parts = [session.get(FinancialFact, number) for number in row.source_rows]
        stored = session.get(DebtTotal, row.row_id)
        assert (stored.current_id, stored.noncurrent_id) == row.source_rows
        assert stored.available_at == max(part.available_at for part in parts)
        assert stored.fetched_at == max(part.fetched_at for part in parts)
    assert [(part.figure, part.value) for part in parts] == [
        ("debt_current", 9_924_000_000),
        ("debt_noncurrent", 124_927_000_000),
    ]
    assert {part.accession_number for part in parts} == {"0001193125-26-497485"}


def test_a_live_reader_shows_it_from_when_it_was_stored(fetch, debt, oracle) -> None:
    before = datetime.now(UTC)
    fetch(*oracle)
    [row] = debt(reader=LiveReader).rows
    assert row.label == CALCULATED
    assert debt(total_debt_history, before, LiveReader) == []


def test_storing_the_same_answers_again_adds_no_total(fetch, oracle, session_factory) -> None:
    fetch(*oracle)
    with session_factory() as session:
        before = session.scalars(select(DebtTotal.id)).all()
    assert fetch(*oracle).totals == 0
    with session_factory() as session:
        assert session.scalars(select(DebtTotal.id)).all() == before


def test_a_total_the_company_reports_always_wins(one_report, session_factory) -> None:
    [row] = one_report(**{CURRENT: 10, NONCURRENT: 90, REPORTED: 104}).rows
    assert (row.value, row.concept, row.source_rows) == (104, REPORTED, ())
    with session_factory() as session:
        assert session.scalars(select(DebtTotal)).all() == []


def test_a_reported_total_wins_also_over_a_newer_filing(
    fetch, debt, submissions, company_facts, joined
) -> None:
    both = ((CURRENT, 10, None, END), (NONCURRENT, 90, None, END))
    fetch(
        submissions("1341439", SECOND, FIRST),
        joined(
            company_facts((REPORTED, 104, None, END), number="first", filed=FIRST[2]),
            company_facts(*both, number="second", form="10-K", filed=SECOND[2]),
        ),
    )
    assert [(row.value, row.concept) for row in debt(total_debt_history)] == [(104, REPORTED)]


def test_the_reported_figure_stays_apart_from_the_sum(one_report, session_factory) -> None:
    [row] = one_report(**{CURRENT: 10, NONCURRENT: 90}).rows
    assert row.value == 100
    with session_factory() as session:
        reader = BacktestReader(session, LATER)
        latest = latest_figure(reader, "ORCL", Figure.DEBT)
        assert (latest.rows[0].value, latest.missing_reason) == (None, ONLY_PARTS)
        assert [row.value for row in figure_history(reader, "ORCL", Figure.DEBT)] == [None]


def test_the_coverage_counts_the_reported_and_the_calculated_ones(
    one_report, session_factory, capsys
) -> None:
    one_report(**{CURRENT: 10, NONCURRENT: 90})
    with session_factory() as session:
        print_coverage(session, ["ORCL"])
    printed = capsys.readouterr().out
    assert f"\ndebt: 0 of 1\n  ORCL: {ONLY_PARTS}\n" in printed
    assert "\ndebt, reported or calculated: 1 of 1 (calculated by Fathom 1)\n" in printed


@pytest.mark.parametrize("missing", [CURRENT, NONCURRENT])
def test_one_part_alone_is_never_the_total(one_report, missing) -> None:
    amounts = {CURRENT: 10, NONCURRENT: 90}
    del amounts[missing]
    latest = one_report(**amounts)
    assert [row.value for row in latest.rows] == [None]
    assert latest.missing_reason == ONLY_PARTS


def test_a_loan_in_another_currency_stops_the_sum_too(one_report) -> None:
    amounts = {"LongTermDebtCurrent": 10, NONCURRENT: 90, "NotesAndLoansPayableCurrent": 40}
    latest = one_report(**amounts, units={"NotesAndLoansPayableCurrent": "EUR"})
    assert "NotesAndLoansPayableCurrent" in latest.missing_reason


def test_a_part_of_zero_is_a_part(one_report) -> None:
    assert [row.value for row in one_report(**{CURRENT: 0, NONCURRENT: 90}).rows] == [90]


def test_a_doubtful_part_is_never_added_up(one_report) -> None:
    # The first is only a part of what is due within a year, because there is commercial paper too.
    amounts = {"LongTermDebtCurrent": 10, "CommercialPaper": 5, NONCURRENT: 90}
    latest = one_report(**amounts)
    assert ([row.value for row in latest.rows], latest.missing_reason) == ([None], ONLY_PARTS)


def test_parts_in_two_currencies_are_never_added_up(one_report) -> None:
    latest = one_report(**{CURRENT: 10, NONCURRENT: 90}, units={CURRENT: "EUR"})
    assert ([row.value for row in latest.rows], latest.missing_reason) == ([None], ONLY_PARTS)


def test_parts_of_two_days_or_two_filings_are_never_added_up(
    fetch, debt, submissions, company_facts, joined
) -> None:
    fetch(
        submissions("1341439", SECOND, FIRST),
        joined(
            company_facts(
                (CURRENT, 10, None, END),
                (NONCURRENT, 80, None, "2026-06-30"),
                number="first",
                filed=FIRST[2],
            ),
            company_facts(
                (NONCURRENT, 90, None, END), number="second", form="10-K", filed=SECOND[2]
            ),
        ),
    )
    assert all(row.value is None for row in debt(total_debt_history))


@pytest.mark.parametrize(
    ("amounts", "why"),
    [
        # Snap-on, September 2026: 300 million of its long-term debt are in neither part.
        (
            {"NotesPayableCurrent": 18, NONCURRENT: 887, "LongTermDebt": 1205},
            "LongTermDebt is larger",
        ),
        # The part due soon is of long-term debt only, so the two should be all of it.
        (
            {"LongTermDebtCurrent": 20, NONCURRENT: 90, "LongTermDebt": 100},
            "LongTermDebt is smaller",
        ),
        # IDEXX and Cadence: a credit line on a line of its own.
        ({"LongTermDebtCurrent": 75, NONCURRENT: 300, "LinesOfCreditCurrent": 474}, None),
        ({CURRENT: 10, NONCURRENT: 90, "LinesOfCreditCurrent": 40}, None),
        # Coca-Cola: "Loans and notes payable" and "Current maturities of long-term debt".
        (
            {"LongTermDebtCurrent": 10, NONCURRENT: 90, "NotesAndLoansPayableCurrent": 40},
            "NotesAndLoansPayableCurrent",
        ),
        (
            {CURRENT: 10, NONCURRENT: 90, "NotesPayableToBankCurrent": 40},
            "NotesPayableToBankCurrent",
        ),
        # A part that names one kind of long-term debt, and another kind beside it.
        (
            {"LongTermDebtCurrent": 20, "LongTermNotesPayable": 500, "LongTermLineOfCredit": 300},
            "LongTermLineOfCredit",
        ),
        ({CURRENT: 20, NONCURRENT: 500, "LongTermLineOfCredit": 300}, "LongTermLineOfCredit"),
        # DebtCurrent used for less than it means.
        ({CURRENT: 100, NONCURRENT: 1000, "CommercialPaper": 3100}, None),
        (
            {CURRENT: 500, NONCURRENT: 1000, "LongTermDebtCurrent": 500, "CommercialPaper": 400},
            "CommercialPaper",
        ),
        (
            {
                CURRENT: 500,
                NONCURRENT: 1000,
                "LongTermDebtCurrent": 500,
                "LinesOfCreditCurrent": 474,
            },
            "LinesOfCreditCurrent",
        ),
        (
            {CURRENT: 500, NONCURRENT: 1000, "LongTermDebtCurrent": 500, "NotesPayableCurrent": 80},
            "NotesPayableCurrent",
        ),
        # The same amount as the other part. That doesn't make it the same loan.
        (
            {"LongTermDebtCurrent": 300, NONCURRENT: 500, "LongTermLineOfCredit": 300},
            "LongTermLineOfCredit",
        ),
        (
            {"LongTermDebtCurrent": 10, NONCURRENT: 90, "NotesAndLoansPayableCurrent": 90},
            "NotesAndLoansPayableCurrent",
        ),
        # This LongTermDebt leaves out the 20 due soon, so it may leave out the credit line too.
        (
            {
                CURRENT: 50,
                NONCURRENT: 500,
                "LongTermDebtCurrent": 20,
                "LongTermDebt": 500,
                "LongTermLineOfCredit": 300,
            },
            "LongTermLineOfCredit",
        ),
        # 50 of the long-term debt are due soon. Are they among the 80?
        ({"NotesPayableCurrent": 80, NONCURRENT: 1000, "LongTermDebt": 1050}, "LongTermDebt is"),
        # Delta: what it owes on its fuel cards.
        ({CURRENT: 10, NONCURRENT: 90, NOT_IN_THE_PARTS[0]: 1100}, NOT_IN_THE_PARTS[0]),
        # Prudential.
        (
            {CURRENT: 962, NONCURRENT: 19768, "SecuritiesSoldUnderAgreementsToRepurchase": 8871},
            "SecuritiesSoldUnderAgreementsToRepurchase",
        ),
    ],
)
def test_no_total_if_the_filing_shows_debt_that_neither_part_has(one_report, amounts, why) -> None:
    latest = one_report(**amounts)
    assert [row.value for row in latest.rows] == [None]
    assert (why or ONLY_PARTS) in latest.missing_reason


@pytest.mark.parametrize(
    "amounts",
    [
        {CURRENT: 30, NONCURRENT: 90, "LongTermDebt": 100},  # the first also has short-term loans
        {"LongTermDebtCurrent": 10, NONCURRENT: 90, "LongTermDebt": 100},
        # Brown & Brown: two names for one thing.
        {"LongTermDebtCurrent": 413, NONCURRENT: 7346, "LinesOfCreditCurrent": 413},
        {CURRENT: 10, NONCURRENT: 90, "LinesOfCreditCurrent": 0},
        # The larger amount for all long-term debt shows that the credit line is in it: EQT.
        {
            "LongTermDebtCurrent": 0,
            NONCURRENT: 5553,
            "LongTermLineOfCredit": 333,
            "LongTermDebt": 5553,
        },
        # Short-term notes, and none of the long-term debt is due soon.
        {"NotesPayableCurrent": 80, NONCURRENT: 1000, "LongTermDebt": 1000},
        {CURRENT: 900, NONCURRENT: 1000, "LongTermDebtCurrent": 500, "CommercialPaper": 400},
        # The first includes it by definition.
        {CURRENT: 10, NONCURRENT: 90, "NotesPayableToBankCurrent": 4},
        # Weyerhaeuser, December 2024: a name for all of it.
        {"LongTermDebtCurrent": 210, NONCURRENT: 4866, "NotesAndLoansPayable": 5076},
        # Waters.
        {"NotesPayableCurrent": 650, NONCURRENT: 4483, "NotesAndLoansPayableCurrent": 650},
        {"LongTermDebtCurrent": 10, NONCURRENT: 90, "NotesAndLoansPayableCurrent": 0},
    ],
)
def test_a_total_if_nothing_speaks_against_it(one_report, amounts) -> None:
    [row] = one_report(**amounts).rows
    current, noncurrent, *_ = amounts.values()
    assert row.value == current + noncurrent


def test_no_total_for_a_company_with_another_loan_on_its_balance_sheet(company_facts) -> None:
    """ADP: "Obligations under reverse repurchase agreements", under a label of its own."""
    answer = company_facts((CURRENT, 15, None, END), (NONCURRENT, 4965, None, END))
    filing = by_filing(answer)["made-up-1"]
    assert read_filing(filing, "0001341439")[1] == {}
    [((figure, _), doubt)] = read_filing(filing, "0000008670")[1].items()
    assert figure is Figure.DEBT
    assert "reverse repurchase" in doubt.reason


# What happens to a stored total when more becomes known.


def test_a_part_that_became_doubtful_hides_the_total(
    fetch, debt, submissions, company_facts
) -> None:
    listed = submissions("1341439", FIRST)
    good = ((CURRENT, 10, None, END), (NONCURRENT, 90, None, END))
    fetch(listed, company_facts(*good, number="first"))
    assert [row.value for row in debt().rows] == [100]
    fetch(listed, company_facts(*good, (CURRENT, 12, None, END), number="first"))
    latest = debt()
    assert [row.value for row in latest.rows] == [None]
    assert latest.missing_reason.startswith("debt_current: the filing gives 2 different values")


def test_a_total_that_would_be_refused_now_is_hidden(
    fetch, debt, submissions, company_facts
) -> None:
    listed = submissions("1341439", FIRST)
    good = ((CURRENT, 10, None, END), (NONCURRENT, 90, None, END))
    fetch(listed, company_facts(*good, number="first"))
    fetch(listed, company_facts(*good, ("LongTermDebt", 200, None, END), number="first"))
    latest = debt()
    assert [row.value for row in latest.rows] == [None]
    assert "LongTermDebt is larger" in latest.missing_reason


def test_a_total_refused_again_is_named_if_it_is_still_shown(
    fetch, debt, submissions, company_facts
) -> None:
    listed = submissions("1341439", FIRST)
    good = ((CURRENT, 10, None, END), (NONCURRENT, 90, None, END))
    refused = company_facts(*good, ("LongTermDebt", 200, None, END), number="first")
    fetch(listed, refused)
    fetch(listed, company_facts(*good, number="first"))
    assert [row.value for row in debt().rows] == [100]
    # The refusal has its row already, and the total was stored after it. Said, not hidden, also to
    # whoever reads it.
    assert any("LongTermDebt is larger" in note for note in debt().rows[0].notes)
    assert any("the calculated total debt" in note for note in fetch(listed, refused).notes)


def test_a_later_doubt_about_a_part_is_shown_with_the_total(
    fetch, debt, submissions, company_facts, joined
) -> None:
    doubtful = (("LongTermDebtCurrent", 10, None, END), ("CommercialPaper", 5, None, END))
    fetch(
        submissions("1341439", SECOND, FIRST),
        joined(
            company_facts(
                (CURRENT, 10, None, END),
                (NONCURRENT, 90, None, END),
                number="first",
                filed=FIRST[2],
            ),
            company_facts(*doubtful, number="second", form="10-K", filed=SECOND[2]),
        ),
    )
    [row] = [r for r in debt(total_debt_history) if r.period_end == date.fromisoformat(END)]
    assert row.value == 100
    assert any(
        note.startswith("debt_current: the 10-K of 2027-02-26 is doubtful") for note in row.notes
    )


def test_the_newest_filing_with_both_parts_counts_and_a_restated_part_is_named(
    fetch, debt, submissions, company_facts, joined
) -> None:
    third = ("third", "10-Q", "2027-04-30", "2027-04-30T21:00:00.000Z", "2027-03-31")
    fetch(
        submissions("1341439", third, SECOND, FIRST),
        joined(
            company_facts(
                (CURRENT, 10, None, END),
                (NONCURRENT, 90, None, END),
                number="first",
                filed=FIRST[2],
            ),
            company_facts(
                (CURRENT, 11, None, END),
                (NONCURRENT, 91, None, END),
                number="second",
                form="10-K",
                filed=SECOND[2],
            ),
            company_facts((CURRENT, 15, None, END), number="third", filed=third[2]),
        ),
    )
    november, march, june = (
        datetime(*day, tzinfo=UTC) for day in ((2026, 11, 15), (2027, 3, 15), (2027, 6, 1))
    )

    def total(at):
        [row] = [r for r in debt(total_debt_history, at) if r.period_end == date.fromisoformat(END)]
        return row

    assert (total(november).value, total(march).value) == (100, 102)
    assert total(june).value == 102
    assert not any("restated" in note for note in total(march).notes)
    assert any(
        "the 10-Q of 2027-04-30 gives another debt_current" in note for note in total(june).notes
    )


def test_the_note_shows_both_parts(one_report) -> None:
    [row] = one_report(**{CURRENT: 10, NONCURRENT: 90}).rows
    assert row.notes[0] == (
        "calculated by Fathom: 10 (DebtCurrent) + 90 (LongTermDebtNoncurrent). Leases are in it "
        "only if the company counts them in these two"
    )
    assert row.value == Decimal(100)
