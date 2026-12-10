"""Reference table for live failure criterion #2 (PREREGISTRATION.md §8): the backtest's worst
max-drawdown over every rolling window of a given length. Live evaluation compares its own
max DD against 1.5x the value for the matching window length.

Uses the pre-registered model (v1.0 daily portfolio, 1x costs), pre-holdout only.
Usage: python -m research.dd_windows
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

WINDOWS_DAYS = [30, 60, 91, 182, 273, 365, 547, 730]


def worst_dd_by_window(eq: pd.Series, days: int) -> float:
    """Worst max drawdown among all rolling windows of `days` daily observations."""
    v = eq.to_numpy()
    worst = 0.0
    for s in range(0, len(v) - days):
        w = v[s:s + days + 1]
        dd = (w / np.maximum.accumulate(w) - 1).min()
        worst = min(worst, dd)
    return float(worst)


def main() -> None:
    eq = pd.read_csv("research/output/equity_daily_portfolio_1x.csv", index_col=0, parse_dates=True).iloc[:, 0]
    eq = eq[eq.index <= pd.Timestamp("2025-01-01", tz="UTC")]
    table = {d: {"backtest_worst_dd": worst_dd_by_window(eq, d)} for d in WINDOWS_DAYS}
    for d in table:
        table[d]["stop_if_live_dd_beyond"] = 1.5 * table[d]["backtest_worst_dd"]
    out = {"source": "v1.0 daily portfolio, 1x cost, pre-holdout", "by_window_days": table}
    open("research/output/dd_windows.json", "w").write(json.dumps(out, indent=2))
    print("window  backtest worst DD  live stop level (1.5x)")
    for d, r in table.items():
        print(f"{d:>5}d  {r['backtest_worst_dd']:>16.1%}  {r['stop_if_live_dd_beyond']:>20.1%}")


if __name__ == "__main__":
    main()
