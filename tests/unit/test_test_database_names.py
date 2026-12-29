"""The guard on which database tests may use. Test fixtures truncate tables, so a wrong name here
would wipe real data."""

import pytest

from support import is_test_database


@pytest.mark.parametrize("name", ["fathom_test", "fathom_test_a", "fathom_test_b"])
def test_test_databases_are_accepted(name: str) -> None:
    assert is_test_database(name)


@pytest.mark.parametrize(
    "name",
    [
        "fathom",
        "strategy_research",
        "fathom_test_",
        "fathom_test_1",
        "fathom_test_A",
        "fathom_test_a_b",
        "xfathom_test",
        "fathom_testing",
        "fathom_test\n",
        "",
        None,
    ],
)
def test_every_other_name_is_refused(name: str | None) -> None:
    assert not is_test_database(name)
