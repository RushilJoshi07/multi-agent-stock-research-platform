"""Which tickers are tracked. Imported from the old project (49cc803)."""

from sqlalchemy.orm import Session

from data_pipeline.ingest.upsert import upsert_metadata
from data_pipeline.universe import all_tickers


def test_all_tickers_returns_sorted_ingested_tickers(db_session: Session) -> None:
    for ticker in ("ZEBRA", "APPLE"):
        upsert_metadata(db_session, ticker, {"sector": "Test", "listing_status": "active"})
    db_session.commit()
    assert all_tickers(db_session) == ["APPLE", "ZEBRA"]


def test_all_tickers_empty_database_returns_empty_list(db_session: Session) -> None:
    assert all_tickers(db_session) == []
