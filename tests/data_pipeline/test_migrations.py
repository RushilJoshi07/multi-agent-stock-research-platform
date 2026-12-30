"""The database tables, as Alembic builds them on the real test database."""

import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect, text

from core.db import make_engine
from core.db_guard import OldDatabaseRefused
from data_pipeline.db.migrate import upgrade_to_head
from data_pipeline.db.models import Base
from support import is_test_database

ROOT = Path(__file__).resolve().parents[2]
TABLES = {
    "price_bars",
    "corporate_actions_log",
    "universe_snapshots",
    "ticker_metadata",
    "ingestion_runs",
    "ingestion_run_tickers",
    "close_changes",
}
# Phase 2, migrations 0004 and 0005.
SOURCE_TABLES = {
    "source_fetches",
    "companies",
    "filings",
    "financial_facts",
    "financial_ratios",
    "debt_totals",
    "news_articles",
    "news_article_tickers",
    "quotes",
    "position_snapshots",
    "paper_orders",
}


# A schema of its own inside the test database, so a build from nothing can be tested every run.
FRESH_SCHEMA = "fresh_build"
# Refused by name. On Fathom's own port, so even a broken guard can't reach the old server.
REFUSED_URL = "postgresql://fathom:change-me-local@localhost:5433/strategy_research"


@pytest.fixture(scope="module")
def fresh_engine(engine: Engine) -> Iterator[Engine]:
    """Every migration applied to an empty schema, just now. The test database itself stays
    migrated between runs, so on its own it would hide a mistake in a migration edited later."""

    def drop_schema() -> None:
        with engine.begin() as conn:
            current = conn.execute(text("SELECT current_database()")).scalar_one()
            assert is_test_database(current), f"refusing to drop a schema in {current!r}"
            conn.execute(text(f"DROP SCHEMA IF EXISTS {FRESH_SCHEMA} CASCADE"))

    drop_schema()
    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {FRESH_SCHEMA}"))
    url = engine.url.update_query_dict({"options": f"-csearch_path={FRESH_SCHEMA}"})
    upgrade_to_head(url.render_as_string(hide_password=False))
    fresh = make_engine(url.render_as_string(hide_password=False))
    yield fresh
    fresh.dispose()
    drop_schema()


def test_migrations_build_exactly_these_tables(fresh_engine: Engine) -> None:
    tables = set(inspect(fresh_engine).get_table_names(schema=FRESH_SCHEMA))
    assert tables == TABLES | SOURCE_TABLES | {"alembic_version"}


def test_models_and_migrated_tables_agree(fresh_engine: Engine) -> None:
    """No drift: a model edited without a migration (or the reverse) fails here."""
    with fresh_engine.connect() as conn:
        assert conn.execute(text("SELECT current_schema()")).scalar_one() == FRESH_SCHEMA
        context = MigrationContext.configure(
            conn, opts={"compare_type": True, "compare_server_default": True}
        )
        assert compare_metadata(context, Base.metadata) == []


def test_primary_keys_and_foreign_key(fresh_engine: Engine) -> None:
    inspector = inspect(fresh_engine)
    keys = {t: inspector.get_pk_constraint(t)["constrained_columns"] for t in TABLES}
    assert keys == {
        "price_bars": ["ticker", "date"],
        "corporate_actions_log": ["id"],
        "universe_snapshots": ["snapshot_at", "ticker"],
        "ticker_metadata": ["ticker"],
        "ingestion_runs": ["id"],
        "ingestion_run_tickers": ["id"],
        "close_changes": ["run_id", "ticker", "date", "kind"],
    }
    [fk] = inspector.get_foreign_keys("ingestion_run_tickers")
    assert (fk["constrained_columns"], fk["referred_table"]) == (["run_id"], "ingestion_runs")


PLANT_ACTION = text(
    "INSERT INTO corporate_actions_log (ticker, action_type, action_date, value, detected_at) "
    "VALUES ('PLANTED', 'split', '2026-01-02', 2, now()) RETURNING id"
)


def test_upgrading_twice_keeps_the_data(session_factory) -> None:
    with session_factory() as session:
        session.execute(PLANT_ACTION)
        session.commit()
        upgrade_to_head(session.get_bind().url.render_as_string(hide_password=False))
        count = text("SELECT count(*) FROM corporate_actions_log")
        assert session.execute(count).scalar_one() == 1


def test_db_session_empties_every_table_and_restarts_ids(request, migrated_engine) -> None:
    """Plant a row first, so this fails if the fixture stops truncating."""
    with migrated_engine.begin() as conn:
        conn.execute(PLANT_ACTION)
        conn.execute(PLANT_ACTION)
    db_session = request.getfixturevalue("db_session")
    for table in TABLES | SOURCE_TABLES:
        assert db_session.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0
    assert db_session.execute(PLANT_ACTION).scalar_one() == 1


def test_migrations_refuse_the_old_database() -> None:
    """Alembic goes through core.db.make_engine, so the old-database guard applies to it."""
    with pytest.raises(OldDatabaseRefused):
        upgrade_to_head(REFUSED_URL)


def test_alembic_command_line_refuses_the_old_database(monkeypatch) -> None:
    """The same through the `alembic` command, which reads DATABASE_URL itself."""
    monkeypatch.setenv("DATABASE_URL", REFUSED_URL)
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "current"], cwd=ROOT, capture_output=True, text=True
    )
    assert result.returncode != 0
    assert "OldDatabaseRefused" in result.stderr
