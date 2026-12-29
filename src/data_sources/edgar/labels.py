"""Which of the SEC's labels Fathom accepts for each figure, best first.

Chosen by looking at the real answers for Oracle, JPMorgan, Sandisk, Vylor, Skydance,
Duke Energy and Simon Property on 2026-12-29. A label
is left out if it means something else, even if the figure is then missing for some companies:
- ProfitLoss and StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest include the
  part that belongs to others. Filings give them for extra dates, where they would be mixed in.
- LongTermDebt is not all debt: Vylor's leaves out 3.1 billion of short-term debt.
- DebtInstrumentCarryingAmount can be one loan: Oracle's in November 2026 is 10 of 135 billion.
- CashAndDueFromBanks is a small part of a bank's cash, and the label for cash in the cash flow
  statement includes money that is locked up.
"""

import re

from data_sources.formats import Figure

ACCEPTED: dict[Figure, tuple[str, ...]] = {
    Figure.REVENUE: (
        "Revenues",
        "RevenuesNetOfInterestExpense",  # banks
        "RegulatedAndUnregulatedOperatingRevenue",  # utilities; at Duke the same as Revenues
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "SalesRevenueNet",  # until 2018
    ),
    Figure.GROSS_PROFIT: ("GrossProfit",),
    Figure.OPERATING_PROFIT: ("OperatingIncomeLoss",),
    Figure.NET_INCOME: ("NetIncomeLoss",),
    Figure.EPS_BASIC: ("EarningsPerShareBasic", "EarningsPerShareBasicAndDiluted"),
    Figure.EPS_DILUTED: ("EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"),
    Figure.DEBT: ("DebtLongtermAndShorttermCombinedAmount",),
    Figure.DEBT_CURRENT: ("DebtCurrent", "LongTermDebtCurrent", "NotesPayableCurrent"),
    Figure.DEBT_NONCURRENT: (
        "LongTermDebtNoncurrent",
        "LongTermNotesPayable",  # the SEC's name for it is "Notes Payable, Noncurrent"
        "LongTermNotesAndLoans",
    ),
    Figure.EQUITY: ("StockholdersEquity",),
    Figure.CASH: ("CashAndCashEquivalentsAtCarryingValue",),
}

# A figure on one day. All others cover a period.
ON_ONE_DAY = frozenset(
    {Figure.DEBT, Figure.DEBT_CURRENT, Figure.DEBT_NONCURRENT, Figure.EQUITY, Figure.CASH}
)

_OTHER_REVENUE = ("NoninterestIncome", "PremiumsEarnedNet", "RevenueNotFromContractWithCustomer")
_OTHER_SHORT_DEBT = ("ShortTermBorrowings", "CommercialPaper", "OtherShortTermBorrowings")
# The label is only a part of the figure if the filing gives one of these too for the same period.
ONLY_A_PART_BESIDE: dict[str, tuple[str, ...]] = {
    "RevenueFromContractWithCustomerExcludingAssessedTax": _OTHER_REVENUE,
    "RevenueFromContractWithCustomerIncludingAssessedTax": _OTHER_REVENUE,
    "LongTermDebtCurrent": _OTHER_SHORT_DEBT,
    "NotesPayableCurrent": _OTHER_SHORT_DEBT,
}
# The same, unless both have the same value: then they are two names for one thing.
ONLY_A_PART_BESIDE_ANOTHER: dict[str, tuple[str, ...]] = {
    "LongTermDebtCurrent": ("NotesPayableCurrent",),
}
_RENT = ("OperatingLeaseLeaseIncome", "LeaseIncome")
# The label includes these by definition, so it can't be smaller. Vylor's is, for December 2025.
AT_LEAST: dict[str, tuple[str, ...]] = {
    "DebtCurrent": ("LongTermDebtCurrent", "NotesPayableCurrent"),
    # Rent beside it doesn't show that it is only a part: Skydance's 21 billion is all its revenue,
    # and 23 million of that is rent. More rent than revenue does show it.
    "RevenueFromContractWithCustomerExcludingAssessedTax": _RENT,
    "RevenueFromContractWithCustomerIncludingAssessedTax": _RENT,
}

LABELS_READ = frozenset(
    label
    for table in (ACCEPTED, ONLY_A_PART_BESIDE, ONLY_A_PART_BESIDE_ANOTHER, AT_LEAST)
    for labels in table.values()
    for label in labels
)

_MONEY, _PER_SHARE = re.compile(r"[A-Z]{3}"), re.compile(r"[A-Z]{3}/shares")


def right_unit(figure: Figure, unit: str) -> bool:
    per_share = figure in (Figure.EPS_BASIC, Figure.EPS_DILUTED)
    return (_PER_SHARE if per_share else _MONEY).fullmatch(unit) is not None
