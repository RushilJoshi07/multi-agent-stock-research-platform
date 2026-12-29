"""Finnhub's address and key, and the one question Fathom asks it."""

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings
from data_sources.client import Answer, SourceClient, SourceUnavailable
from data_sources.formats import Outcome, Source

URL = "https://finnhub.io/api/v1"
COMPANY_NEWS = "/company-news"


class FinnhubClient(SourceClient):
    def __init__(self, settings: Settings, session_factory: sessionmaker[Session]) -> None:
        headers = {"X-Finnhub-Token": settings.finnhub_api_key.get_secret_value()}
        super().__init__(Source.FINNHUB, URL, headers, session_factory, settings.source_cache_dir)

    def company_news(self, ticker: str, first: date, last: date, cache_for: timedelta) -> Answer:
        """The articles about `ticker` from `first` to `last`, both included."""
        return self.get(COMPANY_NEWS, question(ticker, first, last), cache_for)

    def record_unchecked(self, ticker: str, first: date, last: date, reason: str) -> None:
        """Note that the answers about these days may lack articles, because the check for that got
        no answer. Known by its 0 attempts; read.py then doesn't rely on those answers."""
        now = datetime.now(tz=UTC)
        params = question(ticker, first, last)
        self._record(COMPANY_NEWS, params, Outcome.UNAVAILABLE, now, 0, None, reason)

    def _ask(self, method: str, path: str, content: dict[str, str]) -> tuple[Any, int]:
        # Checked here, before the answer is written down: an answer that isn't a list must be
        # recorded as "unavailable". As "ok" or "empty" it would later be read as "no news".
        data, status = super()._ask(method, path, content)
        if not isinstance(data, list):
            raise SourceUnavailable(self.source, "the answer is not a list of articles", status)
        return data, status


def question(ticker: str, first: date, last: date) -> dict[str, str]:
    return {"symbol": to_finnhub(ticker), "from": first.isoformat(), "to": last.isoformat()}


def to_finnhub(ticker: str) -> str:
    # Fathom writes BRK-B, as Yahoo does. Finnhub is said to write BRK.B (not confirmed).
    return ticker.replace("-", ".")
