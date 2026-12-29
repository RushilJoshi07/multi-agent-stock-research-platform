"""How well a period is known: "no news" is said only if every day of it was asked about."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from data_sources.as_of import BacktestReader, LiveReader
from data_sources.finnhub.read import NEVER_ANY, News, news
from data_sources.formats import Outcome
from data_sources.models import NewsArticle, NewsArticleTicker, SourceFetch

T = datetime(2026, 11, 29, 15, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)
OK, EMPTY = Outcome.OK, Outcome.EMPTY
UNAVAILABLE, NOT_COVERED = Outcome.UNAVAILABLE, Outcome.NOT_COVERED


def ago(days: int) -> date:
    return T.date() - timedelta(days=days)


class Past:
    """Writes questions and articles with chosen times."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.articles = 0
        self.asked(OK, 700, 700, at=T - timedelta(days=700), symbol="OTHER")
        self.stored(T - timedelta(days=600))  # so that the ticker isn't a "never any"

    def asked(self, outcome, first: int, last: int, at=T - HOUR, symbol="ORCL", attempts=1) -> int:
        row = SourceFetch(
            source="finnhub",
            endpoint="/company-news",
            params={"symbol": symbol, "from": str(ago(first)), "to": str(ago(last))},
            outcome=outcome,
            attempts=attempts,
            requested_at=at,
            fetched_at=at,
        )
        self.session.add(row)
        self.session.flush()
        self.last_question = row.id
        return row.id

    def stored(self, published: datetime, at: datetime | None = None, count: int = 1) -> None:
        for _ in range(count):
            self.articles += 1
            times = {
                "available_at": published,
                "fetched_at": at or published,
                "stored_at": at or published,
                "fetch_id": self.last_question,
            }
            self.session.add(
                NewsArticle(article_id=self.articles, headline="Made up", url="", **times)
            )
            self.session.flush()
            self.session.add(NewsArticleTicker(article_id=self.articles, ticker="ORCL", **times))
        self.noted_as_stored(at or published)

    def noted_as_stored(self, at: datetime) -> None:
        """What is written together with the articles of an answer."""
        question = self.session.get_one(SourceFetch, self.last_question)
        self.session.add(
            SourceFetch(
                source="finnhub",
                endpoint="/company-news",
                params={**question.params, "symbol": "ORCL", "answers": [question.id]},
                outcome=OK,
                attempts=0,
                requested_at=at,
                fetched_at=at,
            )
        )
        self.session.flush()

    def read(self, days: int, reader=LiveReader, at=T) -> News:
        return news(reader(self.session, at), "ORCL", at - timedelta(days=days))


@pytest.fixture
def past(db_session: Session) -> Past:
    return Past(db_session)


def test_every_day_asked_about_and_nothing_found_is_no_news(past: Past) -> None:
    past.asked(EMPTY, 30, 11, at=T - timedelta(days=9))
    past.asked(EMPTY, 10, 0)
    seen = past.read(30)
    assert (seen.outcome, seen.known_until) == (EMPTY, T - HOUR)
    assert seen.note == f"no news: {ago(30)} to {ago(0)}, asked until {T - HOUR}"


def test_an_old_failure_is_not_hidden_by_a_later_answer_about_other_days(past: Past) -> None:
    """Last week's question failed. A quiet June was filled in later."""
    past.asked(UNAVAILABLE, 7, 0, at=T - 3 * HOUR, attempts=4)
    past.asked(EMPTY, 180, 150, at=T - HOUR)
    seen = past.read(7)
    assert seen.outcome == UNAVAILABLE
    assert seen.note == f"unavailable, so articles may be missing: {ago(7)} to {ago(0)}"


def test_a_failure_is_forgotten_once_the_same_days_were_answered(past: Past) -> None:
    past.asked(UNAVAILABLE, 7, 0, at=T - 3 * HOUR, attempts=4)
    past.asked(EMPTY, 7, 0)
    assert past.read(7).outcome == EMPTY


def test_a_failure_tonight_leaves_the_days_known_before_known(past: Past) -> None:
    past.asked(EMPTY, 8, 1, at=T - timedelta(hours=10))  # yesterday is over, so it is known
    past.asked(UNAVAILABLE, 7, 0, attempts=4)
    seen = past.read(7)
    assert (seen.outcome, seen.known_until) == (UNAVAILABLE, None)
    assert seen.note.endswith(f"may be missing: {ago(0)}")


def test_the_last_question_about_today_decides_about_today(past: Past) -> None:
    past.asked(EMPTY, 7, 0, at=T - 3 * HOUR)
    past.asked(UNAVAILABLE, 7, 0, attempts=4)
    assert past.read(7).outcome == UNAVAILABLE


def test_a_long_answer_that_could_not_be_checked_is_not_an_answer(past: Past) -> None:
    """`attempts` 0: not a question, but the note that an answer may have been cut off."""
    past.asked(OK, 7, 0, at=T - 2 * HOUR)
    past.stored(T - timedelta(days=5), at=T - HOUR)
    past.asked(UNAVAILABLE, 7, 0, attempts=0)
    seen = past.read(7)
    assert (len(seen.articles), seen.outcome) == (1, UNAVAILABLE)


def test_an_empty_older_half_does_not_hide_a_newer_half_not_stored_yet(past: Past) -> None:
    past.asked(OK, 8, 0, at=T - timedelta(seconds=3))
    past.asked(OK, 3, 0, at=T - timedelta(seconds=2))
    past.asked(EMPTY, 8, 4, at=T - timedelta(seconds=1))
    seen = past.read(8)
    assert (seen.articles, seen.outcome) == ((), OK)
    assert seen.note == f"Finnhub had news that is not stored yet: {ago(3)} to {ago(0)}"


def test_days_500_to_200(past: Past) -> None:
    past.asked(NOT_COVERED, 500, 366, attempts=0)
    past.asked(EMPTY, 365, 200)
    seen = past.read(500)
    assert seen.outcome == NOT_COVERED
    assert seen.note == (
        f"not covered by Finnhub: {ago(500)} to {ago(366)}; "
        f"never asked, or not until the end of the day: {ago(199)} to {ago(0)}"
    )
    assert past.read(300).outcome is None


def test_an_empty_answer_from_nine_days_ago_says_nothing_about_today(past: Past) -> None:
    past.asked(EMPTY, 16, 9, at=T - timedelta(days=9))
    seen = past.read(7)
    assert (seen.outcome, seen.known_until) == (None, None)
    assert seen.note.startswith("never asked")


def test_a_day_counts_as_asked_only_if_the_question_came_after_it(past: Past) -> None:
    """Yesterday at 14:00 nobody knew what would come out yesterday evening."""
    past.asked(EMPTY, 7, 1, at=T - timedelta(hours=25))
    past.asked(EMPTY, 0, 0)
    seen = past.read(7)
    assert (seen.outcome, seen.note.endswith(f": {ago(1)}")) == (None, True)


def test_a_quiet_end_of_an_answered_week_is_no_news(past: Past) -> None:
    past.asked(OK, 7, 0, at=T - 2 * HOUR)
    past.stored(T - timedelta(days=5), at=T - HOUR)
    seen = past.read(2)
    assert (seen.articles, seen.outcome) == ((), EMPTY)
    assert seen.note.startswith(f"no news: {ago(2)} to {ago(0)}")
    assert past.read(7).outcome == OK


def test_an_answer_with_only_articles_already_stored_counts_as_stored(past: Past) -> None:
    """They keep the number of the question that brought them first."""
    past.asked(OK, 7, 1, at=T - timedelta(days=1))
    past.stored(T - timedelta(days=5), at=T - timedelta(days=1))
    past.asked(OK, 7, 0)
    assert past.read(2).outcome == OK
    past.noted_as_stored(T)
    assert past.read(2).outcome == EMPTY


def test_the_note_of_another_run_does_not_count(past: Past) -> None:
    """Two runs at once: the other one stored its answer, and this one is still storing."""
    past.asked(OK, 7, 0, at=T - 2 * HOUR)
    other = past.last_question
    past.asked(OK, 7, 0, at=T - HOUR)
    mine, past.last_question = past.last_question, other
    past.noted_as_stored(T)
    assert past.read(2).outcome == OK
    past.last_question = mine
    past.noted_as_stored(T)
    assert past.read(2).outcome == EMPTY


def test_an_undated_article_shows_that_its_answer_is_stored(past: Past) -> None:
    """Its time is the fetch time, which can be far from the days that were asked for."""
    past.asked(OK, 90, 60, at=T - timedelta(days=2))
    past.stored(T - timedelta(days=2))
    past.asked(EMPTY, 59, 0)
    assert "not stored" not in past.read(90).note


def test_a_question_after_the_decision_does_not_count(past: Past) -> None:
    past.asked(EMPTY, 7, 0, at=T + HOUR)
    assert past.read(7).outcome is None


def test_a_backtest_before_the_first_question_knows_nothing(past: Past) -> None:
    past.asked(OK, 30, 0, at=T)
    past.stored(T - timedelta(days=20), at=T)
    seen = past.read(5, BacktestReader, at=T - timedelta(days=18))
    assert (len(seen.articles), seen.outcome) == (1, None)


@pytest.mark.parametrize("since", [T + HOUR, (T - HOUR).replace(tzinfo=None)])
def test_a_period_must_begin_before_the_decision_and_have_a_time_zone(past: Past, since) -> None:
    with pytest.raises(ValueError, match="since"):
        news(LiveReader(past.session, T), "ORCL", since)


def test_never_any_news(past: Past) -> None:
    past.asked(EMPTY, 7, 0, symbol="NEW")
    seen = news(LiveReader(past.session, T), "NEW", T - timedelta(days=7))
    assert (seen.outcome, seen.note.startswith(NEVER_ANY)) == (EMPTY, True)


@pytest.mark.parametrize(("count", "days"), [(59, ()), (60, (ago(3),))])
def test_a_day_with_as_many_articles_as_an_answer_can_hold_may_be_incomplete(
    past: Past, count, days
) -> None:
    past.asked(OK, 7, 0, at=T - 2 * HOUR)
    past.stored(T - timedelta(days=3), at=T - HOUR, count=count)
    # Read from the middle of that day on: the whole day counts.
    seen = past.read(3)
    assert (seen.outcome, seen.possibly_incomplete) == (OK, days)
    assert ("possibly incomplete" in seen.note) == bool(days)
