from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
import yfinance as yf

from core.market_calendar import is_session
from data_pipeline.fetch.client import (
    FetchError,
    fetch_error,
    retry_on_failure,
    yahoo_errors_raised,
)

# Yahoo's prices carry rounding in about the eighth digit. A difference below this is only that.
ROUNDING = 1e-6


@dataclass(frozen=True)
class FetchedPrices:
    # One row per day with every price: raw_* and adj_* open, high, low, close, volume, and
    # fetched_at. A volume can be 0.
    priced: pd.DataFrame
    # Days Yahoo returned with at least one price missing. They are not in `priced`.
    unpriced: list[date]
    # Days with a price that can't be real, with the reason. An impossible one stays in `priced`,
    # because an old stored day like that must not block a rewrite of the adjusted prices.
    refused: dict[date, str] = field(default_factory=dict)

    @property
    def bars(self) -> pd.DataFrame:
        """The complete and possible days, the only ones that may be added. yfinance writes 0 where
        Yahoo gave no volume, so a real zero can't be told from a filled-in one, and 0 counts as
        missing."""
        possible = self.possible
        return possible[(possible[["raw_volume", "adj_volume"]] > 0).all(axis=1)]

    @property
    def possible(self) -> pd.DataFrame:
        """The days whose prices may be used to correct a stored day, volume or not."""
        return self.priced[~self.priced.index.isin(pd.DatetimeIndex(list(self.refused)))]


@retry_on_failure
def _history(ticker: str, start: date, end: date, auto_adjust: bool) -> pd.DataFrame:
    with yahoo_errors_raised():
        return yf.Ticker(ticker).history(
            start=start,
            end=end,
            auto_adjust=auto_adjust,
            actions=False,
            # Otherwise yfinance drops a day with no values at all without saying so.
            keepna=True,
        )


def fetch_prices(ticker: str, start: date, last_day: date) -> FetchedPrices:
    """Daily prices from `start` to `last_day`, both included.

    `last_day` has no default on purpose: without it Yahoo adds today's unfinished bar, whose
    "close" is only the latest trade. Pass the last completed session.

    raw_* is what Yahoo reports without dividend adjustment. It is not the price as traded: Yahoo
    has already adjusted it for every split up to the day of the download.

    Raises FetchError if Yahoo fails after retries or has nothing for those days.
    """
    end = last_day + timedelta(days=1)  # yfinance leaves `end` itself out
    try:
        raw = _history(ticker, start, end, auto_adjust=False)
        adj = _history(ticker, start, end, auto_adjust=True)
    except Exception as exc:
        raise fetch_error(exc) from exc
    if raw.empty or adj.empty:
        raise FetchError(f"Yahoo returned no prices from {start} to {last_day}")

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
    # Yahoo can add the latest price past the end it was asked for, and for a stock that stopped
    # trading it answers with the last quote from before the start.
    refused = {
        day.date(): f"{day.date()} is outside the requested days, {start} to {last_day}"
        for day in merged.index
        if not start <= day.date() <= last_day
    }
    merged = merged[~merged.index.isin(pd.DatetimeIndex(list(refused)))]
    if merged.empty:
        raise FetchError(
            f"Yahoo returned no prices from {start} to {last_day}"
            + (f", only {', '.join(map(str, refused))}" if refused else "")
        )

    prices = merged.drop(columns=["raw_volume", "adj_volume"])
    # No share trades at a price of zero, so that is a missing price too.
    has_prices = (np.isfinite(prices) & (prices > 0)).all(axis=1)
    priced = merged[has_prices].copy()
    priced["fetched_at"] = datetime.now(tz=UTC)
    for day, bar in priced.iterrows():
        if reason := _why_impossible(day.date(), bar):
            refused[day.date()] = reason
    return FetchedPrices(priced, [day.date() for day in merged.index[~has_prices]], refused)


def _why_impossible(day: date, bar: pd.Series) -> str | None:
    """Only the raw prices are checked: the adjusted ones are the same four times one factor."""
    if not is_session(day):
        return "a price on a day with no trading"
    low, high = bar["raw_low"], bar["raw_high"]
    if low > high * (1 + ROUNDING):
        return f"low {low} is above high {high}"
    for name in ("open", "close"):
        price = bar[f"raw_{name}"]
        if not low * (1 - ROUNDING) <= price <= high * (1 + ROUNDING):
            return f"{name} {price} is outside the day's range, {low} to {high}"
    return None
