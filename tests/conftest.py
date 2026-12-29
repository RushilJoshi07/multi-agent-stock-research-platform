import os
import uuid
from collections.abc import Iterator

import pandas as pd
import pytest
import redis
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, make_url, text
from sqlalchemy.orm import Session, sessionmaker

import data_sources.models  # noqa: F401  (adds its tables to Base.metadata)
from api.main import create_app
from core.config import get_settings
from core.db import get_engine, make_engine
from core.redis import get_redis, make_redis
from data_pipeline.db.migrate import upgrade_to_head
from data_pipeline.db.models import Base
from support import is_test_database, make_synthetic_data

# The old project's Postgres listens on 5432 (docs/decisions/0005). Tests must never reach it.
OLD_PROJECT_PG_PORT = 5432


# Ways a test can lift pytest-socket's localhost-only rule.
NETWORK_MARKERS = ("enable_socket", "allow_hosts")


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    """The safety switch for real external calls. Two rules, both in code, so no command-line
    pattern or permission setting can bypass them:
    1. A test that opens the network must be marked `live`.
    2. A `live` test runs only when FATHOM_ALLOW_LIVE=1."""
    live = item.get_closest_marker("live") is not None
    opens_network = "socket_enabled" in item.fixturenames or any(
        item.get_closest_marker(name) for name in NETWORK_MARKERS
    )
    if opens_network and not live:
        pytest.fail("A test that opens the network must also be marked live.", pytrace=False)
    if live and os.environ.get("FATHOM_ALLOW_LIVE") != "1":
        pytest.skip("live test: calls a real service, runs only with FATHOM_ALLOW_LIVE=1")


def checked_test_db_url() -> str:
    """Return DATABASE_URL_TEST, or stop the whole run before any connection is made if it
    could point at the old project's database or at a non-test database."""
    url = make_url(get_settings().database_url_test)
    port = url.port or OLD_PROJECT_PG_PORT  # no port means libpq's default, 5432
    if port == OLD_PROJECT_PG_PORT:
        pytest.exit(f"DATABASE_URL_TEST uses port {port}, the old project's Postgres. Refusing.")
    if not is_test_database(url.database):
        pytest.exit(f"DATABASE_URL_TEST database is {url.database!r}, not a fathom_test database.")
    return url.render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    eng = make_engine(checked_test_db_url())
    with eng.connect() as conn:
        current = conn.execute(text("SELECT current_database()")).scalar_one()
    if not is_test_database(current):
        pytest.exit(f"Connected to {current!r}, not a fathom_test database. Refusing.")
    yield eng
    eng.dispose()


@pytest.fixture(scope="session")
def migrated_engine(engine: Engine) -> Engine:
    """The test database with every migration applied. Tests that need no tables use `engine`,
    and tests that need no database use neither."""
    upgrade_to_head(checked_test_db_url())
    return engine


@pytest.fixture
def session_factory(migrated_engine: Engine) -> sessionmaker[Session]:
    """Sessions on the test database, with every table emptied first."""
    tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
    with migrated_engine.begin() as conn:
        # Checked again here, next to the one statement that would destroy real data.
        current = conn.execute(text("SELECT current_database()")).scalar_one()
        assert is_test_database(current), f"refusing to truncate {current!r}"
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY"))
    return sessionmaker(bind=migrated_engine)


@pytest.fixture
def db_session(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


@pytest.fixture
def synthetic_data() -> pd.DataFrame:
    return make_synthetic_data()


@pytest.fixture
def health_client_name() -> str:
    """A name no other connection has, so CLIENT LIST can find exactly this test's client."""
    return f"fathom-health-test-{uuid.uuid4().hex[:12]}"


@pytest.fixture
def redis_client(health_client_name: str) -> Iterator[redis.Redis]:
    client = make_redis(get_settings().redis_url, client_name=health_client_name)
    yield client
    client.close()


@pytest.fixture
def observer() -> Iterator[redis.Redis]:
    """A separate connection for inspecting Redis, so inspecting never changes what the
    health client's connection last ran."""
    client = make_redis(get_settings().redis_url, client_name="fathom-test-observer")
    yield client
    client.close()


@pytest.fixture
def app(engine: Engine, redis_client: redis.Redis) -> FastAPI:
    app = create_app()
    app.dependency_overrides[get_engine] = lambda: engine
    app.dependency_overrides[get_redis] = lambda: redis_client
    return app


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client
