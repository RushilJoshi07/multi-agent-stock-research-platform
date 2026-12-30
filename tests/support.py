"""Helpers shared by the test packages. Fixtures live in conftest.py; plain functions live here so
tests can import them (`from support import ...`)."""

import re

import numpy as np
import pandas as pd

# fathom_test, plus one database per parallel worktree (fathom_test_a, fathom_test_b), so two
# test runs never truncate each other's tables. \Z, not $, which also matches before a newline.
TEST_DB_NAME = re.compile(r"\Afathom_test(_[a-z]+)?\Z")


def is_test_database(name: str | None) -> bool:
    return TEST_DB_NAME.match(name or "") is not None


def make_synthetic_data(n_bars: int = 500, seed: int = 42) -> pd.DataFrame:
    """Made-up daily prices for tests: a seeded random walk, the same on every run.

    Columns and index are named the way backtesting.py expects (Open, High, Low, Close, Volume;
    index "Date"). Imported unchanged from the old project's tests/conftest.py, so tests that
    depend on these exact values still hold.
    """
    rng = np.random.default_rng(seed)
    daily_returns = rng.normal(0.0005, 0.012, n_bars)
    close = 100.0 * np.exp(np.cumsum(daily_returns))

    dates = pd.bdate_range("2020-01-01", periods=n_bars)
    return pd.DataFrame(
        {
            "Open": close * rng.uniform(0.997, 1.000, n_bars),
            "High": close * rng.uniform(1.000, 1.010, n_bars),
            "Low": close * rng.uniform(0.990, 1.000, n_bars),
            "Close": close,
            "Volume": (rng.integers(500_000, 2_000_000, n_bars)).astype(float),
        },
        index=pd.DatetimeIndex(dates, name="Date"),
    )
