"""The six price and universe tables, exactly as the old project had them.

Exact, including `timestamp without time zone`, so the old rows can be restored and compared with
the old database byte for byte. Migration 0002 then gives the timestamps their time zone.

Revision ID: 0001
Revises:
Create Date: 2026-12-28
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _price(name: str) -> sa.Column:
    return sa.Column(name, sa.Numeric(18, 6), nullable=False)


def upgrade() -> None:
    op.create_table(
        "price_bars",
        sa.Column("ticker", sa.String(16), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        _price("raw_open"),
        _price("raw_high"),
        _price("raw_low"),
        _price("raw_close"),
        sa.Column("raw_volume", sa.BigInteger(), nullable=False),
        _price("adj_open"),
        _price("adj_high"),
        _price("adj_low"),
        _price("adj_close"),
        sa.Column("adj_volume", sa.BigInteger(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("ticker", "date"),
    )
    op.create_table(
        "ticker_metadata",
        sa.Column("ticker", sa.String(16), nullable=False),
        sa.Column("sector", sa.String(128)),
        sa.Column("industry", sa.String(128)),
        sa.Column("listing_status", sa.String(32)),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("ticker"),
    )
    op.create_table(
        "corporate_actions_log",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("ticker", sa.String(16), nullable=False),
        sa.Column("action_type", sa.String(16), nullable=False),
        sa.Column("action_date", sa.Date(), nullable=False),
        _price("value"),
        sa.Column("detected_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_corporate_actions_log_ticker", "corporate_actions_log", ["ticker"])
    op.create_table(
        "universe_snapshots",
        sa.Column("snapshot_at", sa.DateTime(), nullable=False),
        sa.Column("ticker", sa.String(16), nullable=False),
        sa.Column("security_name", sa.String(256), nullable=False),
        sa.Column("gics_sector", sa.String(128)),
        sa.Column("gics_sub_industry", sa.String(128)),
        sa.PrimaryKeyConstraint("snapshot_at", "ticker"),
    )
    op.create_table(
        "ingestion_runs",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime()),
        sa.Column("status", sa.String(16), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "ingestion_run_tickers",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("ticker", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("rows_written", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text()),
        sa.ForeignKeyConstraint(["run_id"], ["ingestion_runs.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ingestion_run_tickers_run_id", "ingestion_run_tickers", ["run_id"])


def downgrade() -> None:
    # Undoing this would drop the tables, and with them the price history.
    raise NotImplementedError("0001 has no downgrade: it would delete the price history.")
