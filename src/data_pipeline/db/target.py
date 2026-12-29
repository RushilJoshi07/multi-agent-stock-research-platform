"""Which database a migration may change.

A migration names its database. The real one needs its name twice, so that neither a default setting
nor a forgotten option can reach it. The reason is in
docs/explanations/phase-1/step-07-time-zones.md, "What went wrong on the way".
"""

from collections.abc import Mapping

from sqlalchemy import URL, make_url

from core.db_guard import refuse_old_database

REAL_DATABASE = "fathom"
OPTIONS = {"database", "confirm", "mode"}


class TargetRefused(RuntimeError):
    pass


def migration_target(configured_url: str, options: Mapping[str, str]) -> URL:
    """The URL to migrate: the server from the settings, the database from `-x database=`."""
    # First, so a setting that points at the old project is reported as exactly that.
    refuse_old_database(configured_url)
    unknown = set(options) - OPTIONS
    if unknown:
        raise TargetRefused(f"Unknown option {sorted(unknown)}. A misspelt rehearsal must not run.")
    # No default: whoever leaves it out or misspells it would get the one they didn't mean.
    if options.get("mode") not in ("rehearse", "apply"):
        raise TargetRefused("Say which: -x mode=rehearse (run and undo) or -x mode=apply.")
    name = options.get("database")
    if not name:
        raise TargetRefused(
            "Name the database: -x database=<name>, or make migrate DB=<name> MODE=..."
        )
    if name == REAL_DATABASE and options.get("confirm") != REAL_DATABASE:
        raise TargetRefused(
            f"{REAL_DATABASE!r} is the real database. Back it up, then add -x "
            f"confirm={REAL_DATABASE} (with make: CONFIRM={REAL_DATABASE})."
        )
    url = make_url(configured_url).set(database=name)
    # A dbname in the query would win over the name just checked.
    return url.difference_update_query(["dbname"])


def refuse_real_database(url: str) -> None:
    """For Python callers, which are tests: they never have a reason to migrate the real one."""
    parsed = make_url(url)
    if REAL_DATABASE in (parsed.database, parsed.query.get("dbname")):
        raise TargetRefused(f"Refusing to migrate {REAL_DATABASE!r} from Python. Use make migrate.")
