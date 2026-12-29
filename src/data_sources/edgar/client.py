"""The three questions Fathom asks the SEC (EDGAR). Free, no key, but every request must say who is
asking, so the client refuses to start without a real contact line."""

from datetime import timedelta
from pathlib import Path
from typing import Any

from pydantic import SecretStr
from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings, get_settings
from data_sources.client import Answer, SourceClient, SourceUnavailable
from data_sources.formats import Source

TICKER_LIST = "/files/company_tickers.json"
# The list changes a few times a week. Filings can arrive at any hour, so they are kept shorter.
KEEP_TICKERS = timedelta(days=1)
KEEP_COMPANY = timedelta(hours=1)


class ContactMissing(Exception):
    """SEC_EDGAR_USER_AGENT is empty or still the example. Never shows the line itself."""


class EdgarClient:
    """Two hosts, so two SourceClients. They share the SEC's one pacer."""

    def __init__(
        self, contact: SecretStr, session_factory: sessionmaker[Session], cache_dir: Path
    ) -> None:
        line = contact.get_secret_value().strip()
        if "@" not in line or "example.com" in line.lower():
            raise ContactMissing(
                "SEC_EDGAR_USER_AGENT needs a name and a real email address: the SEC requires it"
            )
        headers = {"User-Agent": line}
        self.lists = SourceClient(
            Source.SEC, "https://www.sec.gov", headers, session_factory, cache_dir
        )
        self.companies = SourceClient(
            Source.SEC, "https://data.sec.gov", headers, session_factory, cache_dir
        )

    def tickers(self) -> Answer:
        """Every current ticker with its company number. Former tickers are not in it."""
        answer = self.lists.get(TICKER_LIST, cache_for=KEEP_TICKERS)
        rows = answer.data.values() if isinstance(answer.data, dict) else []
        # An empty or changed list would make every ticker look unknown.
        if not rows or not all({"cik_str", "ticker", "title"} <= set(row) for row in rows):
            raise SourceUnavailable(Source.SEC, "the ticker list has an unexpected shape")
        return answer

    def submissions(self, cik: str) -> Answer:
        """What the company filed: the newest 1,000 filings, or a year if that is more."""
        answer = self.companies.get(f"/submissions/CIK{cik}.json", cache_for=KEEP_COMPANY)
        return _about(cik, answer, "filings")

    def facts(self, cik: str) -> Answer:
        """Every figure from the company's filings. NotFound if the SEC has none."""
        path = f"/api/xbrl/companyfacts/CIK{cik}.json"
        return _about(cik, self.companies.get(path, cache_for=KEEP_COMPANY), "facts")


def _about(cik: str, answer: Answer, content: str) -> Answer:
    data: Any = answer.data
    if not isinstance(data, dict) or content not in data or int(data.get("cik", 0)) != int(cik):
        raise SourceUnavailable(Source.SEC, f"the answer has no {content} of company {cik}")
    return answer


def edgar_client(
    session_factory: sessionmaker[Session], settings: Settings | None = None
) -> EdgarClient:
    settings = settings or get_settings()
    return EdgarClient(settings.sec_edgar_user_agent, session_factory, settings.source_cache_dir)
