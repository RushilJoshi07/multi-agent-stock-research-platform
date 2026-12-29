"""The news about a stock as it was known at a moment. The text is untrusted: see articles.py."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import exists, select

from data_sources.as_of import BacktestReader, LiveReader, latest_fetch
from data_sources.finnhub.client import COMPANY_NEWS, to_finnhub
from data_sources.formats import Outcome, Source
from data_sources.models import NewsArticle, NewsArticleTicker

NEVER_ANY = "no news, and never any: Finnhub may not follow this ticker"


@dataclass(frozen=True)
class News:
    articles: tuple[NewsArticle, ...]  # newest first
    # How the last question about this ticker ended. None: nobody had asked by then, so an empty
    # `articles` means nothing. That is always so for a backtest of a time before Fathom had news.
    last_outcome: Outcome | None
    note: str  # says the same in words. Show it with the articles.
    label: str | None  # BACKTEST_LABEL for a backtest


def news(reader: LiveReader | BacktestReader, ticker: str, since: datetime) -> News:
    """Articles about `ticker` that became public from `since` on and were known at the reader's
    moment."""
    article, link = reader.rows(NewsArticle), reader.rows(NewsArticleTicker)
    articles = reader.session.scalars(
        select(article)
        .join(link, link.article_id == article.article_id)
        .where(link.ticker == ticker, article.available_at >= since)
        .order_by(article.available_at.desc(), article.article_id.desc())
    ).all()
    outcome, note = _last_question(reader, ticker, bool(articles))
    return News(tuple(articles), outcome, note, reader.label)


def has_any_news(reader: LiveReader | BacktestReader, ticker: str) -> bool:
    link = reader.rows(NewsArticleTicker)
    return reader.session.scalar(select(exists().where(link.ticker == ticker)))


def _last_question(
    reader: LiveReader | BacktestReader, ticker: str, found: bool
) -> tuple[Outcome | None, str]:
    def last(*outcomes: Outcome):
        symbol = to_finnhub(ticker)
        return reader.session.scalar(
            latest_fetch(reader.at, Source.FINNHUB, COMPANY_NEWS, *outcomes, symbol=symbol)
        )

    # "Not covered" is about old days only, so it doesn't hide an answer about newer ones.
    fetch = last(Outcome.OK, Outcome.EMPTY, Outcome.UNAVAILABLE) or last(Outcome.NOT_COVERED)
    if fetch is None:
        return None, "Finnhub had not been asked about this ticker by then"
    outcome = Outcome(fetch.outcome)
    asked = f"{fetch.params['from']} to {fetch.params['to']}, asked at {fetch.fetched_at}"
    if outcome is Outcome.NOT_COVERED:
        return outcome, f"not covered by Finnhub: {asked}"
    if outcome is Outcome.UNAVAILABLE:
        return outcome, f"unavailable, so articles may be missing: {asked}"
    if outcome is Outcome.OK or found:
        # Not "no news": while an answer is being stored there was news, and it isn't readable yet.
        nothing = "" if found else "Finnhub had news, but none stored by then for this period: "
        return outcome, f"{nothing}last answer about {asked}"
    if not has_any_news(reader, ticker):
        return outcome, f"{NEVER_ANY} ({asked})"
    return outcome, f"no news: {asked}"
