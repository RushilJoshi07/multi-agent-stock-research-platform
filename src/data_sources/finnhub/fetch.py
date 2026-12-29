"""Downloads company news and stores it: each article once, with a link to every stock it is about.

"No news", "no answer" and "not covered" are three different results. Finnhub answers [] to all of
them except the second, so telling them apart is done here.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from data_sources.as_of import LiveReader
from data_sources.finnhub.client import COMPANY_NEWS, FinnhubClient, question
from data_sources.finnhub.ranges import Asked, Questions
from data_sources.finnhub.read import NEVER_ANY, has_any_news
from data_sources.formats import Outcome
from data_sources.models import NewsArticle, NewsArticleTicker

ONE_YEAR = timedelta(days=365)
# Long enough to repeat a run that broke off, short enough not to miss news.
CACHE_FOR = timedelta(minutes=10)
TEXT = ("headline", "summary", "source", "url")


class StoreFailed(Exception):
    """The database refused the news. Says which kind of error, and nothing else: the database's own
    message quotes the articles."""


@dataclass(frozen=True)
class Stored:
    articles: int = 0  # new ones
    links: int = 0  # new ones
    changed: int = 0  # articles whose text differs from the stored one, which stays


@dataclass(frozen=True)
class TickerNews:
    # UNAVAILABLE also if only a part had no answer. What did arrive is stored.
    outcome: Outcome
    stored: Stored
    notes: tuple[str, ...]


def fetch_news(
    tickers: Iterable[str],
    session_factory: sessionmaker[Session],
    client: FinnhubClient,
    first: date,
    last: date,
    cache_for: timedelta = CACHE_FOR,
) -> dict[str, TickerNews]:
    """News from `first` to `last`, both included, for each ticker."""
    if not first <= last <= datetime.now(tz=UTC).date():
        raise ValueError(f"not a range of days up to today: {first} to {last}")
    questions = Questions(client, cache_for)
    return {
        ticker: _fetch_one(ticker, session_factory, client, questions, first, last)
        for ticker in dict.fromkeys(tickers)
    }


def _fetch_one(
    ticker: str,
    session_factory: sessionmaker[Session],
    client: FinnhubClient,
    questions: Questions,
    first: date,
    last: date,
) -> TickerNews:
    notes = []
    oldest = datetime.now(tz=UTC).date() - ONE_YEAR
    if first < oldest:
        # Finnhub would answer [], which looks like "no news".
        until = min(last, oldest - timedelta(days=1))
        reason = "Finnhub has one year of news"
        client.record_not_covered(COMPANY_NEWS, question(ticker, first, until), reason)
        notes.append(f"not covered: {first} to {until}. {reason}")
        if until == last:
            return TickerNews(Outcome.NOT_COVERED, Stored(), tuple(notes))
        first = oldest

    asked = questions.ask(ticker, first, last)
    stored = store_news(ticker, asked, session_factory)
    if asked.unanswered:
        outcome = Outcome.UNAVAILABLE
    elif any(reading.rows or reading.unusable for reading in asked.readings):
        outcome = Outcome.OK
    else:
        outcome = Outcome.EMPTY
        with session_factory() as session:
            known = has_any_news(LiveReader(session, datetime.now(tz=UTC)), ticker)
        notes.append(f"no news from {first} to {last}" if known else NEVER_ANY)
    return TickerNews(outcome, stored, (*notes, *_problems(asked, stored)))


def store_news(ticker: str, asked: Asked, session_factory: sessionmaker[Session]) -> Stored:
    """In one transaction. Storing the same answers again changes nothing."""
    versions = [row for reading in asked.readings for row in reading.rows]
    if not versions:
        return Stored()
    first_versions: dict[int, dict[str, Any]] = {}
    for row in versions:
        first_versions.setdefault(row["article_id"], row)
    # Always in the same order, so two runs at once can't block each other.
    rows = [first_versions[article_id] for article_id in sorted(first_versions)]
    try:
        with session_factory.begin() as session:
            return _store(session, ticker, rows, versions)
    except SQLAlchemyError as exc:
        raise StoreFailed(
            f"the news about {ticker} could not be stored: {type(exc).__name__}"
        ) from None


def _store(
    session: Session, ticker: str, rows: list[dict[str, Any]], versions: list[dict[str, Any]]
) -> Stored:
    new = set(
        session.scalars(
            insert(NewsArticle).on_conflict_do_nothing().returning(NewsArticle.article_id), rows
        )
    )
    # When could the world know that this article is about this stock? If the article is new to us,
    # Finnhub gave both together, and we take the article's publish time. If we already had it, it
    # was stored for another stock and the link turned up later. We can't tell whether Finnhub added
    # it yesterday or a year ago, so it counts from the moment we saw it.
    links = [
        {
            "article_id": row["article_id"],
            "ticker": ticker,
            "available_at": row["available_at"] if row["article_id"] in new else row["fetched_at"],
            "fetched_at": row["fetched_at"],
            "fetch_id": row["fetch_id"],
        }
        for row in rows
    ]
    new_links = session.scalars(
        insert(NewsArticleTicker).on_conflict_do_nothing().returning(NewsArticleTicker.article_id),
        links,
    ).all()

    # The whole table on purpose: this compares with what is stored, not with what was known.
    kept = {
        article_id: tuple(text)
        for article_id, *text in session.execute(
            select(NewsArticle.article_id, *(getattr(NewsArticle, name) for name in TEXT)).where(
                NewsArticle.article_id.in_([row["article_id"] for row in rows])
            )
        )
    }
    changed = {
        row["article_id"]
        for row in versions
        if tuple(row[name] for name in TEXT) != kept[row["article_id"]]
    }
    return Stored(len(new), len(new_links), len(changed))


def _problems(asked: Asked, stored: Stored) -> list[str]:
    def count(name: str) -> int:
        return len(set().union(*(getattr(reading, name) for reading in asked.readings)))

    notes = [
        f"no complete answer about {first} to {last}: {asked.reason}"
        for first, last in asked.unanswered
    ]
    if asked.maybe_cut:
        days = ", ".join(str(day) for day in sorted(asked.maybe_cut))
        notes.append(f"so many articles that Finnhub may have left some out: {days}")
    for number, text in (
        (stored.changed, "with another text than the stored one, which was kept"),
        (count("undated"), "without a believable publish time; the fetch time is used"),
        (count("without_link"), "without a web link; the link is left empty"),
        (count("unusable"), "without an id or a headline; not stored"),
    ):
        if number:
            notes.append(f"{number} articles {text}")
    return notes
