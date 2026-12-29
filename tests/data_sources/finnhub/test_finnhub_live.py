"""One real check: two questions to Finnhub, both only reading."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session, sessionmaker

from core.config import get_settings
from data_sources.as_of import LiveReader
from data_sources.finnhub.client import FinnhubClient
from data_sources.finnhub.fetch import fetch_news
from data_sources.finnhub.read import NEVER_ANY, news


@pytest.mark.live
@pytest.mark.enable_socket
def test_the_real_finnhub_answers_in_the_shape_we_read(
    session_factory: sessionmaker[Session],
) -> None:
    client = FinnhubClient(get_settings(), session_factory)
    today = datetime.now(tz=UTC).date()
    # Two days, so that the answer stays short and costs one request.
    results = fetch_news(
        ["ORCL", "ZZZZNOTREAL"], session_factory, client, today - timedelta(days=1), today
    )
    assert results["ORCL"].outcome == "ok"
    assert not [note for note in results["ORCL"].notes if "publish time" in note or "id" in note]
    assert (results["ZZZZNOTREAL"].outcome, results["ZZZZNOTREAL"].notes) == ("empty", (NEVER_ANY,))
    with session_factory() as session:
        now = datetime.now(tz=UTC)
        assert news(LiveReader(session, now), "ORCL", now - timedelta(days=3)).articles
