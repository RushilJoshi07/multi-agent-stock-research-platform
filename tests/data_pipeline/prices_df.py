"""The table `fetch_prices` returns, for tests that replace it."""

from datetime import UTC, date, datetime

import pandas as pd


def make_price_df(start_date: date, n_days: int = 3) -> pd.DataFrame:
    """`n_days` weekdays from `start_date`, the same made-up price on each."""
    index = pd.date_range(start=start_date, periods=n_days, freq="B", name="date")
    prices = {"open": 100.0, "high": 105.0, "low": 99.0, "close": 102.0, "volume": 1_000_000}
    columns = {f"{kind}_{name}": value for kind in ("raw", "adj") for name, value in prices.items()}
    return pd.DataFrame({**columns, "fetched_at": datetime.now(tz=UTC)}, index=index)
