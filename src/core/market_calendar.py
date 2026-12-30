"""Which days the New York Stock Exchange trades, and which one's prices are final.

A daily bar fetched while the market is open is only part of a day. Everything that stores or
checks "the latest price" asks here which session is over, never the data itself.
"""

from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

import pandas as pd
from exchange_calendars import ExchangeCalendar, get_calendar

EXCHANGE = "XNYS"
NEW_YORK = ZoneInfo("America/New_York")

# How long after the close Yahoo's daily bar is taken to be final. This is an assumption, not a
# measured or documented figure.
AVAILABILITY_BUFFER = timedelta(hours=2)

# Well before the price history starts (2010-01-04). Fixed, because the library's default start
# moves forward every day.
CALENDAR_START = "2000-01-01"


class OutsideCalendarRange(ValueError):
    pass


@lru_cache
def _calendar() -> ExchangeCalendar:
    """The end is the library's default, about a year after the process started: later holidays
    are less certain, and `_check_covered` refuses any day past it."""
    return get_calendar(EXCHANGE, start=CALENDAR_START)


def _check_covered(day: date, calendar: ExchangeCalendar) -> None:
    first, last = calendar.first_session.date(), calendar.last_session.date()
    if not first <= day <= last:
        raise OutsideCalendarRange(
            f"{day} is outside the loaded {EXCHANGE} calendar ({first} to {last}). The calendar "
            "ends about a year after the process starts; if this one is that old, restart it."
        )


def last_completed_session(now: datetime) -> date:
    """The latest session whose close, plus AVAILABILITY_BUFFER, is at or before `now`."""
    if now.utcoffset() is None:
        raise ValueError(f"now must be timezone-aware, got the naive datetime {now.isoformat()}")
    calendar = _calendar()
    # Without this check, a `now` past the calendar's end would get its last session: a wrong day.
    _check_covered(now.astimezone(NEW_YORK).date(), calendar)

    # The closes are in UTC and already carry early closes and daylight saving.
    latest_close = pd.Timestamp(now.astimezone(UTC) - AVAILABILITY_BUFFER)
    completed = int(calendar.closes.searchsorted(latest_close, side="right"))
    if completed == 0:
        raise OutsideCalendarRange(
            f"no session in the loaded {EXCHANGE} calendar was complete at {now.isoformat()}"
        )
    return calendar.sessions[completed - 1].date()


def session_close(day: date) -> datetime:
    """When the exchange closes on `day`, in UTC. Raises ValueError if it doesn't trade that day."""
    if not is_session(day):
        raise ValueError(f"{day} is a day with no trading, so it has no close")
    return _calendar().closes[pd.Timestamp(day)].to_pydatetime()


def recent_sessions(last: date, count: int) -> list[date]:
    """The `count` sessions up to and including `last`, oldest first."""
    if not is_session(last):
        raise ValueError(f"{last} is a day with no trading")
    sessions = _calendar().sessions
    end = int(sessions.searchsorted(pd.Timestamp(last), side="right"))
    return [session.date() for session in sessions[max(0, end - count) : end]]


def is_session(day: date) -> bool:
    """Whether the exchange trades on `day`, early closes included."""
    if isinstance(day, datetime):
        raise TypeError("is_session takes a plain date; a datetime's day depends on its time zone")
    calendar = _calendar()
    _check_covered(day, calendar)
    return bool(calendar.is_session(pd.Timestamp(day)))
