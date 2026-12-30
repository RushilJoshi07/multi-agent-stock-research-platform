"""Retries in the Yahoo price fetch. Imported from the old project (49cc803)."""

from datetime import date
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from data_pipeline.fetch.client import FetchError
from data_pipeline.fetch.prices import _history, fetch_prices

_START = date(2024, 1, 2)
_END = date(2024, 1, 3)

_GOOD_DF = pd.DataFrame(
    {"Open": [100.0], "High": [105.0], "Low": [99.0], "Close": [102.0], "Volume": [1_000_000]},
    index=pd.DatetimeIndex(["2024-01-02"], tz="UTC", name="Date"),
)


def test_retries_on_transient_failure() -> None:
    """_history retries and succeeds on the third attempt.

    Tested on _history, because fetch_prices calls it twice (raw and adjusted).
    """
    mock_ticker = MagicMock()
    mock_ticker.history.side_effect = [
        Exception("attempt 1 fails"),
        Exception("attempt 2 fails"),
        _GOOD_DF,
    ]

    with patch("data_pipeline.fetch.prices.yf.Ticker", return_value=mock_ticker):
        result = _history("AAPL", _START, _END, auto_adjust=False)

    assert mock_ticker.history.call_count == 3
    assert result is _GOOD_DF


def test_fetch_error_on_exhaustion() -> None:
    """fetch_prices raises FetchError after all 3 attempts fail."""
    mock_ticker = MagicMock()
    mock_ticker.history.side_effect = Exception("persistent yfinance error")

    with patch("data_pipeline.fetch.prices.yf.Ticker", return_value=mock_ticker):
        with pytest.raises(FetchError):
            fetch_prices("AAPL", _START, _END)

    # Three calls for the raw prices. The adjusted ones are never asked for.
    assert mock_ticker.history.call_count == 3
