"""One answer from Finnhub, read into rows for news_articles.

News text is untrusted: anyone can write a headline, also one that gives orders to an AI. It is
stored as it is and never interpreted, logged or put in an error message. What reads it later must
treat it as a quotation.
"""

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from data_sources.client import Answer

LARGEST_ID = 2**63 - 1  # what the column can hold
LONGEST_SOURCE = 256
WEB_LINK = re.compile(r"https?://\S+", re.IGNORECASE)


@dataclass
class Reading:
    """`rows` are column values. The rest says what was wrong, by article id, never by its text."""

    fetch_id: int
    size: int  # how many entries the answer had, whatever they were
    rows: list[dict[str, Any]] = field(default_factory=list)
    undated: set[int] = field(default_factory=set)
    without_link: set[int] = field(default_factory=set)
    unusable: set[int] = field(default_factory=set)  # hashes: these have no id or no headline


def read_answer(answer: Answer, first: date) -> Reading:
    """`first` is the first day that was asked for."""
    reading = Reading(answer.fetch_id, size=len(answer.data))
    for given in answer.data:
        article_id = given.get("id") if isinstance(given, dict) else None
        headline = _text(given.get("headline")) if isinstance(given, dict) else None
        if type(article_id) is not int or not 0 < article_id <= LARGEST_ID or headline is None:
            reading.unusable.add(hash(repr(given)))
            continue
        published_at = _publish_time(given.get("datetime"), first, answer.fetched_at)
        if published_at is None:
            reading.undated.add(article_id)
        url = _text(given.get("url"))
        if url is None or not url.isprintable() or not WEB_LINK.fullmatch(url):
            reading.without_link.add(article_id)
            url = ""  # the column doesn't allow NULL
        source = _text(given.get("source"))
        reading.rows.append(
            {
                "article_id": article_id,
                "headline": headline,
                "summary": _text(given.get("summary")),
                "source": source if source and len(source) <= LONGEST_SOURCE else None,
                "url": url,
                "available_at": published_at or answer.fetched_at,
                "fetched_at": answer.fetched_at,
                "fetch_id": answer.fetch_id,
            }
        )
    return reading


def _text(value: Any) -> str | None:
    """The text unchanged, or None if there is none. Only what Postgres refuses is altered: NUL
    characters are removed, and half of a character pair becomes "?"."""
    if not isinstance(value, str):
        return None
    return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8") or None


def _publish_time(seconds: Any, first: date, fetched_at: datetime) -> datetime | None:
    """None if the time can't be right, and the fetch time is used instead: missing, 0, in the
    future, or before the days that were asked for. A time that is too early would show a decision
    an article that wasn't out yet. One day is allowed for, because Finnhub doesn't say in which
    time zone its days are."""
    earliest = datetime.combine(first - timedelta(days=1), time(0), tzinfo=UTC)
    if type(seconds) is not int or not earliest.timestamp() <= seconds <= fetched_at.timestamp():
        return None
    return datetime.fromtimestamp(seconds, tz=UTC)
