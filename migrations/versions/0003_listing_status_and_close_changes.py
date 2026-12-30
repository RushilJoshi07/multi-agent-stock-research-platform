"""Which stocks stopped trading, and which stored closes were corrected.

Adds columns and one table. No stored value changes.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-29
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ticker_metadata", sa.Column("last_trading_day", sa.Date()))
    op.add_column("ticker_metadata", sa.Column("status_reason", sa.Text()))
    op.add_column("ticker_metadata", sa.Column("status_source", sa.Text()))
    op.add_column("ticker_metadata", sa.Column("successor", sa.String(16)))
    op.create_check_constraint(
        "ck_ticker_metadata_stopped_has_evidence",
        "ticker_metadata",
        "listing_status IS NULL OR listing_status = 'active' OR (listing_status IN "
        "('delisted', 'renamed') AND last_trading_day IS NOT NULL AND status_reason IS NOT "
        "NULL AND status_source IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_ticker_metadata_renamed_has_successor",
        "ticker_metadata",
        "listing_status IS DISTINCT FROM 'renamed' OR successor IS NOT NULL",
    )
    op.add_column("ingestion_runs", sa.Column("values_changed", sa.Integer()))
    op.create_table(
        "close_changes",
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("ticker", sa.String(16), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("kind", sa.String(3), nullable=False),
        sa.Column("old_close", sa.Numeric(18, 6), nullable=False),
        sa.Column("new_close", sa.Numeric(18, 6), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["ingestion_runs.id"]),
        sa.PrimaryKeyConstraint("run_id", "ticker", "date", "kind"),
    )


def downgrade() -> None:
    # Undoing this would drop the record of corrected closes and of why stocks stopped trading.
    raise NotImplementedError("0003 has no downgrade: it would delete recorded evidence.")
