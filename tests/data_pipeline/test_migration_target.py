"""A migration names its database, and touches the real one only when told to twice.

Background: on 2026-12-28 a hand-written rehearsal changed the real `fathom` database, because its
BEGIN was lost (docs/explanations/phase-1/step-07-time-zones.md).
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import Engine, inspect, text

from core.config import get_settings
from data_pipeline.db.migrate import upgrade_to_head
from data_pipeline.db.target import TargetRefused, migration_target

ROOT = Path(__file__).resolve().parents[2]
SERVER = "postgresql://fathom:change-me-local@localhost:5433"
SCHEMA = "rehearsal"


def target(**options: str) -> str:
    options = {"mode": "apply", **options}
    return migration_target(f"{SERVER}/fathom", options).render_as_string(hide_password=False)


def test_the_named_database_replaces_the_one_in_the_setting() -> None:
    assert target(database="fathom_phase2") == f"{SERVER}/fathom_phase2"


def test_no_name_is_refused_even_though_a_setting_exists() -> None:
    with pytest.raises(TargetRefused, match="database="):
        target()


@pytest.mark.parametrize("extra", [{}, {"confirm": "yes"}, {"confirm": "fathom_test"}])
def test_the_real_database_needs_its_name_a_second_time(extra: dict[str, str]) -> None:
    with pytest.raises(TargetRefused, match="confirm=fathom"):
        target(database="fathom", **extra)


def test_a_rehearsal_on_the_real_database_needs_it_too() -> None:
    with pytest.raises(TargetRefused, match="confirm=fathom"):
        target(database="fathom", mode="rehearse")


def test_the_real_database_is_allowed_when_confirmed() -> None:
    assert target(database="fathom", confirm="fathom") == f"{SERVER}/fathom"


@pytest.mark.parametrize("option", [{"mode": "rehearsal"}, {"mode": ""}, {"rehearse": "yes"}])
def test_a_misspelt_rehearsal_is_refused_not_applied(option: dict[str, str]) -> None:
    with pytest.raises(TargetRefused, match="rehears"):
        target(database="fathom_test", **option)


def test_without_a_mode_nothing_runs() -> None:
    with pytest.raises(TargetRefused, match="mode="):
        migration_target(f"{SERVER}/fathom", {"database": "fathom_test"})


def test_python_callers_cannot_migrate_the_real_database_either() -> None:
    with pytest.raises(TargetRefused, match="fathom"):
        upgrade_to_head(f"{SERVER}/fathom")
    with pytest.raises(TargetRefused, match="fathom"):
        upgrade_to_head(f"{SERVER}/fathom_test?dbname=fathom")


@pytest.fixture
def empty_schema(engine: Engine):
    """An empty schema in the test database, reached only by processes that set PGOPTIONS."""
    with engine.begin() as conn:
        conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
        conn.execute(text(f"CREATE SCHEMA {SCHEMA}"))
    yield engine
    with engine.begin() as conn:
        conn.execute(text(f"DROP SCHEMA {SCHEMA} CASCADE"))


def alembic(engine: Engine, *options: str) -> subprocess.CompletedProcess:
    env = {
        **os.environ,
        "DATABASE_URL": get_settings().database_url_test,
        "PGOPTIONS": f"-csearch_path={SCHEMA}",
    }
    arguments = [part for option in options for part in ("-x", option)]
    command = [sys.executable, "-m", "alembic", *arguments, "upgrade", "head"]
    return subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)


def test_a_rehearsal_runs_every_migration_and_leaves_nothing_behind(empty_schema: Engine) -> None:
    name = f"database={empty_schema.url.database}"

    rehearsal = alembic(empty_schema, name, "mode=rehearse")
    assert rehearsal.returncode == 0, rehearsal.stderr
    assert "undone" in rehearsal.stdout
    assert inspect(empty_schema).get_table_names(schema=SCHEMA) == []

    # The same command without the rehearsal does build the tables, so the check above can fail.
    assert alembic(empty_schema, name, "mode=apply").returncode == 0
    assert "price_bars" in inspect(empty_schema).get_table_names(schema=SCHEMA)


def test_the_command_line_without_a_name_changes_nothing(empty_schema: Engine) -> None:
    result = alembic(empty_schema)
    assert result.returncode != 0
    assert "TargetRefused" in result.stderr
    assert inspect(empty_schema).get_table_names(schema=SCHEMA) == []


@pytest.mark.parametrize(
    "words",
    [
        [],
        ["DB=fathom_test"],
        # make ignores a variable it doesn't know. Without a required MODE, these two would have
        # migrated the real database.
        ["DB=fathom", "CONFIRM=fathom", "REHEARSAL=yes"],
        ["DB=fathom", "CONFIRM=fathom", "REHEARSE="],
    ],
)
def test_make_migrate_runs_nothing_without_a_name_and_a_mode(words: list[str]) -> None:
    """`make -n` prints what would run, so a broken guard shows here and changes nothing."""
    result = subprocess.run(
        ["make", "-n", "migrate", *words], cwd=ROOT, capture_output=True, text=True
    )
    assert "alembic" not in result.stdout
    assert result.returncode != 0
