"""How Fathom behaves towards Yahoo: retries, waiting, and turning failures into FetchError."""

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager

import yfinance as yf
from tenacity import RetryCallState, before_sleep_log, retry
from yfinance.exceptions import YFRateLimitError

logger = logging.getLogger(__name__)

# Yahoo publishes no limits for this service, so every number here is a cautious guess.
ATTEMPTS = 3
RETRY_WAIT_S = 4
# After "too many requests": 1, 2, then 4 minutes before giving the ticker up.
RATE_LIMIT_ATTEMPTS = 4
RATE_LIMIT_WAIT_S = 60
# Once this many tickers in a row were given up that way, the run stops asking.
RATE_LIMIT_GIVE_UP_AFTER = 3
PAUSE_BETWEEN_TICKERS_S = 0.5


class FetchError(Exception):
    """A source gave no usable answer, after any retries."""


class RateLimited(FetchError):
    """Yahoo refused because of too many requests."""


def fetch_error(exc: Exception) -> FetchError:
    kind = RateLimited if isinstance(exc, YFRateLimitError) else FetchError
    return kind(str(exc) or type(exc).__name__)


def _rate_limited(state: RetryCallState) -> bool:
    return isinstance(state.outcome.exception(), YFRateLimitError)


def _give_up(state: RetryCallState) -> bool:
    return state.attempt_number >= (RATE_LIMIT_ATTEMPTS if _rate_limited(state) else ATTEMPTS)


def _wait(state: RetryCallState) -> float:
    if _rate_limited(state):
        return RATE_LIMIT_WAIT_S * 2 ** (state.attempt_number - 1)
    return RETRY_WAIT_S


retry_on_failure = retry(
    stop=_give_up,
    wait=_wait,
    reraise=True,
    before_sleep=before_sleep_log(logger, logging.WARNING),
)


@contextmanager
def yahoo_errors_raised() -> Iterator[None]:
    """By default yfinance logs an error and returns an empty table, so "the network is down"
    looks the same as "no prices" and nothing gets retried."""
    previous = yf.config.debug.hide_exceptions
    yf.config.debug.hide_exceptions = False
    try:
        yield
    finally:
        yf.config.debug.hide_exceptions = previous


class Turns:
    """One run's pace: a pause between tickers, and a stop when Yahoo keeps refusing."""

    def __init__(self) -> None:
        self._first = True
        self._refused_in_a_row = 0
        # Metadata comes from another Yahoo service, which can refuse while prices still work.
        self.metadata_refused = False

    @contextmanager
    def next(self) -> Iterator[None]:
        """Wrap the requests for one ticker. A ticker that needs none shouldn't take a turn."""
        if self._refused_in_a_row >= RATE_LIMIT_GIVE_UP_AFTER:
            raise RateLimited(
                f"not tried: Yahoo refused {RATE_LIMIT_GIVE_UP_AFTER} tickers in a row for too "
                "many requests"
            )
        if not self._first:
            time.sleep(PAUSE_BETWEEN_TICKERS_S)
        self._first = False
        try:
            yield
        except RateLimited:
            self._refused_in_a_row += 1
            raise
        except Exception:
            self._refused_in_a_row = 0
            raise
        self._refused_in_a_row = 0
