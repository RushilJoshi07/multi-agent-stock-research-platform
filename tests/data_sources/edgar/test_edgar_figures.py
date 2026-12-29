"""Which label is used, which figures are left out, and how a missing one is reported."""

from datetime import date
from decimal import Decimal

import pytest

from data_sources.edgar.figures import (
    NO_LABEL,
    ONLY_PARTS,
    by_filing,
    missing_figures,
    period_about,
    read_filing,
)
from data_sources.formats import Figure

QUARTER = ("2026-09-01", "2026-11-30")
END = date(2026, 11, 30)
NEWEST = "0001193125-26-497485"
FEES = "RevenueFromContractWithCustomerExcludingAssessedTax"


def read(facts: dict, number: str = "made-up-1"):
    return read_filing(by_filing(facts)[number])


def values(facts: list, figure: Figure, end: date = END) -> list[tuple]:
    return [(f.value, f.concept) for f in facts if (f.figure, f.period_end) == (figure, end)]


def test_oracles_newest_quarter(oracle) -> None:
    facts, doubts = read(oracle[1], NEWEST)
    assert not doubts
    revenue = [f for f in facts if f.figure == Figure.REVENUE and f.period_end == END]
    # The quarter and the half year both end on 30 November. The start keeps them apart.
    assert {(f.period_start, f.value) for f in revenue} == {
        (date(2026, 9, 1), Decimal("22089000000")),
        (date(2026, 6, 1), Decimal("41434000000")),
    }
    assert (Decimal("1.58"), "EarningsPerShareDiluted") in values(facts, Figure.EPS_DILUTED)
    [equity] = [f for f in facts if f.figure == Figure.EQUITY and f.period_end == END]
    assert (equity.value, equity.period_start, equity.unit) == (81235000000, None, "USD")


def test_a_single_loan_is_not_the_total_debt(oracle) -> None:
    # DebtInstrumentCarryingAmount says 10 billion; the two parts are 135 billion.
    facts, _ = read(oracle[1], NEWEST)
    assert values(facts, Figure.DEBT) == []
    assert values(facts, Figure.DEBT_CURRENT) == [(9924000000, "NotesPayableCurrent")]
    assert values(facts, Figure.DEBT_NONCURRENT) == [(124927000000, "LongTermNotesAndLoans")]


def test_the_total_debt_is_used_when_the_filing_gives_it(oracle) -> None:
    facts, _ = read(oracle[1], "0001193125-26-277521")
    assert values(facts, Figure.DEBT, date(2026, 5, 31)) == [
        (129541000000, "DebtLongtermAndShorttermCombinedAmount")
    ]


def test_the_first_label_with_a_value_is_used(oracle) -> None:
    # In 2011 Oracle gave 35.6 billion as Revenues and 6.9 billion as SalesRevenueNet.
    facts, _ = read(oracle[1], "0001193125-11-174819")
    assert (35622000000, "Revenues") in values(facts, Figure.REVENUE, date(2011, 5, 31))
    assert {f.concept for f in facts if f.figure == Figure.REVENUE} == {"Revenues"}


def test_profit_that_includes_the_share_of_others_is_not_mixed_in(oracle) -> None:
    # This filing has ProfitLoss, but no NetIncomeLoss, for the year.
    facts, _ = read(oracle[1], "0001193125-11-174819")
    assert values(facts, Figure.NET_INCOME, date(2011, 5, 31)) == []


def test_a_proxy_statement_is_not_read(oracle) -> None:
    # Oracle's gives another net income for the year (16,984 million) than its annual report.
    assert "0001193125-26-402816" not in by_filing(oracle[1])


def test_two_values_for_the_same_thing_are_left_out_and_named(company_facts) -> None:
    facts, doubts = read(
        company_facts(
            ("Revenues", 100, *QUARTER),
            ("Revenues", 120, *QUARTER),
            # Taking this one instead would hide the contradiction.
            ("SalesRevenueNet", 100, *QUARTER),
        )
    )
    assert facts == []
    [((figure, _), reason)] = doubts.items()
    assert (figure, reason) == (Figure.REVENUE, "the filing gives 2 different values for Revenues")
    [missing] = [f for f in missing_figures(facts, doubts, END) if f.figure == Figure.REVENUE]
    assert (missing.value, missing.missing_reason) == (None, reason)


def test_the_same_value_twice_is_no_contradiction(company_facts) -> None:
    facts, doubts = read(company_facts(("Revenues", 100, *QUARTER), ("Revenues", 100.0, *QUARTER)))
    assert (values(facts, Figure.REVENUE), doubts) == ([(100, "Revenues")], {})


@pytest.mark.parametrize(
    ("figure", "label", "other", "period"),
    [
        (Figure.REVENUE, FEES, "NoninterestIncome", QUARTER),
        (Figure.DEBT_CURRENT, "LongTermDebtCurrent", "ShortTermBorrowings", (None, QUARTER[1])),
    ],
)
def test_a_label_that_is_only_a_part_is_left_out(
    company_facts, figure, label, other, period
) -> None:
    facts, doubts = read(company_facts((label, 100, *period), (other, 5, *period)))
    assert values(facts, figure) == []
    assert list(doubts.values()) == [f"{label} is only a part of it: the filing also gives {other}"]
    facts, doubts = read(company_facts((label, 100, *period), (other, 0, *period)))
    assert (values(facts, figure), doubts) == ([(100, label)], {})


def test_a_total_smaller_than_its_part_is_left_out(company_facts) -> None:
    # Vylor's numbers for 31 December 2025.
    day = (None, QUARTER[1])
    facts, doubts = read(
        company_facts(("DebtCurrent", 112e6, *day), ("LongTermDebtCurrent", 782e6, *day))
    )
    assert (facts, len(doubts)) == ([], 1)


def test_a_value_in_the_wrong_unit_or_shape_is_not_used(company_facts) -> None:
    facts, doubts = read(
        company_facts(
            ("EarningsPerShareBasic", 1.5, *QUARTER),
            ("NetIncomeLoss", 5, *QUARTER),
            ("StockholdersEquity", 7, *QUARTER),  # a period, for a figure on one day
            units={"EarningsPerShareBasic": "USD", "NetIncomeLoss": "shares"},
        )
    )
    assert (facts, doubts) == ([], {})


def test_missing_figures_have_a_reason_and_no_value(oracle) -> None:
    missing = missing_figures(*read(oracle[1], NEWEST), END)
    assert {f.figure: f.missing_reason for f in missing} == {
        Figure.GROSS_PROFIT: NO_LABEL,
        Figure.DEBT: ONLY_PARTS,
    }
    assert {(f.value, f.period_start, f.period_end) for f in missing} == {(None, None, END)}


def test_a_value_for_last_year_does_not_hide_that_this_year_has_none(company_facts) -> None:
    facts, doubts = read(
        company_facts(("GrossProfit", 40, "2025-09-01", "2025-11-30"), ("Revenues", 1, *QUARTER))
    )
    assert Figure.GROSS_PROFIT in {f.figure for f in missing_figures(facts, doubts, END)}


def test_the_period_a_filing_is_about_follows_its_figures() -> None:
    friday, last_year = date(2026, 10, 2), date(2025, 10, 3)
    assert period_about(friday, {friday, last_year}) == friday
    assert period_about(date(2026, 9, 30), {friday, last_year}) == friday
    assert period_about(date(2026, 9, 30), {last_year}) is None
    assert period_about(None, {friday}) is None
