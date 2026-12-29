"""How Alembic reaches the database.

Every connection goes through core.db.make_engine, so the old-database guard applies here too.
The target is DATABASE_URL, unless a caller (data_pipeline.db.migrate) passes a URL.
"""

from alembic import context

from core.config import get_settings
from core.db import make_engine
from data_pipeline.db.models import Base

if context.is_offline_mode():
    raise SystemExit("Offline (--sql) mode is not supported: it would skip the database guard.")

engine = make_engine(context.config.attributes.get("url") or get_settings().database_url)
try:
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
finally:
    engine.dispose()
