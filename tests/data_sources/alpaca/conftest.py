import pytest
from pydantic import SecretStr

from core.config import Settings
from data_sources import client as client_module
from data_sources.formats import Source


@pytest.fixture
def settings(tmp_path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Made-up keys. Every value is given here, so neither .env nor the environment matters."""
    monkeypatch.setitem(client_module.PACERS, Source.ALPACA, client_module.Pacer(1_000_000))
    return Settings(
        _env_file=None,
        alpaca_api_key_id=SecretStr("TEST-ID"),
        alpaca_api_secret_key=SecretStr("TEST-SECRET"),
        alpaca_paper="true",
        alpaca_trading_url="https://paper-api.alpaca.markets",
        source_cache_dir=tmp_path,
    )
