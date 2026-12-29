from dataclasses import dataclass

import yfinance as yf

from data_pipeline.fetch.client import FetchError, fetch_error, yahoo_errors_raised


@dataclass(frozen=True)
class Metadata:
    # sector, industry and listing_status. None where Yahoo gave nothing.
    values: dict[str, str | None]
    # The names that should have had a value.
    missing: list[str]


def fetch_metadata(ticker: str) -> Metadata:
    """One attempt, no retries: the next run that stores prices asks again. Raises FetchError."""
    try:
        with yahoo_errors_raised():
            info = yf.Ticker(ticker).info
    except Exception as exc:
        raise fetch_error(exc) from exc

    values = {
        "sector": info.get("sector"),
        "industry": info.get("industry"),
        "listing_status": "active" if info.get("regularMarketPrice") else None,
    }
    if not any(values.values()):
        raise FetchError("Yahoo returned no metadata")
    # A fund has no sector or industry.
    due = ["listing_status"] if info.get("quoteType") == "ETF" else list(values)
    return Metadata(values, [name for name in due if values[name] is None])
