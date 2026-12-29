import yfinance as yf

from data_pipeline.fetch.client import FetchError, fetch_error


def fetch_metadata(ticker: str) -> dict[str, str | None]:
    """Sector, industry and listing_status. A value is None when Yahoo has none (common for ETFs).

    One attempt, no retries: the next run that stores prices asks again. Raises FetchError.
    """
    try:
        info = yf.Ticker(ticker).info
    except Exception as exc:
        raise fetch_error(exc) from exc

    found = {
        "sector": info.get("sector"),
        "industry": info.get("industry"),
        "listing_status": "active" if info.get("regularMarketPrice") else None,
    }
    # yfinance also hides a failed lookup as an answer with nothing useful in it.
    if not any(found.values()):
        raise FetchError("Yahoo returned no metadata")
    return {**found, "listing_status": found["listing_status"] or "unknown"}
