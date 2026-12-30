"""Names and shapes shared by the three source clients."""

from enum import StrEnum


class Source(StrEnum):
    SEC = "sec"
    FINNHUB = "finnhub"
    ALPACA = "alpaca"


class Outcome(StrEnum):
    """What a question to a source led to. Four different things, never merged into "nothing"."""

    OK = "ok"
    # The source answered, and there is nothing: "no news".
    EMPTY = "empty"
    # The source gave no usable answer after all retries: "no answer".
    UNAVAILABLE = "unavailable"
    # The source can't know: before its first year of news, or a stock it doesn't follow.
    NOT_COVERED = "not_covered"


class Figure(StrEnum):
    """Figures taken from filings."""

    REVENUE = "revenue"
    GROSS_PROFIT = "gross_profit"
    OPERATING_PROFIT = "operating_profit"
    NET_INCOME = "net_income"
    EPS_BASIC = "eps_basic"
    EPS_DILUTED = "eps_diluted"
    # Stored only if the filing gives one total. Many give two parts, which are stored as they are.
    # Their sum is our number and not the company's: a row of debt_totals, labelled so.
    DEBT = "debt"
    DEBT_CURRENT = "debt_current"
    DEBT_NONCURRENT = "debt_noncurrent"
    EQUITY = "equity"
    CASH = "cash"


class Margin(StrEnum):
    """Ratios our code calculates from two stored figures."""

    GROSS = "gross_margin"
    OPERATING = "operating_margin"
    NET = "net_margin"


# The companies every source is tried on, awkward on purpose: JPM is a bank and reports no gross
# profit, SNDK split 8-for-1 in November 2026, VYLR has been listed since October 2026, and SKYD was
# called PSKY until then.
TEST_COMPANIES = ("ORCL", "JPM", "SNDK", "VYLR", "SKYD")
