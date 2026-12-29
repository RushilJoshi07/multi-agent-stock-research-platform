from collections.abc import Callable
from pathlib import Path

import pytest
import requests
from finnhub_fake import FakeFinnhub
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings
from data_sources.finnhub.client import FinnhubClient


@pytest.fixture
def finnhub(monkeypatch: pytest.MonkeyPatch) -> FakeFinnhub:
    fake = FakeFinnhub()
    monkeypatch.setattr(requests, "request", fake.request)
    return fake


@pytest.fixture
def settings(tmp_path: Path, engine: Engine) -> Settings:
    return Settings(
        _env_file=None,
        finnhub_api_key="SECRET-KEY",
        source_cache_dir=tmp_path,
        database_url=engine.url.render_as_string(hide_password=False),
    )


@pytest.fixture
def news_client(
    make_client: Callable, settings: Settings, session_factory: sessionmaker[Session]
) -> FinnhubClient:
    """`make_client` is asked for because it switches the waiting between requests off."""
    return FinnhubClient(settings, session_factory)
