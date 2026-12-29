"""Give every timestamp a time zone, reading the old project's values as New York time.

The old project wrote UTC datetimes into columns with no time zone, on a server whose zone was
America/New_York, so Postgres stored New York wall-clock time. The evidence for each column (the
old line that wrote it, and a check against the data) is in
docs/explanations/phase-1/step-07-time-zones.md.

Rewrites price_bars (two million rows). Back up `fathom` first.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-28
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

# Each column's zone is stated on its own, because each was checked on its own.
OLD_ZONES = {
    ("price_bars", "fetched_at"): "America/New_York",
    ("ticker_metadata", "updated_at"): "America/New_York",
    ("corporate_actions_log", "detected_at"): "America/New_York",
    ("universe_snapshots", "snapshot_at"): "America/New_York",
    ("ingestion_runs", "started_at"): "America/New_York",
    ("ingestion_runs", "finished_at"): "America/New_York",
}


def upgrade() -> None:
    for (table, column), zone in OLD_ZONES.items():
        op.execute(
            f"ALTER TABLE {table} ALTER COLUMN {column} TYPE timestamptz "
            f"USING {column} AT TIME ZONE '{zone}'"
        )


def downgrade() -> None:
    for (table, column), zone in OLD_ZONES.items():
        op.execute(
            f"ALTER TABLE {table} ALTER COLUMN {column} TYPE timestamp "
            f"USING {column} AT TIME ZONE '{zone}'"
        )
