"""Tables for filings, news, quotes, positions and paper orders.

Adds ten tables. Touches no existing one.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-29
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "source_fetches",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("endpoint", sa.String(length=256), nullable=False),
        sa.Column("params", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_source_fetches_question",
        "source_fetches",
        ["source", "endpoint", "fetched_at"],
        unique=False,
    )
    op.create_table(
        "companies",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("ticker", sa.String(length=16), nullable=False),
        sa.Column("cik", sa.String(length=10), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "stored_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("fetch_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["fetch_id"], ["source_fetches.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "ticker", "cik", "valid_from", "valid_to", postgresql_nulls_not_distinct=True
        ),
    )
    op.create_index(op.f("ix_companies_available_at"), "companies", ["available_at"], unique=False)
    op.create_index(op.f("ix_companies_cik"), "companies", ["cik"], unique=False)
    op.create_table(
        "filings",
        sa.Column("accession_number", sa.String(length=20), nullable=False),
        sa.Column("cik", sa.String(length=10), nullable=False),
        sa.Column("form", sa.String(length=16), nullable=False),
        sa.Column("filed_date", sa.Date(), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("period_end", sa.Date(), nullable=True),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "stored_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("fetch_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["fetch_id"], ["source_fetches.id"]),
        sa.PrimaryKeyConstraint("cik", "accession_number"),
    )
    op.create_index(op.f("ix_filings_available_at"), "filings", ["available_at"], unique=False)
    op.create_table(
        "news_articles",
        sa.Column("article_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("headline", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=256), nullable=True),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "stored_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("fetch_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["fetch_id"], ["source_fetches.id"]),
        sa.PrimaryKeyConstraint("article_id"),
    )
    op.create_index(
        op.f("ix_news_articles_available_at"), "news_articles", ["available_at"], unique=False
    )
    op.create_table(
        "paper_orders",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("client_order_id", sa.String(length=48), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("ticker", sa.String(length=16), nullable=False),
        sa.Column("side", sa.String(length=4), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=9), nullable=False),
        sa.Column("order_type", sa.String(length=16), nullable=False),
        sa.Column("time_in_force", sa.String(length=8), nullable=False),
        sa.Column("limit_price", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("broker_order_id", sa.String(length=64), nullable=True),
        sa.Column("filled_quantity", sa.Numeric(precision=18, scale=9), nullable=True),
        sa.Column("filled_average_price", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("fetch_id", sa.Integer(), nullable=True),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "stored_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint("side IN ('buy', 'sell')", name="ck_paper_orders_side"),
        sa.CheckConstraint("quantity > 0", name="ck_paper_orders_quantity"),
        sa.ForeignKeyConstraint(["fetch_id"], ["source_fetches.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_paper_orders_available_at"), "paper_orders", ["available_at"], unique=False
    )
    op.create_index(
        "uq_paper_orders_one_intent",
        "paper_orders",
        ["client_order_id"],
        unique=True,
        postgresql_where=sa.text("status = 'intended'"),
    )
    op.create_table(
        "position_snapshots",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("ticker", sa.String(length=16), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=9), nullable=False),
        sa.Column("average_entry_price", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("market_value", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "stored_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("fetch_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["fetch_id"], ["source_fetches.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("fetch_id", "ticker"),
    )
    op.create_index(
        op.f("ix_position_snapshots_available_at"),
        "position_snapshots",
        ["available_at"],
        unique=False,
    )
    op.create_table(
        "quotes",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("ticker", sa.String(length=16), nullable=False),
        sa.Column("feed", sa.String(length=8), nullable=False),
        sa.Column("bid_price", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("bid_size", sa.Integer(), nullable=True),
        sa.Column("ask_price", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("ask_size", sa.Integer(), nullable=True),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "stored_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("fetch_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["fetch_id"], ["source_fetches.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_quotes_available_at"), "quotes", ["available_at"], unique=False)
    op.create_index("ix_quotes_ticker", "quotes", ["ticker", "available_at"], unique=False)
    op.create_table(
        "financial_facts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("cik", sa.String(length=10), nullable=False),
        sa.Column("accession_number", sa.String(length=20), nullable=False),
        sa.Column("figure", sa.String(length=32), nullable=False),
        sa.Column("value", sa.Numeric(precision=28, scale=6), nullable=True),
        sa.Column("missing_reason", sa.Text(), nullable=True),
        sa.Column("unit", sa.String(length=32), nullable=True),
        sa.Column("concept", sa.String(length=256), nullable=True),
        sa.Column("period_start", sa.Date(), nullable=True),
        sa.Column("period_end", sa.Date(), nullable=True),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "stored_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("fetch_id", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "(value IS NULL) = (missing_reason IS NOT NULL)", name="ck_financial_facts_missing"
        ),
        sa.CheckConstraint(
            "value IS NULL OR (unit IS NOT NULL AND concept IS NOT NULL "
            "AND period_end IS NOT NULL)",
            name="ck_financial_facts_traceable",
        ),
        sa.ForeignKeyConstraint(
            ["cik", "accession_number"], ["filings.cik", "filings.accession_number"]
        ),
        sa.ForeignKeyConstraint(["fetch_id"], ["source_fetches.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "cik",
            "accession_number",
            "figure",
            "period_start",
            "period_end",
            "concept",
            name="uq_financial_facts_filing_figure_period",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        op.f("ix_financial_facts_available_at"), "financial_facts", ["available_at"], unique=False
    )
    op.create_index(
        "ix_financial_facts_figure",
        "financial_facts",
        ["cik", "figure", "period_end"],
        unique=False,
    )
    op.create_table(
        "news_article_tickers",
        sa.Column("article_id", sa.BigInteger(), nullable=False),
        sa.Column("ticker", sa.String(length=16), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "stored_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("fetch_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["article_id"], ["news_articles.article_id"]),
        sa.ForeignKeyConstraint(["fetch_id"], ["source_fetches.id"]),
        sa.PrimaryKeyConstraint("article_id", "ticker"),
    )
    op.create_index(
        op.f("ix_news_article_tickers_available_at"),
        "news_article_tickers",
        ["available_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_news_article_tickers_ticker"), "news_article_tickers", ["ticker"], unique=False
    )
    op.create_table(
        "financial_ratios",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("cik", sa.String(length=10), nullable=False),
        sa.Column("ratio", sa.String(length=32), nullable=False),
        sa.Column("value", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("numerator_id", sa.Integer(), nullable=False),
        sa.Column("denominator_id", sa.Integer(), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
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
        sa.ForeignKeyConstraint(["denominator_id"], ["financial_facts.id"]),
        sa.ForeignKeyConstraint(["fetch_id"], ["source_fetches.id"]),
        sa.ForeignKeyConstraint(["numerator_id"], ["financial_facts.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("ratio", "numerator_id", "denominator_id"),
    )
    op.create_index(
        op.f("ix_financial_ratios_available_at"), "financial_ratios", ["available_at"], unique=False
    )
    op.create_index(
        "ix_financial_ratios_ratio",
        "financial_ratios",
        ["cik", "ratio", "period_end"],
        unique=False,
    )


def downgrade() -> None:
    # Undoing this would drop what was known when. News older than a year can't be downloaded again.
    raise NotImplementedError("0004 has no downgrade: it would delete the source data.")
