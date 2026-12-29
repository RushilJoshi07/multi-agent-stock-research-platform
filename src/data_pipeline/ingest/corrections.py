"""Correct stored days that Yahoo has changed since they were downloaded.

Yahoo keeps changing a day's volume, open, high and low for hours after the close. On 2026-09-08,
downloaded 2.6 hours after the close, 457 of 460 volumes were later different. So the nightly job
asks for the last few days again (docs/decisions/0010).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.market_calendar import NEW_YORK, is_session, session_close
from data_pipeline.db.models import IngestionRun, PriceBar
from data_pipeline.ingest.upsert import PRICE_COLUMNS, VOLUME_COLUMNS

# A day downloaded sooner than this after its close may still hold early values.
SETTLED_AFTER = timedelta(hours=24)
SIX_DECIMALS = Decimal("0.000001")  # what price_bars keeps
# Asked twice, Yahoo gives 86.302749 and 86.302756 for the same adjusted price: a relative
# difference of 0.00000008. One cent on a 9,000-dollar stock is 0.0000011, and must count.
ROUNDING = Decimal("0.0000005")


@dataclass(frozen=True)
class ChangedClose:
    day: date
    kind: str  # "raw" or "adj"
    old: Decimal
    new: Decimal


@dataclass(frozen=True)
class Correction:
    values_changed: int = 0
    closes: list[ChangedClose] = field(default_factory=list)
    # Days whose stored volume was kept, because Yahoo no longer has one.
    kept_volumes: list[date] = field(default_factory=list)


def differs(new: Decimal, old: Decimal) -> bool:
    """More than rounding."""
    return abs(new - old) > old * ROUNDING


def as_stored(value: float) -> Decimal:
    return Decimal(str(value)).quantize(SIX_DECIMALS)


def scale_moved(stored: Mapping[date, Decimal], bars: pd.DataFrame) -> bool:
    """Whether Yahoo's adjusted close changed on the oldest day that is both stored and in `bars`.

    A split or dividend changes the adjusted prices of every earlier day. If the oldest day asked
    for again has changed, so have all the days before it, and correcting only the recent ones would
    leave a price step that never happened. This doesn't wait for the action to be listed: Yahoo
    adjusts its prices on the morning of a split, and can apply a dividend later than it lists it.
    """
    common = [day for day in bars.index if day.date() in stored]
    if not common:
        return False
    return differs(as_stored(bars.loc[common[0], "adj_close"]), stored[common[0].date()])


def correct_stored_bars(session: Session, ticker: str, bars: pd.DataFrame) -> Correction:
    """Write `bars` over the stored days they belong to, raw values included. Adds no day. A stored
    volume is never replaced by 0, which is what yfinance writes when Yahoo has none."""
    changed, closes, kept_volumes = 0, [], []
    stored = session.scalars(
        select(PriceBar).where(
            PriceBar.ticker == ticker, PriceBar.date.in_([day.date() for day in bars.index])
        )
    )
    for row in stored:
        new = bars.loc[pd.Timestamp(row.date)]
        for name in PRICE_COLUMNS:
            before = getattr(row, name)
            after = as_stored(new[name])
            setattr(row, name, after)
            if not differs(after, before):
                continue
            changed += 1
            if name.endswith("_close"):
                closes.append(ChangedClose(row.date, name.removesuffix("_close"), before, after))
        for name in VOLUME_COLUMNS:
            if new[name] > 0:
                changed += getattr(row, name) != int(new[name])
                setattr(row, name, int(new[name]))
        if new["raw_volume"] == 0 and row.raw_volume > 0:
            kept_volumes.append(row.date)
        row.fetched_at = new["fetched_at"].to_pydatetime()
    closes.sort(key=lambda close: (close.day, close.kind))
    return Correction(changed, closes, sorted(kept_volumes))


def early_sessions(session: Session) -> list[date]:
    """Sessions that a run downloaded less than 24 hours after their close.

    Found from the runs, not from price_bars.fetched_at: rewriting the adjusted prices after a
    dividend moves fetched_at, and hides that the raw values are still the early ones.
    """
    early: set[date] = set()
    for started, finished in session.execute(
        select(IngestionRun.started_at, IngestionRun.finished_at)
    ):
        ended = finished or started
        today = ended.astimezone(NEW_YORK).date()
        # Two days back is enough: SETTLED_AFTER is one day, and a run can pass midnight.
        for day in (today - timedelta(days=n) for n in range(3)):
            if is_session(day) and session_close(day) <= ended:
                if started < session_close(day) + SETTLED_AFTER:
                    early.add(day)
    return sorted(early)
