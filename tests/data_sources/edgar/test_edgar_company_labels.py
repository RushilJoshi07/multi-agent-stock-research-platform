"""Labels that are accepted only for some companies. company_labels.json has what each of them gave
in its newest report on 2026-12-29: the values under the labels that matter here, nothing else."""

import copy
import json
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from data_sources.edgar.company_labels import ACCEPTED_FOR
from data_sources.edgar.figures import by_filing, read_filing
from data_sources.formats import Figure

REAL = json.loads((Path(__file__).parent / "fixtures" / "company_labels.json").read_text())
ALL_CASH = "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"
FOR_COMMON = "NetIncomeLossAvailableToCommonStockholdersBasic"

# What the company's own balance sheet or income statement says, read there and typed in here.
# Millions, or for a profit the newest quarter (Broadcom: the year).
ON_THE_PAGE = {
    ("BIIB", Figure.CASH): "1303.9",
    ("BKR", Figure.CASH): "4068",
    ("CF", Figure.CASH): "2820",
    ("CSX", Figure.CASH): "1223",
    ("DHR", Figure.CASH): "5682",
    ("DOV", Figure.CASH): "1693.175",
    ("EL", Figure.CASH): "3198",
    ("EMR", Figure.CASH): "1806",
    ("FOXA", Figure.CASH): "4536",
    ("GDDY", Figure.CASH): "1119.8",
    ("GILD", Figure.CASH): "6437",
    ("GPC", Figure.CASH): "763.151",
    ("HAS", Figure.CASH): "850.7",
    ("HII", Figure.CASH): "387",
    ("HSY", Figure.CASH): "676.688",
    ("ILMN", Figure.CASH): "1289",
    ("IRM", Figure.CASH): "188.160",
    ("LULU", Figure.CASH): "1159.872",
    ("OMC", Figure.CASH): "3796.4",
    ("PG", Figure.CASH): "15365",
    ("SBUX", Figure.CASH): "3679.9",
    ("SJM", Figure.CASH): "44.1",
    ("HSIC", Figure.CASH): "184",
    ("TGT", Figure.CASH): "4464",
    ("MMM", Figure.CASH): "4835",
    ("ALLE", Figure.EQUITY): "2172.4",
    ("AVGO", Figure.EQUITY): "112488",
    ("BIIB", Figure.EQUITY): "18922.1",
    ("CCI", Figure.EQUITY): "-3424",
    ("CPRT", Figure.EQUITY): "8748.164",
    ("FFIV", Figure.EQUITY): "4005.251",
    ("HII", Figure.EQUITY): "5492",
    ("HSY", Figure.EQUITY): "4875.716",
    ("NRG", Figure.EQUITY): "5272",
    ("PNR", Figure.EQUITY): "3859.8",
    ("QCOM", Figure.EQUITY): "30401",
    ("SYK", Figure.EQUITY): "23457",
    ("TEL", Figure.EQUITY): "13573",
    ("V", Figure.EQUITY): "36111",
    ("BKNG", Figure.NET_INCOME): "2717",
    ("VTRS", Figure.NET_INCOME): "-325.3",
    ("ALLE", Figure.NET_INCOME): "220.9",
    ("AVGO", Figure.NET_INCOME): "45466",
    ("FLEX", Figure.NET_INCOME): "263",
}


def company(group: str, ticker: str) -> dict[str, Any]:
    [found] = [row for row in REAL[group] if row["ticker"] == ticker]
    return copy.deepcopy(found)


def read(report: dict[str, Any]):
    """Read the report as if the SEC had answered with it."""
    labels: dict[str, Any] = {}
    for label, values in report["stated"].items():
        for start, value, unit in values:
            row = {
                "accn": report["accn"],
                "form": report["form"],
                "filed": report["filed"],
                "end": report["end"],
                "val": float(value),
            }
            row |= {"start": start} if start else {}
            units = labels.setdefault(label, {"units": {}})["units"]
            units.setdefault(unit, []).append(row)
    filing = by_filing({"facts": {"us-gaap": labels}})[report["accn"]]
    return read_filing(filing, report["cik"])


def newest(facts: list, figure: Figure) -> list:
    """The value for the shortest period, as printed in the first column."""
    found = [fact for fact in facts if fact.figure == figure]
    return sorted(found, key=lambda fact: fact.period_start or date.min, reverse=True)[:1]


@pytest.mark.parametrize("entry", ACCEPTED_FOR, ids=lambda e: f"{e.ticker} {e.figure}")
def test_the_label_gives_what_the_company_prints(entry) -> None:
    report = company("by_company", entry.ticker)
    assert (entry.cik, entry.report) == (report["cik"], report["accn"])
    assert entry.filed == date.fromisoformat(report["filed"])
    facts, doubts = read(report)
    [fact] = newest(facts, entry.figure)
    printed = Decimal(ON_THE_PAGE[entry.ticker, entry.figure]) * 1_000_000
    assert (fact.value, fact.concept) == (printed, entry.label)
    assert fact.period_end == date.fromisoformat(report["end"])
    assert doubts == {}


def test_every_entry_is_checked_and_named_once() -> None:
    entries = Counter((entry.ticker, entry.figure) for entry in ACCEPTED_FOR)
    assert entries == Counter(ON_THE_PAGE.keys())
    assert len({entry.cik for entry in ACCEPTED_FOR}) == len({e.ticker for e in ACCEPTED_FOR})
    for entry in ACCEPTED_FOR:
        assert entry.source.startswith(f"https://www.sec.gov/Archives/edgar/data/{int(entry.cik)}/")
        assert not any(word in entry.line.lower() for word in ("restricted", "noncontrolling"))


def test_another_company_with_the_same_label_gets_nothing() -> None:
    report = company("by_company", "CSX") | {"cik": "0000000001"}
    facts, doubts = read(report)
    assert (newest(facts, Figure.CASH), doubts) == ([], {})


def test_a_report_from_before_the_checked_one_gets_nothing() -> None:
    # Nobody looked at the older ones: the line could have included something else then.
    facts, _ = read(company("by_company", "CSX") | {"filed": "2026-10-20"})
    assert newest(facts, Figure.CASH) == []
    facts, _ = read(company("by_company", "CSX") | {"filed": "2027-10-20"})
    assert len(newest(facts, Figure.CASH)) == 1


@pytest.mark.parametrize(
    ("ticker", "figure", "other"),
    [
        ("CSX", Figure.CASH, "RestrictedCashCurrent"),
        ("CSX", Figure.CASH, "RestrictedCashAndCashEquivalentsAtCarryingValue"),
        ("PG", Figure.CASH, "RestrictedCash"),
        ("QCOM", Figure.EQUITY, "MinorityInterest"),
        # Where WEC has its 404 million, and has no MinorityInterest.
        ("QCOM", Figure.EQUITY, "OtherMinorityInterests"),
        ("FLEX", Figure.NET_INCOME, "NetIncomeLossAttributableToNoncontrollingInterest"),
        ("FLEX", Figure.NET_INCOME, "NetIncomeLossAttributableToRedeemableNoncontrollingInterest"),
        ("BKNG", Figure.NET_INCOME, "PreferredStockDividendsIncomeStatementImpact"),
    ],
)
def test_the_label_is_doubtful_once_the_report_shows_what_it_would_include(
    ticker, figure, other
) -> None:
    for amount, accepted in (("5000000", False), ("0", True)):
        report = company("by_company", ticker)
        start = None if figure is not Figure.NET_INCOME else "2026-07-01"
        report["stated"][other] = [[start, amount, "USD"]]
        facts, doubts = read(report)
        assert bool(newest(facts, figure)) is accepted
        reasons = {doubt.reason for (name, _), doubt in doubts.items() if name == figure}
        assert (len(reasons) == 0) is accepted
        assert all(other in reason for reason in reasons)


@pytest.mark.parametrize(
    ("ticker", "other"), [("BKNG", "ProfitLoss"), ("FLEX", FOR_COMMON), ("AVGO", FOR_COMMON)]
)
def test_the_label_is_doubtful_if_the_reports_own_profits_differ(ticker, other) -> None:
    report = company("by_company", ticker)
    [entry] = [e for e in ACCEPTED_FOR if (e.ticker, e.figure) == (ticker, Figure.NET_INCOME)]
    report["stated"][other] = [
        [start, str(int(value) + 83_000_000), unit]
        for start, value, unit in report["stated"][entry.label]
    ]
    facts, doubts = read(report)
    assert newest(facts, Figure.NET_INCOME) == []
    reasons = [doubt.reason for (figure, _), doubt in doubts.items() if figure == "net_income"]
    assert reasons
    assert all(other in reason for reason in reasons)


def test_preferred_dividends_that_explain_the_difference_are_named() -> None:
    report = company("by_company", "AVGO")
    start, value, unit = report["stated"]["ProfitLoss"][0]
    report["stated"][FOR_COMMON] = [[start, str(int(value) - 3), unit]]
    report["stated"]["PreferredStockDividendsIncomeStatementImpact"] = [[start, "3", unit]]
    [reason] = [doubt.reason for (f, _), doubt in read(report)[1].items() if f == "net_income"]
    assert "doesn't show why" not in reason


def test_the_usual_label_comes_first() -> None:
    report = company("by_company", "CSX")
    report["stated"]["CashAndCashEquivalentsAtCarryingValue"] = [[None, "1200000000", "USD"]]
    [fact] = newest(read(report)[0], Figure.CASH)
    assert (fact.value, fact.concept) == (1_200_000_000, "CashAndCashEquivalentsAtCarryingValue")


def test_only_the_day_of_the_report_is_read_and_not_the_years_before(company_facts) -> None:
    """The cash flow statement gives this label for older days too, when it may have included
    restricted cash. Those days have their own reports."""
    answer = company_facts(
        (ALL_CASH, 1223e6, None, "2026-09-30"),
        (ALL_CASH, 670e6, None, "2025-12-31"),
        filed="2026-10-21",
    )
    facts, doubts = read_filing(by_filing(answer)["made-up-1"], "0000277948")
    assert [(f.value, f.period_end) for f in facts] == [(1223000000, date(2026, 9, 30))]
    assert doubts == {}


# Profit for the common shares, for every company, if the filing's own numbers prove it is the same.


@pytest.mark.parametrize("report", REAL["net_income"], ids=lambda report: report["ticker"])
def test_profit_for_common_shares_is_net_income_if_the_sum_proves_it(report) -> None:
    facts, doubts = read(report)
    [fact] = newest(facts, Figure.NET_INCOME)
    given = {start: Decimal(value) for start, value, _ in report["stated"][FOR_COMMON]}
    assert (fact.value, fact.concept) == (given[str(fact.period_start)], FOR_COMMON)
    assert doubts == {}


@pytest.mark.parametrize("ticker", ["IVZ", "OXY", "SPG", "TFC", "WEC"])
def test_profit_after_preferred_dividends_is_not_net_income(ticker) -> None:
    report = company("refused", ticker)
    assert FOR_COMMON in report["stated"]
    facts, _ = read(report)
    assert newest(facts, Figure.NET_INCOME) == []


def test_the_sum_needs_the_profit_before_the_share_of_others(company_facts) -> None:
    quarter = ("2026-07-01", "2026-09-30")
    share = ("NetIncomeLossAttributableToNoncontrollingInterest", 3, *quarter)
    for figures, value in (
        ([(FOR_COMMON, 7, *quarter)], None),
        ([(FOR_COMMON, 7, *quarter), share], None),
        ([(FOR_COMMON, 7, *quarter), share, ("ProfitLoss", 10, *quarter)], 7),
        ([(FOR_COMMON, 10, *quarter), ("ProfitLoss", 10, *quarter)], 10),
        ([(FOR_COMMON, 7, *quarter), ("ProfitLoss", 10, *quarter)], None),
        # Two different profits prove nothing.
        ([(FOR_COMMON, 7, *quarter), ("ProfitLoss", 7, *quarter), ("ProfitLoss", 8, *quarter)], 0),
    ):
        facts, _ = read_filing(by_filing(company_facts(*figures))["made-up-1"], "0000000001")
        assert [fact.value for fact in facts] == ([value] if value else [])


# Labels that stay refused.


@pytest.mark.parametrize(
    ("ticker", "figure"),
    [
        ("CSX", Figure.EQUITY),  # 6 million belong to others
        ("WEC", Figure.EQUITY),
        ("VTRS", Figure.EQUITY),
        ("GE", Figure.CASH),
        ("WAB", Figure.CASH),
    ],
)
def test_a_line_that_includes_something_else_stays_missing(ticker, figure) -> None:
    facts, _ = read(company("refused", ticker))
    assert newest(facts, figure) == []
