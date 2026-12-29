from datetime import date
from decimal import Decimal
from typing import TypedDict

import pandas as pd
import yfinance as yf

from data_pipeline.fetch.client import fetch_error, retry_on_failure, yahoo_errors_raised


class Action(TypedDict):
    action_type: str  # "split" or "dividend"
    action_date: date
    value: Decimal


@retry_on_failure
def _fetch_actions(ticker: str) -> pd.DataFrame:
    with yahoo_errors_raised():
        return yf.Ticker(ticker).actions


def fetch_corporate_actions(ticker: str) -> list[Action]:
    """Every split and dividend Yahoo has for `ticker`. Raises FetchError if Yahoo fails after
    retries."""
    try:
        table = _fetch_actions(ticker)
    except Exception as exc:
        raise fetch_error(exc) from exc

    actions: list[Action] = []
    for timestamp, row in table.iterrows():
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
