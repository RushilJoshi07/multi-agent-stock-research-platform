"""The price and universe tables. Six come from the old project (49cc803); CloseChange is new.

Alembic owns the schema: a change here needs a migration in `migrations/versions/`, and
`tests/data_pipeline/test_migrations.py` fails if the two disagree.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    # Every datetime column records its time zone, including ones added later. A timestamp without
    # one changes meaning with the server's settings, and "as of" queries depend on it.
    type_annotation_map = {datetime: DateTime(timezone=True)}


class PriceBar(Base):
    """One trading day for one ticker.

    adj_*: adjusted for splits and dividends, rewritten when a new one appears.
    raw_*: Yahoo's unadjusted-for-dividends price. Corrected for a few days after it is first
    stored, then left alone (docs/decisions/0010). Yahoo has already adjusted it for splits before
    that download, so it isn't always the price as traded.
    """

    __tablename__ = "price_bars"

    ticker: Mapped[str] = mapped_column(String(16), primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True)

    raw_open: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    raw_high: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    raw_low: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    raw_close: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    raw_volume: Mapped[int] = mapped_column(BigInteger)

    adj_open: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    adj_high: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    adj_low: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    adj_close: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    adj_volume: Mapped[int] = mapped_column(BigInteger)

    fetched_at: Mapped[datetime] = mapped_column()


class TickerMetadata(Base):
    """One row per tracked ticker.

    listing_status: "active" or None (unknown) while the stock trades. A person marks one that
    stopped: "delisted" (the company was bought or closed) or "renamed" (the same company trades on
    under `successor`). The other four columns belong to that mark.
    """

    __tablename__ = "ticker_metadata"
    __table_args__ = (
        CheckConstraint(
            "listing_status IS NULL OR listing_status = 'active' OR (listing_status IN "
            "('delisted', 'renamed') AND last_trading_day IS NOT NULL AND status_reason IS NOT "
            "NULL AND status_source IS NOT NULL)",
            name="ck_ticker_metadata_stopped_has_evidence",
        ),
        CheckConstraint(
            "listing_status IS DISTINCT FROM 'renamed' OR successor IS NOT NULL",
            name="ck_ticker_metadata_renamed_has_successor",
        ),
    )

    ticker: Mapped[str] = mapped_column(String(16), primary_key=True)
    sector: Mapped[str | None] = mapped_column(String(128))
    industry: Mapped[str | None] = mapped_column(String(128))
    listing_status: Mapped[str | None] = mapped_column(String(32))
    last_trading_day: Mapped[date | None] = mapped_column(Date)
    status_reason: Mapped[str | None] = mapped_column(Text)
    status_source: Mapped[str | None] = mapped_column(Text)
    successor: Mapped[str | None] = mapped_column(String(16))
    updated_at: Mapped[datetime] = mapped_column()


class CorporateActionLog(Base):
    __tablename__ = "corporate_actions_log"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(String(16), index=True)
    action_type: Mapped[str] = mapped_column(String(16))  # "split" or "dividend"
    action_date: Mapped[date] = mapped_column(Date)
    value: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    detected_at: Mapped[datetime] = mapped_column()


class UniverseSnapshot(Base):
    """One row per ticker in an S&P 500 member list, keyed by the time of the run that made it.

    Rows are never updated: each run appends a new snapshot, so membership at an earlier date can
    still be read. The GICS columns come from the member list itself (S&P's classification).
    TickerMetadata.sector and industry are Yahoo's, a second and independent source.
    """

    __tablename__ = "universe_snapshots"

    snapshot_at: Mapped[datetime] = mapped_column(primary_key=True)
    ticker: Mapped[str] = mapped_column(String(16), primary_key=True)
    security_name: Mapped[str] = mapped_column(String(256))
    gics_sector: Mapped[str | None] = mapped_column(String(128))
    gics_sub_industry: Mapped[str | None] = mapped_column(String(128))


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    started_at: Mapped[datetime] = mapped_column()
    finished_at: Mapped[datetime | None] = mapped_column()
    # in_progress / success / partial_success / failed
    status: Mapped[str] = mapped_column(String(16))
    # Stored values that Yahoo had changed since. None for runs from before this was counted.
    values_changed: Mapped[int | None] = mapped_column()

    tickers: Mapped[list["IngestionRunTicker"]] = relationship(back_populates="run")


class IngestionRunTicker(Base):
    __tablename__ = "ingestion_run_tickers"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("ingestion_runs.id"), index=True)
    ticker: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))  # success / failed
    rows_written: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None] = mapped_column(Text)

    run: Mapped["IngestionRun"] = relationship(back_populates="tickers")


class CloseChange(Base):
    """A stored close that Yahoo had changed when the day was downloaded again. Closes changed by a
    new split or dividend outside the re-downloaded days aren't here: CorporateActionLog explains
    those."""

    __tablename__ = "close_changes"

    run_id: Mapped[str] = mapped_column(ForeignKey("ingestion_runs.id"), primary_key=True)
    ticker: Mapped[str] = mapped_column(String(16), primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    kind: Mapped[str] = mapped_column(String(3), primary_key=True)  # "raw" or "adj"
    old_close: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    new_close: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    changed_at: Mapped[datetime] = mapped_column()
