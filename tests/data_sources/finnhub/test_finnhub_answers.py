"""Reading one answer: times that can't be right, links, and text nobody should trust."""

from datetime import UTC, datetime, timedelta

import pytest

from data_sources.client import Answer
from data_sources.finnhub.articles import read_answer

FETCHED = datetime(2026, 12, 29, 15, 0, tzinfo=UTC)
FIRST = datetime(2026, 12, 20, tzinfo=UTC)
PUBLISHED = datetime(2026, 12, 22, 9, 30, tzinfo=UTC)


def read(**changes):
    given = {
        "id": 7,
        "datetime": int(PUBLISHED.timestamp()),
        "headline": "Made up",
        "summary": "Also made up",
        "source": "Example Wire",
        "url": "https://example.com/7",
        **changes,
    }
    return read_answer(Answer([given], FETCHED, 5), FIRST.date())


def test_an_article_is_visible_from_its_publish_time() -> None:
    [row] = read().rows
    assert row == {
        "article_id": 7,
        "headline": "Made up",
        "summary": "Also made up",
        "source": "Example Wire",
        "url": "https://example.com/7",
        "available_at": PUBLISHED,
        "fetched_at": FETCHED,
        "fetch_id": 5,
    }


@pytest.mark.parametrize(
    "seconds",
    [
        pytest.param(0, id="zero"),
        pytest.param(None, id="missing"),
        pytest.param("1766000000", id="text"),
        pytest.param(True, id="true"),
        pytest.param(int(FETCHED.timestamp()) + 1, id="one-second-in-the-future"),
        pytest.param(int(PUBLISHED.timestamp()) * 1000, id="milliseconds"),
        pytest.param(10**30, id="absurd"),
        pytest.param(int((FIRST - timedelta(days=3)).timestamp()), id="before-the-asked-days"),
    ],
)
def test_a_time_that_cannot_be_right_is_replaced_by_the_fetch_time(seconds) -> None:
    reading = read(datetime=seconds)
    assert reading.rows[0]["available_at"] == FETCHED
    assert reading.undated == {7}


def test_the_last_possible_moment_and_a_day_in_another_time_zone_are_believed() -> None:
    for moment in (FETCHED, FIRST - timedelta(hours=10)):
        reading = read(datetime=int(moment.timestamp()))
        assert (reading.rows[0]["available_at"], reading.undated) == (moment, set())


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "data:text/html,<script>x</script>",
        "file:///etc/hosts",
        "ftp://example.com/x",
        "//example.com/x",
        "https://",
        "https://example.com/a b",
        " java\nscript:https://example.com",
        "https://example.com/\x1b[31m",
        "",
        None,
        5,
    ],
)
def test_only_web_links_are_kept(url) -> None:
    reading = read(url=url)
    assert (reading.rows[0]["url"], reading.without_link) == ("", {7})


def test_an_http_link_is_kept() -> None:
    assert read(url="HTTP://example.com/ä?x=1&y=2").rows[0]["url"] == "HTTP://example.com/ä?x=1&y=2"


def test_missing_text_is_missing() -> None:
    [row] = read(summary="", source=None).rows
    assert (row["summary"], row["source"]) == (None, None)
    assert read(source="x" * 257).rows[0]["source"] is None  # longer than the column


@pytest.mark.parametrize(
    "changes",
    [{"id": None}, {"id": "7"}, {"id": 0}, {"id": 2**63}, {"id": True}, {"headline": ""}],
)
def test_an_article_without_an_id_or_a_headline_is_counted_and_not_stored(changes) -> None:
    reading = read(**changes)
    assert (reading.rows, len(reading.unusable)) == ([], 1)


def test_something_that_is_not_an_article_is_counted() -> None:
    reading = read_answer(Answer(["text", None], FETCHED, 5), FIRST.date())
    assert (reading.rows, len(reading.unusable)) == ([], 2)
