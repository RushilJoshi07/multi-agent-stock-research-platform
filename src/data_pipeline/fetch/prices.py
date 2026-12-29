from dataclasses import dataclass
from datetime import UTC, date, datetime

import numpy as np
import pandas as pd
import yfinance as yf

from data_pipeline.fetch.client import (
    FetchError,
    fetch_error,
    retry_on_failure,
    yahoo_errors_raised,
)


@dataclass(frozen=True)
class FetchedPrices:
    # One row per complete day: raw_* and adj_* open, high, low, close, volume, and fetched_at.
    bars: pd.DataFrame
    # Days Yahoo returned with at least one value missing. They are not in `bars`.
    incomplete: list[date]


@retry_on_failure
def _history(ticker: str, start: date, end: date | None, auto_adjust: bool) -> pd.DataFrame:
    with yahoo_errors_raised():
        return yf.Ticker(ticker).history(
            start=start,
            end=end,
            auto_adjust=auto_adjust,
            actions=False,
            # Otherwise yfinance drops a day with no values at all without saying so.
            keepna=True,
        )


def fetch_prices(ticker: str, start: date, end: date | None = None) -> FetchedPrices:
    """Daily prices from `start` up to, not including, `end`.

    Raises FetchError if Yahoo fails after retries or has nothing for those days.
    """
    try:
        raw = _history(ticker, start, end, auto_adjust=False)
        adj = _history(ticker, start, end, auto_adjust=True)
    except Exception as exc:
        raise fetch_error(exc) from exc
    if raw.empty or adj.empty:
        raise FetchError(f"Yahoo returned no prices from {start}")

    raw.index = raw.index.normalize().tz_localize(None)
    adj.index = adj.index.normalize().tz_localize(None)
    merged = pd.DataFrame(
        {
            f"{kind}_{name.lower()}": table[name]
            for kind, table in (("raw", raw), ("adj", adj))
            for name in ("Open", "High", "Low", "Close", "Volume")
        }
    ).sort_index()
    merged.index.name = "date"

    # Zero counts as missing: yfinance writes 0 where Yahoo gave no volume, so a real zero can't
    # be told from a filled-in one, and no share trades at a price of zero.
    complete = (np.isfinite(merged) & (merged > 0)).all(axis=1)
    bars = merged[complete].copy()
    bars["fetched_at"] = datetime.now(tz=UTC)
    return FetchedPrices(bars, [day.date() for day in merged.index[~complete]])
