"""Tables for filings, news, quotes, positions and paper orders.

Every row says when the world could know it (`available_at`), when the source gave it to Fathom
(`fetched_at`), when it was stored (`stored_at`, set by the database) and which request it came from
(`fetch_id`). Rows are added, never overwritten: a restated figure is a new row. Read them through
data_sources.as_of.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from data_pipeline.db.models import Base


class SourceFetch(Base):
    """One question to a source and how it ended, failures included. Never holds a key."""

    __tablename__ = "source_fetches"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(16))
    endpoint: Mapped[str] = mapped_column(String(256))
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    outcome: Mapped[str] = mapped_column(String(16))  # formats.Outcome
    http_status: Mapped[int | None] = mapped_column()
    attempts: Mapped[int] = mapped_column()
    error: Mapped[str | None] = mapped_column(Text)
    requested_at: Mapped[datetime] = mapped_column()
    # When the answer arrived. Rows made from it carry this same moment as fetched_at.
    fetched_at: Mapped[datetime] = mapped_column()

    __table_args__ = (Index("ix_source_fetches_question", "source", "endpoint", "fetched_at"),)


class SourceRow:
    """The four columns every stored item has. A row made from others, such as a margin, takes the
    latest available_at and fetched_at of them."""

    available_at: Mapped[datetime] = mapped_column(index=True)
    fetched_at: Mapped[datetime] = mapped_column()
    # Never set by our code. An answer from the cache keeps its old fetched_at, so without this a
    # row stored at 15:00 could appear in a decision made at 12:00.
    stored_at: Mapped[datetime] = mapped_column(server_default=text("clock_timestamp()"))
    fetch_id: Mapped[int] = mapped_column(ForeignKey("source_fetches.id"))


class Company(SourceRow, Base):
    """Which SEC company number a ticker belongs to. The number survives a change of ticker: PSKY
    and SKYD are both 0002041610.

    The SEC's list has no dates, so available_at is the fetch time. To learn which company a
    ticker means, use as_of.company_number (decision 0012)."""

    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(String(16))
    cik: Mapped[str] = mapped_column(String(10), index=True)
    name: Mapped[str] = mapped_column(String(256))
    # The days the company used this ticker. None where the start or end isn't known.
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)

    __table_args__ = (
        UniqueConstraint(
            "ticker", "cik", "valid_from", "valid_to", postgresql_nulls_not_distinct=True
        ),
    )


class Filing(SourceRow, Base):
    """One document filed with the SEC. available_at is when the SEC accepted it. If only
    the date is known, or the filing date is later than the day it was accepted (sent in the
    evening), it is the end of the filing date. Never the end of the period it describes."""

    __tablename__ = "filings"

    # Both: one document can be filed for two companies, for example in a merger.
    cik: Mapped[str] = mapped_column(String(10), primary_key=True)
    accession_number: Mapped[str] = mapped_column(String(20), primary_key=True)
    form: Mapped[str] = mapped_column(String(16))
    filed_date: Mapped[date] = mapped_column(Date)
    accepted_at: Mapped[datetime | None] = mapped_column()
    period_end: Mapped[date | None] = mapped_column(Date)
    url: Mapped[str] = mapped_column(Text)


class FinancialFact(SourceRow, Base):
    """One figure from one filing. A later filing that states the same period again, changed or not,
    is another row. So is the same figure read again under another label, after a mistake. `value`
    is None when the filing has no such figure, with the reason."""

    __tablename__ = "financial_facts"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    cik: Mapped[str] = mapped_column(String(10))
    accession_number: Mapped[str] = mapped_column(String(20))
    figure: Mapped[str] = mapped_column(String(32))  # formats.Figure
    value: Mapped[Decimal | None] = mapped_column(Numeric(28, 6))
    missing_reason: Mapped[str | None] = mapped_column(Text)
    unit: Mapped[str | None] = mapped_column(String(32))
    # The SEC's label for the figure, such as "Revenues". Several can mean the same thing.
    concept: Mapped[str | None] = mapped_column(String(256))
    # None for a figure on one day (cash, debt, equity), and for a missing one. A missing one has
    # the end of the period its filing is about.
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)

    __table_args__ = (
        ForeignKeyConstraint(
            ["cik", "accession_number"], ["filings.cik", "filings.accession_number"]
        ),
        UniqueConstraint(
            "cik",
            "accession_number",
            "figure",
            "period_start",
            "period_end",
            "concept",
            postgresql_nulls_not_distinct=True,
            name="uq_financial_facts_filing_figure_period",
        ),
        CheckConstraint(
            "(value IS NULL) = (missing_reason IS NOT NULL)", name="ck_financial_facts_missing"
        ),
        CheckConstraint(
            "value IS NULL OR (unit IS NOT NULL AND concept IS NOT NULL "
            "AND period_end IS NOT NULL)",
            name="ck_financial_facts_traceable",
        ),
        Index("ix_financial_facts_figure", "cik", "figure", "period_end"),
    )


class FinancialRatio(SourceRow, Base):
    """A margin calculated by our code, with the two rows it came from. fetch_id is the
    numerator's."""

    __tablename__ = "financial_ratios"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    cik: Mapped[str] = mapped_column(String(10))
    ratio: Mapped[str] = mapped_column(String(32))  # formats.Margin
    value: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    numerator_id: Mapped[int] = mapped_column(ForeignKey("financial_facts.id"))
    denominator_id: Mapped[int] = mapped_column(ForeignKey("financial_facts.id"))
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)

    __table_args__ = (
        UniqueConstraint("ratio", "numerator_id", "denominator_id"),
        Index("ix_financial_ratios_ratio", "cik", "ratio", "period_end"),
    )


class DebtTotal(SourceRow, Base):
    """Total debt, added up by our code from the two rows it points to, because the filing gives no
    total. A reported total is a financial_facts row. fetch_id is that of the current part."""

    __tablename__ = "debt_totals"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    cik: Mapped[str] = mapped_column(String(10))
    value: Mapped[Decimal] = mapped_column(Numeric(28, 6))
    unit: Mapped[str] = mapped_column(String(32))
    current_id: Mapped[int] = mapped_column(ForeignKey("financial_facts.id"))
    noncurrent_id: Mapped[int] = mapped_column(ForeignKey("financial_facts.id"))
    period_end: Mapped[date] = mapped_column(Date)

    __table_args__ = (
        UniqueConstraint("current_id", "noncurrent_id"),
        Index("ix_debt_totals_company", "cik", "period_end"),
    )


class NewsArticle(SourceRow, Base):
    """One article, once, however many stocks it is about. The first version stored is kept. Text is
    untrusted: it can contain anything, instructions to an AI included."""

    __tablename__ = "news_articles"

    # Finnhub's own number for the article.
    article_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    headline: Mapped[str] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(String(256))
    url: Mapped[str] = mapped_column(Text)


class NewsArticleTicker(SourceRow, Base):
    """That an article is about a stock. Its own times: it can be found after the article."""

    __tablename__ = "news_article_tickers"

    article_id: Mapped[int] = mapped_column(
        ForeignKey("news_articles.article_id"), primary_key=True
    )
    ticker: Mapped[str] = mapped_column(String(16), primary_key=True, index=True)


class Quote(SourceRow, Base):
    """The best buying and selling price at one moment, from one exchange."""

    __tablename__ = "quotes"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(String(16))
    # "IEX": one exchange, so it can differ from the full market. Shown with every quote.
    feed: Mapped[str] = mapped_column(String(8))
    # None when nobody was buying, or selling, at that moment.
    bid_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    bid_size: Mapped[int | None] = mapped_column()
    ask_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    ask_size: Mapped[int | None] = mapped_column()

    __table_args__ = (Index("ix_quotes_ticker", "ticker", "available_at"),)


class PositionSnapshot(SourceRow, Base):
    """One position on the paper account in one answer from Alpaca. An answer without positions is a
    row in source_fetches with outcome "empty", so "owns nothing" and "no answer" stay different."""

    __tablename__ = "position_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(String(16))
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 9))
    average_entry_price: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    market_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))

    __table_args__ = (UniqueConstraint("fetch_id", "ticker"),)


class PaperOrder(SourceRow, Base):
    """What is known about a paper order, one row per thing learned: first "intended", written
    before anything is sent, then what Alpaca says. `client_order_id` is ours, so after a
    timeout the order can be looked up instead of sent again. That Alpaca refuses a repeated number
    is not confirmed.

    available_at is when Fathom learned it, by our own clock, also for Alpaca's answers: mixing two
    clocks could make "intended" look newer than "filled"."""

    __tablename__ = "paper_orders"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    client_order_id: Mapped[str] = mapped_column(String(48))
    status: Mapped[str] = mapped_column(String(24))
    ticker: Mapped[str] = mapped_column(String(16))
    side: Mapped[str] = mapped_column(String(4))
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 9))
    order_type: Mapped[str] = mapped_column(String(16))
    time_in_force: Mapped[str] = mapped_column(String(8))
    limit_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    broker_order_id: Mapped[str | None] = mapped_column(String(64))
    filled_quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 9))
    filled_average_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    detail: Mapped[str | None] = mapped_column(Text)
    # Our own decision to order comes from no request.
    fetch_id: Mapped[int | None] = mapped_column(ForeignKey("source_fetches.id"))

    __table_args__ = (
        Index(
            "uq_paper_orders_one_intent",
            "client_order_id",
            unique=True,
            postgresql_where=text("status = 'intended'"),
        ),
        CheckConstraint("side IN ('buy', 'sell')", name="ck_paper_orders_side"),
        CheckConstraint("quantity > 0", name="ck_paper_orders_quantity"),
    )
