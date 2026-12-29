import math
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, computed_field


class BacktestResult(BaseModel):
    """One backtest's numbers. A metric is None when it couldn't be computed, never 0 or NaN:
    without trades there is no win rate and no Sharpe ratio (see no_trades)."""

    model_config = ConfigDict(allow_inf_nan=False)

    ticker: str
    start: date
    end: date
    sharpe_ratio: float | None
    max_drawdown_pct: float | None
    annual_return_pct: float | None
    total_return_pct: float | None
    num_trades: int
    win_rate_pct: float | None
    commission_pct: float
    indicators_used: list[str] = Field(default_factory=list)
    extended_indicators_used: list[str] = Field(default_factory=list)
    trade_returns: list[float] = Field(default_factory=list)
    exit_bars: list[int] = Field(default_factory=list)

    @computed_field
    @property
    def no_trades(self) -> bool:
        """Computed, not stored, so it can't disagree with num_trades."""
        return self.num_trades == 0

    @classmethod
    def from_stats(
        cls,
        stats: "pd.Series",  # noqa: F821 — avoid importing pandas at module level
        ticker: str,
        commission: float,
        indicators_used: list[str],
        extended_indicators_used: list[str],
    ) -> "BacktestResult":
        """Parse a backtesting.py stats Series into a BacktestResult."""

        def _f(key: str) -> float | None:
            """The metric, or None if it is absent, not a number, NaN or infinite."""
            try:
                v = float(stats.get(key))
            except (TypeError, ValueError):
                return None
            return v if math.isfinite(v) else None

        # Not .get(..., 0): a missing count must fail, not look like "no trades".
        num_trades = int(stats["# Trades"])
        trades = stats.get("_trades")
        trade_returns = trades["ReturnPct"].tolist() if trades is not None else []
        exit_bars = trades["ExitBar"].tolist() if trades is not None else []

        return cls(
            ticker=ticker,
            start=stats["Start"].date() if hasattr(stats["Start"], "date") else stats["Start"],
            end=stats["End"].date() if hasattr(stats["End"], "date") else stats["End"],
            sharpe_ratio=_f("Sharpe Ratio") if num_trades else None,
            max_drawdown_pct=_f("Max. Drawdown [%]"),
            annual_return_pct=_f("Return (Ann.) [%]"),
            total_return_pct=_f("Return [%]"),
            num_trades=num_trades,
            win_rate_pct=_f("Win Rate [%]") if num_trades else None,
            commission_pct=commission,
            indicators_used=indicators_used,
            extended_indicators_used=extended_indicators_used,
            trade_returns=trade_returns,
            exit_bars=exit_bars,
        )
