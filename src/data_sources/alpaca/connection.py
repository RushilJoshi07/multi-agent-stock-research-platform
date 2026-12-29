"""The two addresses at Alpaca, the check that it is the paper account, and small shared readers.

The clients made here can only read. The one that can send an order is in `orders`.
"""

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any, NoReturn

from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings
from data_sources.client import SourceClient
from data_sources.formats import Source

DATA_URL = "https://data.alpaca.markets"
PAPER_URL = "https://paper-api.alpaca.markets"


class NotPaper(Exception):
    """The settings don't say, exactly, that this is the paper account."""


class AlpacaReader(SourceClient):
    """Reads from one of Alpaca's addresses with the keys from the settings."""

    def __init__(self, url: str, settings: Settings, session_factory: sessionmaker[Session]):
        if url not in (DATA_URL, PAPER_URL):
            raise ValueError("not an address of Alpaca's that Fathom may use")
        if url == PAPER_URL:
            check_paper(settings)
        headers = {
            "APCA-API-KEY-ID": settings.alpaca_api_key_id.get_secret_value(),
            "APCA-API-SECRET-KEY": settings.alpaca_api_secret_key.get_secret_value(),
        }
        super().__init__(Source.ALPACA, url, headers, session_factory, settings.source_cache_dir)

    def send(self, path: str, body: Mapping[str, str]) -> NoReturn:
        raise PermissionError("only data_sources.alpaca.orders can send anything to Alpaca")


class DataClient(AlpacaReader):
    """Market data. This address knows nothing about accounts or orders."""

    def __init__(self, settings: Settings, session_factory: sessionmaker[Session]):
        super().__init__(DATA_URL, settings, session_factory)


class PaperClient(AlpacaReader):
    """The paper account."""

    def __init__(self, settings: Settings, session_factory: sessionmaker[Session]):
        super().__init__(PAPER_URL, settings, session_factory)


def check_paper(settings: Settings) -> None:
    """Exact comparisons on purpose: "True" or an address that only starts the same is refused.
    The message leaves out what was found, in case a key was put on the wrong line."""
    if settings.alpaca_paper != "true":
        raise NotPaper('ALPACA_PAPER must be exactly "true"')
    if settings.alpaca_trading_url != PAPER_URL:
        raise NotPaper(f"ALPACA_TRADING_URL must be exactly {PAPER_URL}")


# Fathom writes BRK-B, as Yahoo does. Alpaca writes BRK.B. NOT CONFIRMED on a real answer: the dot
# comes from a post in Alpaca's forum about quotes.


def to_alpaca(ticker: str) -> str:
    return ticker.replace("-", ".")


def from_alpaca(symbol: str) -> str:
    return symbol.replace(".", "-")


def number(value: Any) -> Decimal:
    """A number from an answer, as text or as a JSON number. Raises ValueError for anything else."""
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        raise ValueError(f"not a number: {value!r}")
    try:
        parsed = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"not a number: {value!r}") from None
    if not parsed.is_finite():
        raise ValueError(f"not a finite number: {value!r}")
    return parsed
