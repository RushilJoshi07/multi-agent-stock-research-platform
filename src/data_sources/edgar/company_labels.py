"""Labels that mean the right thing at some companies only, each read on the company's own report.

For most companies these labels would be wrong: cash "including restricted cash", equity or profit
"including the share of others". A company with nothing restricted, or without other owners, can use
them for its plain line. A label alone doesn't show that, so the page has to be read first.
Claude Code read the pages below while this was written. No AI chooses a label when Fathom runs.
- an entry counts for the report it was checked on and for later ones, only on the report's own last
  day, and only if the usual label is absent;
- as soon as a report shows an amount under one of WOULD_INCLUDE, the figure is doubtful;
- left out after reading: lines that name restricted cash (GE, Wabtec, Copart, Trane), equity with a
  line for other owners inside (CSX, Hasbro, WEC), and Viatris's equity, because it paid some.
"""

from dataclasses import dataclass
from datetime import date

from data_sources.edgar.filings import index_url
from data_sources.formats import Figure

_ALL_CASH = "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"
_ALL_CASH_WITH_UNITS_FOR_SALE = f"{_ALL_CASH}IncludingDisposalGroupAndDiscontinuedOperations"
_CASH_AND_INVESTMENTS = "CashCashEquivalentsAndShortTermInvestments"
_ALL_EQUITY = "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"
ALL_PROFIT = "ProfitLoss"
OTHERS_SHARE = "NetIncomeLossAttributableToNoncontrollingInterest"
FOR_COMMON_SHARES = "NetIncomeLossAvailableToCommonStockholdersBasic"

_RESTRICTED_CASH = (
    "RestrictedCash",
    "RestrictedCashCurrent",
    "RestrictedCashNoncurrent",
    "RestrictedCashEquivalents",
    "RestrictedCashEquivalentsCurrent",
    "RestrictedCashEquivalentsNoncurrent",
    "RestrictedCashAndCashEquivalents",
    "RestrictedCashAndCashEquivalentsAtCarryingValue",
    "RestrictedCashAndCashEquivalentsNoncurrent",
    "RestrictedCashAndInvestments",
    "RestrictedCashAndInvestmentsCurrent",
    "RestrictedCashAndInvestmentsNoncurrent",
)
# Not redeemable interests: those stand outside equity.
_OTHER_OWNERS = (
    "MinorityInterest",
    "OtherMinorityInterests",
    "NonredeemableNoncontrollingInterest",
    "MinorityInterestInOperatingPartnerships",
    "MinorityInterestInJointVentures",
    "MinorityInterestInPreferredUnitHolders",
    "NoncontrollingInterestInVariableInterestEntity",
)
_PREFERRED_DIVIDENDS = (
    "PreferredStockDividendsIncomeStatementImpact",
    "PreferredStockDividendsAndOtherAdjustments",
    "DividendsPreferredStock",
)
# What the label would include, or leave out, without saying so.
WOULD_INCLUDE: dict[str, tuple[str, ...]] = {
    _ALL_CASH: _RESTRICTED_CASH,
    _ALL_CASH_WITH_UNITS_FOR_SALE: _RESTRICTED_CASH,
    _CASH_AND_INVESTMENTS: (*_RESTRICTED_CASH, "ShortTermInvestments"),
    _ALL_EQUITY: _OTHER_OWNERS,
    ALL_PROFIT: (
        OTHERS_SHARE,
        "NetIncomeLossAttributableToRedeemableNoncontrollingInterest",
        "NetIncomeLossAttributableToNonredeemableNoncontrollingInterest",
        *_OTHER_OWNERS,
    ),
    FOR_COMMON_SHARES: _PREFERRED_DIVIDENDS,
}


@dataclass(frozen=True)
class CompanyLabel:
    ticker: str  # to read this list by; the number decides
    cik: str
    figure: Figure
    label: str
    line: str  # what the company prints there
    report: str  # the filing it was read in
    filed: date

    @property
    def source(self) -> str:
        return index_url(self.cik, self.report)


def _read(figure: Figure, label: str, *rows: tuple[str, str, str, str, str]) -> list[CompanyLabel]:
    return [
        CompanyLabel(ticker, cik, figure, label, line, report, date.fromisoformat(filed))
        for ticker, cik, report, filed, line in rows
    ]


# Read on 2026-12-30: ticker, SEC number, report, its filing date, and the words on the line.
ACCEPTED_FOR = (
    *_read(
        Figure.CASH,
        _ALL_CASH,
        ("BIIB", "0000875045", "0000875045-26-000096", "2026-10-28", "Cash and cash equivalents"),
        ("BKR", "0001701605", "0001701605-26-000035", "2026-10-28", "Cash and cash equivalents"),
        ("CF", "0001324404", "0001324404-26-000025", "2026-11-05", "Cash and cash equivalents"),
        ("CSX", "0000277948", "0000277948-26-000040", "2026-10-21", "Cash and Cash Equivalents"),
        ("DHR", "0000313616", "0000313616-26-000199", "2026-10-21", "Cash and equivalents"),
        ("DOV", "0000029905", "0000029905-26-000033", "2026-10-22", "Cash and cash equivalents"),
        ("EL", "0001001250", "0001001250-26-000060", "2026-11-02", "Cash and cash equivalents"),
        ("EMR", "0000032604", "0000032604-26-000054", "2026-11-09", "Cash and equivalents"),
        ("FOXA", "0001754301", "0001628280-26-068670", "2026-11-02", "Cash and cash equivalents"),
        ("GDDY", "0001609711", "0001609711-26-000120", "2026-10-30", "Cash and cash equivalents"),
        ("GILD", "0000882095", "0000882095-26-000039", "2026-10-30", "Cash and cash equivalents"),
        ("GPC", "0000040987", "0000040987-26-000041", "2026-10-20", "Cash and cash equivalents"),
        ("HAS", "0000046080", "0000046080-26-000065", "2026-10-29", "Cash and cash equivalents"),
        ("HII", "0001501585", "0001501585-26-000056", "2026-10-29", "Cash and cash equivalents"),
        ("HSY", "0000047111", "0001628280-26-068136", "2026-10-29", "Cash and cash equivalents"),
        ("ILMN", "0001110803", "0001110803-26-000207", "2026-10-30", "Cash and cash equivalents"),
        ("IRM", "0001020569", "0001020569-26-000084", "2026-11-05", "Cash and cash equivalents"),
        ("LULU", "0001397187", "0001397187-26-000150", "2026-12-08", "Cash and cash equivalents"),
        ("OMC", "0000029989", "0000029989-26-000026", "2026-10-23", "Cash and cash equivalents"),
        ("PG", "0000080424", "0000080424-26-000256", "2026-10-22", "Cash and cash equivalents"),
        ("SBUX", "0000829224", "0000829224-26-000162", "2026-11-12", "Cash and cash equivalents"),
        ("SJM", "0000091419", "0000091419-26-000111", "2026-11-24", "Cash and cash equivalents"),
    ),
    *_read(
        Figure.CASH,
        _CASH_AND_INVESTMENTS,
        ("HSIC", "0001000228", "0001000228-26-000062", "2026-11-03", "Cash and cash equivalents"),
        ("TGT", "0000027419", "0000027419-26-000053", "2026-11-25", "Cash and cash equivalents"),
    ),
    *_read(
        Figure.CASH,
        _ALL_CASH_WITH_UNITS_FOR_SALE,
        ("MMM", "0000066740", "0000066740-26-000311", "2026-10-20", "Cash and cash equivalents"),
    ),
    *_read(
        Figure.EQUITY,
        _ALL_EQUITY,
        ("ALLE", "0001579241", "0001579241-26-000034", "2026-10-22", "Total equity"),
        ("AVGO", "0001730168", "0001730168-26-000094", "2026-12-16", "Total stockholders' equity"),
        ("BIIB", "0000875045", "0000875045-26-000096", "2026-10-28", "Total equity"),
        ("CCI", "0001051470", "0001051470-26-000090", "2026-11-04", "Total equity (deficit)"),
        ("CPRT", "0000900075", "0001193125-26-492197", "2026-12-09", "Total stockholders' equity"),
        ("FFIV", "0001048695", "0001048695-26-000077", "2026-11-17", "Total shareholders' equity"),
        ("HII", "0001501585", "0001501585-26-000056", "2026-10-29", "Total stockholders' equity"),
        ("HSY", "0000047111", "0001628280-26-068136", "2026-10-29", "Total stockholders' equity"),
        ("NRG", "0001013871", "0001013871-26-000025", "2026-11-09", "Total Stockholders' Equity"),
        ("PNR", "0000077360", "0000077360-26-000058", "2026-10-27", "Total equity"),
        ("QCOM", "0000804328", "0000804328-26-000128", "2026-11-04", "Total stockholders' equity"),
        ("SYK", "0000310764", "0000310764-26-000061", "2026-10-30", "Total shareholders' equity"),
        ("TEL", "0001385157", "0001104659-26-124497", "2026-11-09", "Total shareholders' equity"),
        ("V", "0001403161", "0001403161-26-000134", "2026-11-05", "Total equity"),
    ),
    *_read(
        Figure.NET_INCOME,
        FOR_COMMON_SHARES,
        ("BKNG", "0001075531", "0001075531-26-000045", "2026-11-03", "Net income"),
        ("VTRS", "0001792044", "0001792044-26-000057", "2026-11-05", "Net loss"),
    ),
    *_read(
        Figure.NET_INCOME,
        ALL_PROFIT,
        ("ALLE", "0001579241", "0001579241-26-000034", "2026-10-22", "Net earnings"),
        ("AVGO", "0001730168", "0001730168-26-000094", "2026-12-16", "Net income"),
        ("FLEX", "0000866374", "0000866374-26-000042", "2026-10-30", "Net income"),
    ),
)


def company_label(cik: str | None, figure: Figure, filed: date) -> str | None:
    """The label accepted for this figure in a filing of this company, besides the usual ones."""
    for entry in ACCEPTED_FOR:
        if (entry.cik, entry.figure) == (cik, figure) and filed >= entry.filed:
            return entry.label
    return None
