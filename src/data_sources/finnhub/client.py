"""Finnhub's address and key, and the one question Fathom asks it.

Besides questions, source_fetches holds two kinds of notes about news, both with 0 attempts:
"unavailable" for answers that can't be relied on (record_doubt), and "ok" for answers whose
articles are stored (written by fetch.py). They are not answers from Finnhub.
"""

from datetime import UTC, date, datetime, timedelta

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
        params = question(ticker, first, last)
        # Only [] means "no news". {} or null is an answer nobody understands.
        answer = self.get(COMPANY_NEWS, params, cache_for, is_empty=lambda data: data == [])
        if not isinstance(answer.data, list):
            # source_fetches already says "ok" for it. The note keeps readers from relying on that.
            reason = "the answer is not a list of articles"
            self.record_doubt(ticker, first, last, reason)
            raise SourceUnavailable(self.source, reason)
        return answer

    def record_doubt(self, ticker: str, first: date, last: date, reason: str) -> None:
        """Note that the answers about these days can't be relied on. Known by its 0 attempts."""
        now = datetime.now(tz=UTC)
        params = question(ticker, first, last)
        self._record(COMPANY_NEWS, params, Outcome.UNAVAILABLE, now, 0, None, reason)


def question(ticker: str, first: date, last: date) -> dict[str, str]:
    return {"symbol": to_finnhub(ticker), "from": first.isoformat(), "to": last.isoformat()}


def to_finnhub(ticker: str) -> str:
    # Fathom writes BRK-B, as Yahoo does. Finnhub is said to write BRK.B (not confirmed).
    return ticker.replace("-", ".")
