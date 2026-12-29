"""Every stored timestamp is an exact instant, whatever time zone the server or session uses.

The old project wrote UTC datetimes into columns with no time zone, on a server set to New York.
Postgres silently stored New York wall-clock time. On Fathom's UTC server the same code would store
UTC wall-clock time, so one column would mix two meanings four or five hours apart.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import Engine, inspect, text
from sqlalchemy.orm import Session

from core.db import make_engine
from data_pipeline.db.migrate import upgrade_to
from data_pipeline.db.models import Base, CorporateActionLog
from support import is_test_database

SCHEMA = "timestamp_build"
INSTANT = datetime(2026, 9, 8, 22, 44, 15, tzinfo=UTC)  # 18:44:15 in New York


@pytest.mark.parametrize("zone", ["UTC", "America/New_York"])
def test_a_written_instant_reads_back_as_the_same_instant(db_session: Session, zone: str) -> None:
    db_session.execute(text(f"SET TIME ZONE '{zone}'"))
    db_session.add(
        CorporateActionLog(
            ticker="X",
            action_type="split",
            action_date=date(2026, 9, 8),
            value=2,
            detected_at=INSTANT,
        )
    )
    db_session.flush()
    db_session.expire_all()
    db_session.execute(text("SET TIME ZONE 'UTC'"))
    stored = db_session.query(CorporateActionLog).one().detected_at
    assert stored.tzinfo is not None, "stored without a time zone, so its meaning is a guess"
    assert stored == INSTANT


def test_no_table_has_a_timestamp_without_a_zone(migrated_engine: Engine) -> None:
    naive = [
        f"{table}.{column['name']}"
        for table in Base.metadata.tables
        for column in inspect(migrated_engine).get_columns(table)
        if hasattr(column["type"], "timezone") and not column["type"].timezone
    ]
    assert naive == []


@pytest.fixture
def old_style_engine(engine: Engine) -> Iterator[Engine]:
    """An empty schema at migration 0001: naive timestamps, as in the old database."""

    def drop_schema() -> None:
        with engine.begin() as conn:
            current = conn.execute(text("SELECT current_database()")).scalar_one()
            assert is_test_database(current), f"refusing to drop a schema in {current!r}"
            conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))

    drop_schema()
    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {SCHEMA}"))
    url = engine.url.update_query_dict({"options": f"-csearch_path={SCHEMA}"})
    old = make_engine(url.render_as_string(hide_password=False))
    upgrade_to("0001", url.render_as_string(hide_password=False))
    yield old
    old.dispose()
    drop_schema()


def test_migration_reads_old_values_as_new_york_time(old_style_engine: Engine) -> None:
    """One row per timestamp column, in summer (New York is UTC-4) and in winter (UTC-5)."""
    summer, winter = "2026-09-08 18:44:15.879362", "2026-01-15 12:00:00"
    with old_style_engine.begin() as conn:
        for ticker, at in (("S", summer), ("W", winter)):
            values = {"t": ticker, "at": at}
            for statement in (
                "INSERT INTO price_bars VALUES (:t, '2026-01-02', 1,1,1,1,1, 1,1,1,1,1, :at)",
                "INSERT INTO ticker_metadata VALUES (:t, null, null, null, :at)",
                "INSERT INTO corporate_actions_log (ticker, action_type, action_date, value, "
                "detected_at) VALUES (:t, 'split', '2026-01-02', 2, :at)",
                "INSERT INTO universe_snapshots VALUES (:at, :t, 'Name', null, null)",
                "INSERT INTO ingestion_runs VALUES (:t, :at, :at, 'success')",
                "INSERT INTO ingestion_runs VALUES (:t || '-running', :at, null, 'in_progress')",
            ):
                conn.execute(text(statement), values)

    upgrade_to("0002", old_style_engine.url.render_as_string(hide_password=False))

    expected = {
        "S": datetime(2026, 9, 8, 22, 44, 15, 879362, tzinfo=UTC),
        "W": datetime(2026, 1, 15, 17, 0, tzinfo=UTC),
    }
    old_style_engine.dispose()
    with old_style_engine.connect() as conn:
        for table, column, key in (
            ("price_bars", "fetched_at", "ticker"),
            ("ticker_metadata", "updated_at", "ticker"),
            ("corporate_actions_log", "detected_at", "ticker"),
            ("universe_snapshots", "snapshot_at", "ticker"),
            ("ingestion_runs", "started_at", "id"),
            ("ingestion_runs", "finished_at", "id"),
        ):
            rows = conn.execute(text(f"SELECT {key}, {column} FROM {table}")).all()
            got = {k: v for k, v in rows if not k.endswith("-running")}
            assert got == expected, f"{table}.{column}"
        running = "SELECT finished_at FROM ingestion_runs WHERE id = 'S-running'"
        assert conn.execute(text(running)).scalar_one() is None
