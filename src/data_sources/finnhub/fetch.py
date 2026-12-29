"""Downloads company news and stores it: each article once, with a link to every stock it is about.

"No news", "no answer" and "not covered" are three different results. Finnhub answers [] to all of
them except the second, so telling them apart is done here.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from data_sources.as_of import LiveReader, latest_fetch
from data_sources.finnhub.client import COMPANY_NEWS, FinnhubClient, question, to_finnhub
from data_sources.finnhub.ranges import Asked, Questions
from data_sources.finnhub.read import NEVER_ANY, has_any_news
from data_sources.formats import Outcome, Source
from data_sources.models import NewsArticle, NewsArticleTicker, SourceFetch

ONE_YEAR = timedelta(days=365)
# Long enough to repeat a run that broke off, short enough not to miss news.
CACHE_FOR = timedelta(minutes=10)
EarlierAnswer = tuple[date, date, datetime]  # first and last day it was about, and its time
TEXT = ("headline", "summary", "source", "url")


@dataclass(frozen=True)
class Stored:
    articles: int = 0  # new ones
    links: int = 0  # new ones
    changed: int = 0  # articles whose text differs from the stored one, which stays


@dataclass(frozen=True)
class TickerNews:
    # UNAVAILABLE also if only a part had no answer. What did arrive is stored.
    outcome: Outcome
    # False if anything may be missing: no answer, days that aren't covered, an answer that may have
    # been cut off, or news that couldn't be stored. The notes say which.
    complete: bool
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
    """News from `first` to `last`, both included, for each ticker. One call is one run."""
    run_started = datetime.now(tz=UTC)
    if not first <= last <= datetime.now(tz=UTC).date():
        raise ValueError(f"not a range of days up to today: {first} to {last}")
    questions = Questions(client, cache_for)
    return {
        ticker: _fetch_one(ticker, session_factory, client, questions, first, last, run_started)
        for ticker in dict.fromkeys(tickers)
    }


def _fetch_one(
    ticker: str,
    session_factory: sessionmaker[Session],
    client: FinnhubClient,
    questions: Questions,
    first: date,
    last: date,
    run_started: datetime,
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
            return TickerNews(Outcome.NOT_COVERED, False, Stored(), tuple(notes))
        first = oldest

    asked = questions.ask(ticker, first, last)
    complete = not (notes or asked.unanswered or asked.maybe_cut)
    try:
        stored = store_news(ticker, asked, session_factory, run_started)
    except SQLAlchemyError as exc:
        # Only the kind of error: the database's own message quotes the articles.
        stored, complete = Stored(), False
        notes.append(f"could not be stored: {type(exc).__name__}")
    if asked.unanswered:
        outcome = Outcome.UNAVAILABLE
    elif any(reading.rows or reading.unusable for reading in asked.readings):
        outcome = Outcome.OK
    else:
        outcome = Outcome.EMPTY
        with session_factory() as session:
            known = has_any_news(LiveReader(session, datetime.now(tz=UTC)), ticker)
        notes.append(f"no news from {first} to {last}" if known else NEVER_ANY)
    return TickerNews(outcome, complete, stored, (*notes, *_problems(asked, stored)))


def store_news(
    ticker: str, asked: Asked, session_factory: sessionmaker[Session], run_started: datetime
) -> Stored:
    """In one transaction. Storing the same answers again changes nothing."""
    versions = [row for reading in asked.readings for row in reading.rows]
    if not versions:
        return Stored()
    first_versions: dict[int, dict[str, Any]] = {}
    for row in versions:
        first_versions.setdefault(row["article_id"], row)
    # Always in the same order, so two runs at once can't block each other.
    rows = [first_versions[article_id] for article_id in sorted(first_versions)]
    with session_factory.begin() as session:
        earlier = _earlier_answers(session, ticker, asked, run_started)
        stored = _store(session, ticker, rows, versions, earlier)
        _note_as_stored(session, ticker, asked)
        return stored


def _note_as_stored(session: Session, ticker: str, asked: Asked) -> None:
    """Written with the articles or not at all. Without it, read.py says "not stored yet". It names
    the answers. "Any note after the answer" wouldn't do: another run can be storing its own at the
    same moment, and the database's clock isn't exactly ours. An answer of which nothing could be
    used isn't named."""
    now = func.clock_timestamp()  # the database's clock, like stored_at, and after all of them
    session.add(
        SourceFetch(
            source=Source.FINNHUB,
            endpoint=COMPANY_NEWS,
            params={
                **question(ticker, *asked.days),
                "answers": [reading.fetch_id for reading in asked.readings if reading.rows],
            },
            outcome=Outcome.OK,
            attempts=0,
            requested_at=now,
            fetched_at=now,
        )
    )


def _store(
    session: Session,
    ticker: str,
    rows: list[dict[str, Any]],
    versions: list[dict[str, Any]],
    earlier: list[EarlierAnswer],
) -> Stored:
    new = session.scalars(
        insert(NewsArticle).on_conflict_do_nothing().returning(NewsArticle.article_id), rows
    ).all()
    # The whole table on purpose: this asks what is stored, not what was known at some moment.
    kept = {
        article.article_id: article
        for article in session.scalars(
            select(NewsArticle).where(
                NewsArticle.article_id.in_([row["article_id"] for row in rows])
            )
        )
    }
    links = [
        {
            "article_id": row["article_id"],
            "ticker": ticker,
            "available_at": _link_time(row, kept[row["article_id"]].available_at, earlier),
            "fetched_at": row["fetched_at"],
            "fetch_id": row["fetch_id"],
        }
        for row in rows
    ]
    new_links = session.scalars(
        insert(NewsArticleTicker).on_conflict_do_nothing().returning(NewsArticleTicker.article_id),
        links,
    ).all()
    changed = {
        row["article_id"]
        for row in versions
        if any(row[name] != getattr(kept[row["article_id"]], name) for name in TEXT)
    }
    return Stored(len(new), len(new_links), len(changed))


# When was it known that an article is about this stock? Finnhub doesn't say when it made the link.
# Normally that is the publish time. But if we asked about that day after the article came out, and
# Finnhub didn't have it, then nobody could see it there yet: it counts from when we found it.


def _earlier_answers(
    session: Session, ticker: str, asked: Asked, run_started: datetime
) -> list[EarlierAnswer]:
    """What Finnhub answered about this ticker before this run. Not this run's own answers, which
    can also be older than the run if they came from the cache."""
    own = {reading.fetch_id for reading in asked.readings}
    answers = latest_fetch(
        run_started,
        Source.FINNHUB,
        COMPANY_NEWS,
        Outcome.OK,
        Outcome.EMPTY,
        symbol=to_finnhub(ticker),
    ).limit(None)
    # One day wider on each side: Finnhub doesn't say in which time zone its days are.
    return [
        (
            date.fromisoformat(answer.params["from"]) - timedelta(days=1),
            date.fromisoformat(answer.params["to"]) + timedelta(days=1),
            answer.fetched_at,
        )
        for answer in session.scalars(answers)
        if answer.attempts and answer.id not in own  # without attempts it is a note
    ]


def _link_time(
    row: dict[str, Any], article_available_at: datetime, earlier: list[EarlierAnswer]
) -> datetime:
    published_at = row["available_at"]  # or the fetch time, if the publish time isn't believable
    day = published_at.date()
    if any(first <= day <= last and at >= published_at for first, last, at in earlier):
        return row["fetched_at"]
    return max(article_available_at, published_at)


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
