"""One question of each kind to the real SEC: three requests, free. Skipped unless
FATHOM_ALLOW_LIVE=1."""

import pytest
from sqlalchemy import select

from data_sources.edgar.client import edgar_client
from data_sources.edgar.fetch import fetch_financials
from data_sources.models import Filing, FinancialFact


@pytest.mark.live
@pytest.mark.enable_socket
def test_oracle_from_the_real_sec(session_factory) -> None:
    summary = fetch_financials(["ORCL"], session_factory, edgar_client(session_factory))
    assert list(summary.stored) == ["ORCL"], (summary.not_covered, summary.unavailable)
    with session_factory() as session:
        forms = set(session.scalars(select(Filing.form)))
        given = select(FinancialFact.figure).where(FinancialFact.value.is_not(None))
        figures = set(session.scalars(given))
    assert {"10-K", "10-Q"} <= forms
    assert {"revenue", "net_income", "eps_diluted", "equity", "cash"} <= figures
