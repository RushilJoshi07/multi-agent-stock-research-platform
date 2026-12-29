"""Run the migrations from Python (the test fixtures). On the command line use `make migrate`."""

from pathlib import Path

from alembic import command
from alembic.config import Config

ROOT = Path(__file__).resolve().parents[3]


def upgrade_to(revision: str, url: str) -> None:
    config = Config(ROOT / "alembic.ini")
    config.attributes["url"] = url
    command.upgrade(config, revision)


def upgrade_to_head(url: str) -> None:
    upgrade_to("head", url)
