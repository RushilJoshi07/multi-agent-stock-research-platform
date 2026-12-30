"""A stand-in for `yfinance.Ticker`, so the pipeline runs end to end without a network.

It copies the behaviour of yfinance 1.5.1 that the pipeline depends on, read from its source
(`scrapers/history.py`):
- unless `yf.config.debug.hide_exceptions` is False, every error except a rate limit is logged and
  an empty table comes back;
- rows with no price at all are dropped, unless `keepna=True`;
- a missing volume becomes 0;
- `end` is exclusive.
The prices are made up. No real Yahoo response is stored here.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable
from datetime import date

import pandas as pd
import yfinance as yf
from yfinance.exceptions import YFPricesMissingError, YFRateLimitError

PRICES = ["Open", "High", "Low", "Close", "Volume"]


class FakeYahoo:
    def __init__(self) -> None:
        self.tables: dict[str, pd.DataFrame] = {}
        # Adjusted price = raw price times this.
        self.adjustment: dict[str, float] = defaultdict(lambda: 1.0)
        # Raised in turn by price requests, then normal service resumes.
        self.errors: dict[str, list[Exception]] = defaultdict(list)
        self.info_errors: dict[str, Exception] = {}
        # Parts of a metadata answer that went missing.
        self.info_gaps: dict[str, set[str]] = defaultdict(set)
        self.quote_types: dict[str, str] = {}
        # Runs at every request.
        self.on_request: Callable[[], None] = lambda: None
        # Yahoo sometimes returns bars past the end it was asked for.
        self.ignores_end = False
        # For a stock that stopped trading it answers with the last quote, from before the start.
        self.ignores_start = False
        self.price_calls: list[dict] = []
        self.info_calls: list[str] = []

    def add(self, ticker: str, days: Iterable[date], close: float = 100.0) -> None:
        """Complete bars for `days`."""
        index = pd.DatetimeIndex(days)
        table = pd.DataFrame(
            {
                "Open": close,
                "High": close,
                "Low": close,
                "Close": close,
                "Volume": 1000.0,
                "Dividends": 0.0,
                "Stock Splits": 0.0,
            },
            index=index,
        )
        self.tables[ticker] = pd.concat([self.tables.get(ticker), table]).sort_index()

    def blank(self, ticker: str, day: date, *columns: str) -> None:
        """Yahoo has the day but not these values (all of them if none are named)."""
        self.tables[ticker].loc[pd.Timestamp(day), list(columns) or PRICES] = float("nan")

    def add_action(self, ticker: str, day: date, column: str, value: float) -> None:
        self.tables[ticker].loc[pd.Timestamp(day), column] = value

    def tickers_asked(self) -> list[str]:
        return list(dict.fromkeys(call["ticker"] for call in self.price_calls))

    def Ticker(self, ticker: str) -> "FakeTicker":  # noqa: N802 (yfinance's name)
        return FakeTicker(self, ticker)


class FakeTicker:
    def __init__(self, yahoo: FakeYahoo, ticker: str) -> None:
        self.yahoo = yahoo
        self.ticker = ticker

    @property
    def info(self) -> dict:
        self.yahoo.info_calls.append(self.ticker)
        self.yahoo.on_request()
        if self.ticker in self.yahoo.info_errors:
            raise self.yahoo.info_errors[self.ticker]
        info = {
            "quoteType": self.yahoo.quote_types.get(self.ticker, "EQUITY"),
            "sector": "Technology",
            "industry": "Software",
            "regularMarketPrice": 100.0,
        }
        return {k: v for k, v in info.items() if k not in self.yahoo.info_gaps[self.ticker]}

    def history(
        self,
        period: str | None = None,
        start: date | None = None,
        end: date | None = None,
        auto_adjust: bool = True,
        actions: bool = True,
        keepna: bool = False,
    ) -> pd.DataFrame:
        yahoo = self.yahoo
        yahoo.price_calls.append(
            {"ticker": self.ticker, "period": period, "start": start, "end": end}
        )
        yahoo.on_request()
        if yahoo.errors[self.ticker]:
            return self._fail(yahoo.errors[self.ticker].pop(0))

        table = yahoo.tables.get(self.ticker, pd.DataFrame(columns=PRICES))
        if start is not None and not yahoo.ignores_start:
            table = table[table.index >= pd.Timestamp(start)]
        if end is not None and not yahoo.ignores_end:
            table = table[table.index < pd.Timestamp(end)]
        if table.empty:
            return self._fail(YFPricesMissingError(self.ticker, ""))

        table = table.copy()
        table["Volume"] = table["Volume"].fillna(0)
        if auto_adjust:
            table[["Open", "High", "Low", "Close"]] *= yahoo.adjustment[self.ticker]
        if not keepna:
            table = table[~(table.isna() | (table == 0)).all(axis=1)]
        if not actions:
            table = table[PRICES]
        table.index = table.index.tz_localize("America/New_York").rename("Date")
        return table

    @staticmethod
    def _fail(error: Exception) -> pd.DataFrame:
        if isinstance(error, YFRateLimitError) or not yf.config.debug.hide_exceptions:
            raise error
        return pd.DataFrame(columns=PRICES)
