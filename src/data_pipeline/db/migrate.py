"""Run the migrations from Python (the test fixtures). On the command line use `make migrate`.
The real database is refused here."""

from pathlib import Path

from alembic import command
from alembic.config import Config

from data_pipeline.db.target import refuse_real_database

ROOT = Path(__file__).resolve().parents[3]


def upgrade_to(revision: str, url: str) -> None:
    refuse_real_database(url)
    config = Config(ROOT / "alembic.ini")
    config.attributes["url"] = url
    command.upgrade(config, revision)


def upgrade_to_head(url: str) -> None:
    upgrade_to("head", url)
