from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
import yfinance as yf
from fake_yahoo import FakeYahoo

from data_pipeline.fetch import client


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("RETRY_WAIT_S", "RATE_LIMIT_WAIT_S", "PAUSE_BETWEEN_TICKERS_S"):
        monkeypatch.setattr(client, name, 0)


@pytest.fixture
def yahoo(monkeypatch: pytest.MonkeyPatch) -> FakeYahoo:
    fake = FakeYahoo()
    monkeypatch.setattr(yf, "Ticker", fake.Ticker)
    return fake


@pytest.fixture
def monday_evening() -> datetime:
    """Monday 2026-11-16, 19:00 in New York: the last completed session is that Monday."""
    return datetime(2026, 11, 16, 19, 0, tzinfo=ZoneInfo("America/New_York"))


@pytest.fixture
def week() -> list[date]:
    """The five sessions up to that Monday."""
    return [date(2026, 11, day) for day in (10, 11, 12, 13, 16)]
