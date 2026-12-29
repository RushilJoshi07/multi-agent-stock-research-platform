"""The news about a stock as it was known at a moment, and how well the period is known. The text is
untrusted: see articles.py."""

from collections import Counter
from collections.abc import Container, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum

from sqlalchemy import exists, select

from data_sources.as_of import BacktestReader, LiveReader, latest_fetch
from data_sources.finnhub.client import COMPANY_NEWS, to_finnhub
from data_sources.finnhub.ranges import SEEN_IN_ONE_ANSWER, Days
from data_sources.formats import Outcome, Source
from data_sources.models import NewsArticle, NewsArticleTicker, SourceFetch

NEVER_ANY = "no news, and never any: Finnhub may not follow this ticker"
ONE_DAY = timedelta(days=1)


class DayState(StrEnum):
    """How well one day is known. The values are the words for it, the worst first."""

    UNAVAILABLE = "unavailable, so articles may be missing"
    NOT_COVERED = "not covered by Finnhub"
    NEVER_ASKED = "never asked, or not until the end of the day"
    NOT_STORED = "Finnhub had news that is not stored yet"
    ANSWERED = "answered"


OUTCOMES = {
    DayState.UNAVAILABLE: Outcome.UNAVAILABLE,
    DayState.NOT_COVERED: Outcome.NOT_COVERED,
    DayState.NEVER_ASKED: None,
    DayState.NOT_STORED: Outcome.OK,
}


@dataclass(frozen=True)
class News:
    articles: tuple[NewsArticle, ...]  # newest first
    # About the whole period. EMPTY, "no news", only if every day of it was asked about and got an
    # answer. Otherwise the worst that is true of any day. None: for some day nobody had asked by
    # then. That is always so for a backtest of a time before Fathom had news.
    outcome: Outcome | None
    # When Finnhub last answered about the last day. What came out after that isn't known. None if
    # it had not answered about that day.
    known_until: datetime | None
    # Days with as many articles as one answer is sure to hold. Some may have been left out.
    possibly_incomplete: tuple[date, ...]
    note: str  # says all this in words. Show it with the articles.
    label: str | None  # BACKTEST_LABEL for a backtest


def news(reader: LiveReader | BacktestReader, ticker: str, since: datetime) -> News:
    """Articles about `ticker` that became public from `since` on and were known at the reader's
    moment. Days are counted in UTC; Finnhub doesn't say which time zone its days are in."""
    if since.utcoffset() is None or since > reader.at:
        raise ValueError(f"since must have a time zone and not be after {reader.at}: {since}")
    article, link = reader.rows(NewsArticle), reader.rows(NewsArticleTicker)
    known = (
        select(article)
        .join(link, link.article_id == article.article_id)
        .where(link.ticker == ticker)
        .order_by(article.available_at.desc(), article.article_id.desc())
    )
    articles = tuple(reader.session.scalars(known.where(article.available_at >= since)))
    stored = reader.session.execute(
        known.with_only_columns(article.available_at, link.fetch_id)
    ).all()

    first, last = _utc_day(since), _utc_day(reader.at)
    questions = [q for q in _questions(reader, ticker) if q.first <= last and q.last >= first]
    per_day = Counter(_utc_day(published_at) for published_at, _ in stored)
    fetch_ids = {fetch_id for _, fetch_id in stored}
    for question in questions:
        question.find_out_if_stored(per_day, fetch_ids)
    states = {day: _state(day, last, questions) for day in _days(first, last)}

    full = tuple(day for day in _days(first, last) if per_day[day] >= SEEN_IN_ONE_ANSWER)
    known_until = None
    if states[last] in (DayState.ANSWERED, DayState.NOT_STORED):
        known_until = next(q.fetched_at for q in questions if q.covers(last) and q.answered)

    notes = []
    outcome = Outcome.OK if articles else Outcome.EMPTY
    for state in reversed(OUTCOMES):
        days = [day for day, its_state in states.items() if its_state is state]
        if days:
            outcome = OUTCOMES[state]
            notes.insert(0, f"{state}: {_in_words(days)}")
    if not notes:
        what = "news" if articles else "no news" if stored else NEVER_ANY
        notes.append(f"{what}: {_in_words(states)}, asked until {known_until}")
    if full:
        notes.append(f"possibly incomplete, because there were so many: {_in_words(full)}")
    return News(articles, outcome, known_until, full, "; ".join(notes), reader.label)


def has_any_news(reader: LiveReader | BacktestReader, ticker: str) -> bool:
    link = reader.rows(NewsArticleTicker)
    return reader.session.scalar(select(exists().where(link.ticker == ticker)))


class _Question:
    def __init__(self, row: SourceFetch) -> None:
        self.id, self.outcome, self.fetched_at = row.id, row.outcome, row.fetched_at
        self.first = date.fromisoformat(row.params["from"])
        self.last = date.fromisoformat(row.params["to"])
        self.answered = row.outcome in (Outcome.OK, Outcome.EMPTY)
        # No real question: ranges.py notes that the answers about these days may lack articles.
        self.takes_back = row.outcome == Outcome.UNAVAILABLE and row.attempts == 0
        self.is_stored = True

    def covers(self, day: date) -> bool:
        return self.first <= day <= self.last

    def find_out_if_stored(self, stored_days: Container[date], fetch_ids: set[int]) -> None:
        """An answer with articles of which none is visible is still being stored, or its storing
        failed. Articles stored by an earlier run keep the number of that run's question, so an
        article from these days counts as well."""
        if self.outcome == Outcome.OK:
            days = _days(self.first - ONE_DAY, self.last + ONE_DAY)
            self.is_stored = self.id in fetch_ids or any(day in stored_days for day in days)


def _questions(reader: LiveReader | BacktestReader, ticker: str) -> list[_Question]:
    """All questions about this ticker that had ended by the reader's moment, newest first."""
    symbol = to_finnhub(ticker)
    newest = latest_fetch(reader.at, Source.FINNHUB, COMPANY_NEWS, symbol=symbol)
    every = newest.limit(None)
    return [_Question(row) for row in reader.session.scalars(every)]


def _state(day: date, last: date, questions: list[_Question]) -> DayState:
    about = [question for question in questions if question.covers(day)]
    day_ended = datetime.combine(day + ONE_DAY, time(0), tzinfo=UTC)
    for question in about:
        # On the last day, the newest question decides: there is always more to come. An earlier
        # day stays known once it was asked about after its end, also if a later question failed.
        if question.takes_back or (day == last and question.outcome == Outcome.UNAVAILABLE):
            return DayState.UNAVAILABLE
        if question.answered and (day == last or question.fetched_at >= day_ended):
            return DayState.ANSWERED if question.is_stored else DayState.NOT_STORED
    newest = about[0].outcome if about else None
    if newest == Outcome.UNAVAILABLE:
        return DayState.UNAVAILABLE
    return DayState.NOT_COVERED if newest == Outcome.NOT_COVERED else DayState.NEVER_ASKED


def _utc_day(moment: datetime) -> date:
    return moment.astimezone(UTC).date()


def _days(first: date, last: date) -> list[date]:
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def _in_words(days: Iterable[date]) -> str:
    """Days in order, as "2026-06-01 to 2026-06-05, 2026-06-09"."""
    spans: list[Days] = []
    for day in days:
        if spans and day - spans[-1][1] == ONE_DAY:
            spans[-1] = (spans[-1][0], day)
        else:
            spans.append((day, day))
    return ", ".join(str(a) if a == b else f"{a} to {b}" for a, b in spans)
