"""Fixed dates, so every expected answer can be checked by hand against the NYSE calendar.
In 2026: Thanksgiving is 11-26, early closes (13:00 ET) are 11-27 and 12-24, Christmas is a Friday,
and US clocks change on 03-08 and 11-01."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import exchange_calendars
import pytest

from core import market_calendar
from core.market_calendar import (
    OutsideCalendarRange,
    is_session,
    last_completed_session,
    recent_sessions,
    session_close,
)

NEW_YORK = ZoneInfo("America/New_York")


def et(year: int, month: int, day: int, hour: int = 12, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=NEW_YORK)


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        pytest.param(et(2026, 11, 14), date(2026, 11, 13), id="saturday"),
        pytest.param(et(2026, 11, 15), date(2026, 11, 13), id="sunday"),
        pytest.param(et(2026, 11, 26, 20), date(2026, 11, 25), id="thanksgiving"),
        pytest.param(et(2026, 11, 16, 15), date(2026, 11, 13), id="monday-before-close"),
        pytest.param(et(2026, 11, 16, 17, 59), date(2026, 11, 13), id="monday-inside-buffer"),
        pytest.param(et(2026, 11, 16, 18), date(2026, 11, 16), id="monday-buffer-just-over"),
        pytest.param(et(2026, 11, 27, 14, 59), date(2026, 11, 25), id="early-close-in-buffer"),
        pytest.param(et(2026, 11, 27, 15), date(2026, 11, 27), id="early-close-buffer-over"),
        pytest.param(et(2026, 12, 24, 14, 59), date(2026, 12, 23), id="christmas-eve-in-buffer"),
        pytest.param(et(2026, 12, 24, 15), date(2026, 12, 24), id="christmas-eve-buffer-over"),
        pytest.param(et(2026, 12, 25, 20), date(2026, 12, 24), id="christmas"),
    ],
)
def test_last_completed_session(now: datetime, expected: date) -> None:
    assert last_completed_session(now) == expected


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        # 00:30 UTC on Tuesday is 19:30 on Monday in New York.
        pytest.param(datetime(2026, 11, 17, 0, 30, tzinfo=UTC), date(2026, 11, 16), id="tuesday"),
        # 01:00 UTC on Saturday is 20:00 on Friday in New York.
        pytest.param(datetime(2026, 11, 14, 1, 0, tzinfo=UTC), date(2026, 11, 13), id="saturday"),
    ],
)
def test_utc_input_already_on_the_next_calendar_day(now: datetime, expected: date) -> None:
    assert last_completed_session(now) == expected


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        # Clocks go forward on Sunday 03-08: 18:00 ET is 23:00 UTC on Friday, 22:00 UTC on Monday.
        pytest.param(datetime(2026, 3, 6, 22, 0, tzinfo=UTC), date(2026, 3, 5), id="spring-fri"),
        pytest.param(datetime(2026, 3, 6, 23, 0, tzinfo=UTC), date(2026, 3, 6), id="spring-fri-ok"),
        pytest.param(datetime(2026, 3, 9, 22, 0, tzinfo=UTC), date(2026, 3, 9), id="spring-mon-ok"),
        # Clocks go back on Sunday 11-01: 18:00 ET is 22:00 UTC on Friday, 23:00 UTC on Monday.
        pytest.param(datetime(2026, 10, 30, 22, 0, tzinfo=UTC), date(2026, 10, 30), id="fall-fri"),
        pytest.param(datetime(2026, 11, 2, 22, 0, tzinfo=UTC), date(2026, 10, 30), id="fall-mon"),
        pytest.param(datetime(2026, 11, 2, 23, 0, tzinfo=UTC), date(2026, 11, 2), id="fall-mon-ok"),
    ],
)
def test_daylight_saving_change(now: datetime, expected: date) -> None:
    assert last_completed_session(now) == expected


def test_the_result_is_a_plain_date() -> None:
    assert type(last_completed_session(et(2026, 11, 14))) is date


def test_a_naive_datetime_is_refused() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        last_completed_session(datetime(2026, 11, 16, 18, 0))


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        pytest.param(date(2026, 11, 16), True, id="monday"),
        pytest.param(date(2026, 11, 27), True, id="early-close"),
        pytest.param(date(2026, 11, 14), False, id="saturday"),
        pytest.param(date(2026, 11, 26), False, id="thanksgiving"),
        pytest.param(date(2026, 12, 25), False, id="christmas"),
        # The first day of the restored price history, and the holiday before it.
        pytest.param(date(2010, 1, 4), True, id="first-price-day"),
        pytest.param(date(2010, 1, 1), False, id="new-year"),
    ],
)
def test_is_session(day: date, expected: bool) -> None:
    assert is_session(day) is expected


def test_is_session_refuses_a_datetime() -> None:
    """A datetime is a date to Python, but which day it falls on depends on the time zone."""
    with pytest.raises(TypeError, match="plain date"):
        is_session(et(2026, 11, 16))


@pytest.mark.parametrize("year", [1990, 2100])
def test_a_year_the_calendar_does_not_cover_is_refused(year: int) -> None:
    with pytest.raises(OutsideCalendarRange, match=str(year)):
        last_completed_session(et(year, 6, 15))
    with pytest.raises(OutsideCalendarRange, match=str(year)):
        is_session(date(year, 6, 15))


@pytest.fixture
def calendar_ending_in_june(monkeypatch: pytest.MonkeyPatch) -> date:
    """What a process sees when it has been running since before its calendar ran out."""
    calendar = exchange_calendars.get_calendar("XNYS", start="2026-01-02", end="2026-06-30")
    monkeypatch.setattr(market_calendar, "_calendar", lambda: calendar)
    return date(2026, 6, 30)


def test_a_process_that_outlives_its_calendar_fails_loudly(calendar_ending_in_june: date) -> None:
    assert last_completed_session(et(2026, 6, 30, 18)) == calendar_ending_in_june
    for day in (calendar_ending_in_june + timedelta(days=n) for n in (1, 7)):
        with pytest.raises(OutsideCalendarRange, match="restart"):
            last_completed_session(et(day.year, day.month, day.day))
        with pytest.raises(OutsideCalendarRange, match="restart"):
            is_session(day)


def test_before_the_first_session_completes_there_is_no_answer(
    calendar_ending_in_june: date,
) -> None:
    with pytest.raises(OutsideCalendarRange):
        last_completed_session(et(2026, 1, 2, 17, 59))
    assert last_completed_session(et(2026, 1, 2, 18)) == date(2026, 1, 2)


def test_session_close_knows_early_closes_and_daylight_saving() -> None:
    assert session_close(date(2026, 7, 6)) == datetime(2026, 7, 6, 20, 0, tzinfo=UTC)
    assert session_close(date(2026, 12, 28)) == datetime(2026, 12, 28, 21, 0, tzinfo=UTC)
    # Christmas Eve: 13:00 in New York.
    assert session_close(date(2026, 12, 24)) == datetime(2026, 12, 24, 18, 0, tzinfo=UTC)


def test_session_close_refuses_a_day_without_trading() -> None:
    with pytest.raises(ValueError, match="2026-12-25"):
        session_close(date(2026, 12, 25))


def test_recent_sessions_skips_weekends_and_holidays() -> None:
    assert recent_sessions(date(2026, 12, 28), 3) == [
        date(2026, 12, 23),
        date(2026, 12, 24),
        date(2026, 12, 28),
    ]
