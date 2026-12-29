"""Compare what Yahoo returned with what it should have returned."""

import math
from collections.abc import Collection, Iterable
from datetime import date, timedelta
from decimal import Decimal

import pandas as pd

from core.market_calendar import is_session
from data_pipeline.fetch.client import FetchError
from data_pipeline.fetch.prices import FetchedPrices

# Smaller splits aren't checked: a price step of less than a third can be an ordinary bad day.
SPLIT_CHECK_MIN_RATIO = 1.5
# How close the price step must be to the split's to count as the split itself.
SPLIT_CHECK_TOLERANCE = 0.15


def missing_sessions(
    fetched: FetchedPrices,
    last_session: date,
    known_since: date | None,
    stored: Collection[date] = (),
) -> list[date]:
    """Trading days up to `last_session` that are neither complete in `fetched` nor stored.

    `known_since` is the first day a bar was due. None means nothing is known about the ticker, so
    counting starts at Yahoo's first day for it: a company listed in 2024 isn't missing 2010.
    """
    have = {*to_dates(fetched.bars), *stored}
    first = known_since or min([*to_dates(fetched.priced), *fetched.unpriced])
    days = (first + timedelta(days=n) for n in range((last_session - first).days + 1))
    return [day for day in days if day not in have and is_session(day)]


def require_split_applied(fetched: FetchedPrices, split_day: date, ratio: Decimal) -> None:
    """Raise FetchError if the adjusted prices still show the split as a price step.

    Yahoo could list a split before it has adjusted its history. After a 4-for-1 split that history
    falls to a quarter in one day; once adjusted, that day is an ordinary one.
    """
    if max(ratio, 1 / ratio) < SPLIT_CHECK_MIN_RATIO:
        return
    closes = fetched.priced["adj_close"]
    is_before = closes.index < pd.Timestamp(split_day)
    before, after = closes[is_before], closes[~is_before]
    if before.empty:
        return  # older than every price here, so there is nothing to adjust
    if after.empty:
        raise FetchError(
            f"nothing was changed: no price on or after the {ratio:f} split of {split_day}, so "
            "whether Yahoo has adjusted for it can't be checked"
        )
    step = after.iloc[0] / before.iloc[-1]
    if abs(math.log(step * float(ratio))) < math.log(1 + SPLIT_CHECK_TOLERANCE):
        raise FetchError(
            f"nothing was changed: Yahoo lists a {ratio:f} split on {split_day}, but its adjusted "
            "prices still jump by that much on the day"
        )


def to_dates(bars: pd.DataFrame) -> list[date]:
    return [day.date() for day in bars.index]


def iso_list(days: Iterable[date]) -> str:
    return ", ".join(day.isoformat() for day in sorted(days))
