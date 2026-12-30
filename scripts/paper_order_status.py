"""Ask Alpaca how a paper order stands now, and store it if it changed.

    make paper-order-status ORDER=fathom-...

It only reads at Alpaca: it can't send, change or cancel an order. The database is the one of
Phase 2, where the first order is stored.
"""

import sys

from sqlalchemy import make_url
from sqlalchemy.orm import Session, sessionmaker

from core.config import Settings, get_settings
from core.db import make_engine
from data_sources.alpaca.connection import NotPaper
from data_sources.alpaca.order_status import OrderConflict, UnknownOrder, check_order, order_history
from data_sources.client import SourceUnavailable
from data_sources.models import PaperOrder

DATABASE = "fathom_phase2"


def main(argv: list[str], settings: Settings, session_factory: sessionmaker[Session]) -> int:
    [number] = argv
    problem, found = None, None
    try:
        found = check_order(settings, session_factory, number)
    except OrderConflict as exc:
        problem = f"Stored as a conflict, and a person has to look at it: {exc}"
    except (SourceUnavailable, UnknownOrder, NotPaper) as exc:
        problem = f"No new status: {exc}"
    for row in order_history(session_factory, number):
        print(_line(row))
    if problem:
        print(problem)
        return 1
    print("Stored as a new row." if found.is_new else "Nothing new since the last row.")
    return 0


def _line(row: PaperOrder) -> str:
    text = f"{row.available_at:%Y-%m-%d %H:%M:%S %Z}  {row.status}: {row.side} {row.quantity:f} "
    text += f"{row.ticker}, limit {row.limit_price}, filled {row.filled_quantity}"
    text += f" at {row.filled_average_price}" if row.filled_average_price is not None else ""
    return text + (f". {row.detail}" if row.detail else "")


def sessions(settings: Settings) -> sessionmaker[Session]:
    url = make_url(settings.database_url).set(database=DATABASE)
    return sessionmaker(bind=make_engine(url))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], get_settings(), sessions(get_settings())))
