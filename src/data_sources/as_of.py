"""What was known at a moment in time. Every query on source data goes through here.

Sacred Gate 1: a decision at time T sees only what existed at T. Each stored row carries
- `available_at`, when the world could know it;
- `fetched_at`, when the source gave it to Fathom;
- `stored_at`, when it was written to the database. Later than fetched_at if the answer came from
  the cache, or if a run crashed and was repeated.

There are two separate functions, not one with a switch, so nobody weakens a live query by accident:
- `live_rows`: all three at or before T. What Fathom really had.
- `backtest_rows`: only `available_at`. For data downloaded later than the moment being tested. Its
  results must carry BACKTEST_LABEL, because the source may have changed the row since.

Both return the table with the later rows already gone, to be used in place of the model:

    article, link = live_rows(NewsArticle, at), live_rows(NewsArticleTicker, at)
    select(article).join(link, link.article_id == article.article_id)

The condition is part of the table, so it holds in joins, counts and queries inside queries. Never
name the model class itself in such a query: that is the whole table. The decision time has no
default anywhere, and must carry a time zone.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import Select, and_, exists, inspect, or_, select
from sqlalchemy.orm import Session, aliased

from core.market_calendar import NEW_YORK, last_completed_session
from data_pipeline.db.models import PriceBar
from data_sources.formats import Outcome, Source
from data_sources.models import Company, FinancialFact, SourceFetch, SourceRow

BACKTEST_LABEL = (
    "Backtest view: filtered by when the world could know each item, not by when Fathom stored it. "
    "The source may have changed an item since."
)


def _checked(at: datetime) -> datetime:
    # A plain date is refused too: which hour of that day was meant decides what was known.
    if not isinstance(at, datetime) or at.utcoffset() is None:
        raise ValueError(f"the decision time must be a datetime with a time zone, got {at!r}")
    return at


def live_rows[Row: SourceRow](model: type[Row], at: datetime) -> type[Row]:
    """`model` with only the rows that were public at `at` and that Fathom had stored by then."""
    at = _checked(at)
    return _only(model, model.available_at <= at, model.fetched_at <= at, model.stored_at <= at)


def backtest_rows[Row: SourceRow](model: type[Row], at: datetime) -> type[Row]:
    """`model` with only the rows that were public at `at`, whenever Fathom stored them. See
    BACKTEST_LABEL."""
    return _only(model, model.available_at <= _checked(at))


def price_rows(at: datetime) -> type[PriceBar]:
    """Daily bars that were final at `at`: a day becomes visible two hours after its close.

    One function for live and backtest. price_bars can't show what Fathom had at `at`, because a
    correction replaces the row and its `fetched_at` (docs/decisions/0010, 0012). So the decision
    log stores the prices each decision used. Adjusted prices are rewritten after every dividend:
    returns are right, but the level on an old date is not what people saw then.
    """
    return _only(PriceBar, PriceBar.date <= last_completed_session(_checked(at)))


def _only(model: type, *conditions: Any) -> Any:
    return aliased(model, select(model).where(*conditions).subquery())


def newest_version(rows: type[SourceRow], *key: Any) -> Select:
    """Of the rows with the same `key`, the one that became public last. If two did so together, the
    one stored last: that is how a mistake in reading a filing is corrected. `rows` comes from
    live_rows or backtest_rows, and `key` is made of its columns."""
    ties = [getattr(rows, c.key).desc() for c in inspect(rows).mapper.primary_key]
    return (
        select(rows)
        .distinct(*key)
        .order_by(*key, rows.available_at.desc(), rows.stored_at.desc(), *ties)
    )


def newest_facts(reader: "LiveReader | BacktestReader") -> tuple[type[FinancialFact], Select]:
    """The newest version of each figure and period, and the table to filter it by.

    The start of the period is part of the key: a report gives both the last three months and the
    year so far, and both end on the same day. "Missing" is left out as soon as any filing gives the
    figure for the same period, or, if the missing one has no start, for one with the same end.
    """
    fact, given = reader.rows(FinancialFact), reader.rows(FinancialFact)
    is_given = exists().where(
        given.cik == fact.cik,
        given.figure == fact.figure,
        given.period_end == fact.period_end,
        or_(fact.period_start.is_(None), given.period_start == fact.period_start),
        given.value.is_not(None),
    )
    newest = newest_version(fact, fact.cik, fact.figure, fact.period_start, fact.period_end)
    return fact, newest.where(or_(fact.value.is_not(None), ~is_given))


def company_number(session: Session, ticker: str, day: date) -> str | None:
    """The SEC number of the company that `ticker` means, or None. Prefers the company that used the
    ticker on `day`.

    The one lookup without a decision time (decision 0012): the SEC's list has no dates, so every
    row is as new as its download. The number says only which company is meant.
    """
    used_then = and_(
        or_(Company.valid_from.is_(None), Company.valid_from <= day),
        or_(Company.valid_to.is_(None), Company.valid_to >= day),
    )
    return session.scalar(
        select(Company.cik)
        .where(Company.ticker == ticker)
        .order_by(used_then.desc(), Company.stored_at.desc(), Company.id.desc())
        .limit(1)
    )


def latest_fetch(
    at: datetime, source: Source, endpoint: str, *outcomes: Outcome, **params: str
) -> Select:
    """The last question of this kind at or before `at`, and how it ended. With `outcomes`, the last
    one that ended so. This is how "owns nothing" and "no answer" are told apart."""
    query = select(SourceFetch).where(
        SourceFetch.source == source,
        SourceFetch.endpoint == endpoint,
        SourceFetch.fetched_at <= _checked(at),
    )
    if outcomes:
        query = query.where(SourceFetch.outcome.in_(outcomes))
    if params:
        query = query.where(SourceFetch.params.contains(params))
    return query.order_by(SourceFetch.fetched_at.desc(), SourceFetch.id.desc()).limit(1)


def end_of_day(day: date) -> datetime:
    """When an item with only a date becomes visible: at the end of that day in New York. Any
    earlier hour could show a decision something that wasn't out yet."""
    if isinstance(day, datetime):
        raise TypeError("end_of_day takes a plain date; an item with a time must keep its time")
    return datetime.combine(day + timedelta(days=1), time(0), tzinfo=NEW_YORK)


@dataclass(frozen=True)
class LiveReader:
    """Reads bound to one decision time, for agent tools: they get this, never the functions above,
    so there is no argument with which to ask for later data."""

    session: Session
    at: datetime

    def __post_init__(self) -> None:
        _checked(self.at)

    label = None

    def rows[Row: SourceRow](self, model: type[Row]) -> type[Row]:
        return live_rows(model, self.at)

    def prices(self) -> type[PriceBar]:
        return price_rows(self.at)


@dataclass(frozen=True)
class BacktestReader:
    """The same for backtests. `label` must be shown with every result."""

    session: Session
    at: datetime

    def __post_init__(self) -> None:
        _checked(self.at)

    label = BACKTEST_LABEL

    def rows[Row: SourceRow](self, model: type[Row]) -> type[Row]:
        return backtest_rows(model, self.at)

    def prices(self) -> type[PriceBar]:
        return price_rows(self.at)
