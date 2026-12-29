"""How Alembic reaches the database.

Every connection goes through core.db.make_engine, so the old-database guard applies here too.
On the command line the target and the mode must be named: `-x database=<name> -x mode=apply`
(data_pipeline.db.target). `mode=rehearse` runs the migrations in one transaction and undoes them.
Python callers (data_pipeline.db.migrate) pass a URL instead.
"""

from alembic import context
from sqlalchemy import text

import data_sources.models  # noqa: F401  (adds its tables to Base.metadata)
from core.config import get_settings
from core.db import make_engine
from data_pipeline.db.models import Base
from data_pipeline.db.target import migration_target

if context.is_offline_mode():
    raise SystemExit("Offline (--sql) mode is not supported: it would skip the database guard.")

options = context.get_x_argument(as_dictionary=True)
url = context.config.attributes.get("url") or migration_target(get_settings().database_url, options)
rehearsal = options.get("mode") == "rehearse"

engine = make_engine(url)
try:
    with engine.connect() as connection:
        reached = connection.execute(text("SELECT current_database()")).scalar_one()
        connection.rollback()
        # Begun here, before Alembic starts, so Alembic joins it and can't commit it.
        undo = connection.begin() if rehearsal else None
        context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
        if undo:
            undo.rollback()
            print(f"Rehearsal on {reached!r} finished without an error, and was undone.")
finally:
    engine.dispose()
