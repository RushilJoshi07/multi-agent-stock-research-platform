from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from the environment, then `.env`. Defaults match `.env.example`, so a fresh
    checkout works against the Compose services without a `.env` file."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "dev"
    log_level: str = "INFO"
    database_url: str = "postgresql://fathom:change-me-local@localhost:5433/fathom"
    database_url_test: str = "postgresql://fathom:change-me-local@localhost:5433/fathom_test"
    redis_url: str = "redis://localhost:6380/0"

    # Outside sources. Empty means not set up: the client then refuses to start. SecretStr prints as
    # stars, so a key can't end up in a log by accident.
    sec_edgar_user_agent: SecretStr = SecretStr("")
    finnhub_api_key: SecretStr = SecretStr("")
    alpaca_api_key_id: SecretStr = SecretStr("")
    alpaca_api_secret_key: SecretStr = SecretStr("")
    # No default that would let an order through: the orders module wants exactly "true".
    alpaca_paper: str = ""
    alpaca_trading_url: str = "https://paper-api.alpaca.markets"
    # Answers kept from the sources. Outside git: some may not be republished.
    source_cache_dir: Path = Path("data/cache")


@lru_cache
def get_settings() -> Settings:
    return Settings()
