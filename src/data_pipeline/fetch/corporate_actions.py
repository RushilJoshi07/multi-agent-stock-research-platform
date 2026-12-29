from datetime import date, timedelta
from decimal import Decimal
from typing import TypedDict

import pandas as pd
import yfinance as yf

from data_pipeline.fetch.client import (
    FetchError,
    fetch_error,
    retry_on_failure,
    yahoo_errors_raised,
)


class Action(TypedDict):
    action_type: str  # "split" or "dividend"
    action_date: date
    value: Decimal


@retry_on_failure
def _history_with_actions(ticker: str, end: date) -> pd.DataFrame:
    with yahoo_errors_raised():
        # Not `Ticker.actions`: that always asks up to this moment, today's unfinished bar included.
        return yf.Ticker(ticker).history(period="max", end=end, actions=True)


def fetch_corporate_actions(ticker: str, last_day: date) -> list[Action]:
    """Every split and dividend Yahoo has for `ticker` up to and including `last_day`, the last
    completed session. Raises FetchError if Yahoo fails after retries or has no history."""
    try:
        table = _history_with_actions(ticker, end=last_day + timedelta(days=1))
    except Exception as exc:
        raise fetch_error(exc) from exc

    if table.empty:
        raise FetchError(f"Yahoo returned no history up to {last_day}")

    actions: list[Action] = []
    for timestamp, row in table.iterrows():
        if timestamp.date() > last_day:
            continue
        for column, action_type in (("Stock Splits", "split"), ("Dividends", "dividend")):
            # yfinance writes 0 on days without the action, and leaves the column out if there
            # never was one.
            if value := row.get(column, 0):
                actions.append(
                    {
                        "action_type": action_type,
                        "action_date": timestamp.date(),
                        "value": Decimal(str(value)),
                    }
                )
    return actions
