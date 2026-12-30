"""A table for total debt that Fathom adds up from the two parts of one filing.

Adds one table. Touches no existing one.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-30
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "debt_totals",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("cik", sa.String(length=10), nullable=False),
        sa.Column("value", sa.Numeric(precision=28, scale=6), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("current_id", sa.Integer(), nullable=False),
        sa.Column("noncurrent_id", sa.Integer(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "stored_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("fetch_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["current_id"], ["financial_facts.id"]),
        sa.ForeignKeyConstraint(["fetch_id"], ["source_fetches.id"]),
        sa.ForeignKeyConstraint(["noncurrent_id"], ["financial_facts.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("current_id", "noncurrent_id"),
    )
    op.create_index(
        op.f("ix_debt_totals_available_at"), "debt_totals", ["available_at"], unique=False
    )
    op.create_index("ix_debt_totals_company", "debt_totals", ["cik", "period_end"], unique=False)


def downgrade() -> None:
    # Undoing this would drop what was shown when.
    raise NotImplementedError("0005 has no downgrade: it would delete stored totals.")
