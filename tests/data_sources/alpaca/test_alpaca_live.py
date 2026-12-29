"""One real check: two questions to Alpaca, both only reading. Never an order."""

import pytest
from sqlalchemy.orm import sessionmaker

from core.config import get_settings
from data_sources.alpaca.connection import DataClient, PaperClient
from data_sources.alpaca.positions import fetch_positions
from data_sources.alpaca.quotes import fetch_quotes
from data_sources.formats import TEST_COMPANIES


@pytest.mark.live
@pytest.mark.enable_socket
def test_the_real_alpaca_answers_in_the_shape_we_read(session_factory: sessionmaker) -> None:
    settings = get_settings()
    readings = fetch_quotes(TEST_COMPANIES, session_factory, DataClient(settings, session_factory))
    assert [ticker for ticker, reading in readings.items() if reading.quote is None] == []
    assert fetch_positions(session_factory, PaperClient(settings, session_factory)) >= 0
