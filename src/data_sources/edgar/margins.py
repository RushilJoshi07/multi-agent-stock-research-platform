"""Margins: calculated here, by code, from two stored figures. Never by an AI."""

from collections.abc import Iterable
from decimal import Decimal

from data_sources.formats import Figure, Margin
from data_sources.models import FinancialFact, FinancialRatio

NUMERATORS = {
    Margin.GROSS: Figure.GROSS_PROFIT,
    Margin.OPERATING: Figure.OPERATING_PROFIT,
    Margin.NET: Figure.NET_INCOME,
}
PLACES = Decimal("0.000001")


def margins(facts: Iterable[FinancialFact]) -> list[FinancialRatio]:
    """0.34 means 34%. Only from two figures of the same filing, period and currency, and only if
    revenue is above zero. The rows must be stored already, because a margin points to both."""
    given = {
        (fact.accession_number, fact.period_start, fact.period_end, fact.unit, fact.figure): fact
        for fact in facts
        if fact.value is not None
    }
    ratios = []
    for (*where, figure), revenue in given.items():
        if figure != Figure.REVENUE or revenue.value <= 0:
            continue
        for margin, numerator in NUMERATORS.items():
            profit = given.get((*where, numerator))
            if profit is None:
                continue
            ratios.append(
                FinancialRatio(
                    cik=revenue.cik,
                    ratio=margin,
                    value=(profit.value / revenue.value).quantize(PLACES),
                    numerator_id=profit.id,
                    denominator_id=revenue.id,
                    period_start=revenue.period_start,
                    period_end=revenue.period_end,
                    available_at=max(profit.available_at, revenue.available_at),
                    fetched_at=max(profit.fetched_at, revenue.fetched_at),
                    fetch_id=profit.fetch_id,
                )
            )
    return ratios
