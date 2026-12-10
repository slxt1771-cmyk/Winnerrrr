"""How often would the pre-registered live stop rules (PREREGISTRATION §4.8) stop v1.0 at the
6-month evaluation by bad luck alone, if the backtest's return process is the truth?

Method: stationary-style block bootstrap (20-day blocks) of v1.0's pre-holdout daily net returns
at 1x and 2x cost; each draw is a 182-day live path. Criterion 1: net Sharpe < 0. Criterion 2:
max DD beyond the 182-day stop level from dd_windows.json. (Criterion 3, costs, is not a
return-path property and is left out.) Diagnostic only: changes nothing, not counted in N.
Usage: python -m research.false_stop -> research/output/false_stop.json
"""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd

from research import backtest as bt
from research import metrics

DAYS = 182
RUNS = 10_000
BLOCK = 20


def block_bootstrap_indices(n: int, horizon: int, block: int, rng) -> np.ndarray:
    """Moving-block bootstrap, as in research/robustness.py: random `block`-day chunks."""
    starts = rng.integers(0, n - block + 1, size=horizon // block + 1)
    return np.concatenate([np.arange(s, s + block) for s in starts])[:horizon]


def stop_rates(r: np.ndarray, dd_stop: float, days: int = DAYS, runs: int = RUNS, block: int = BLOCK,
               seed: int = 7) -> dict:
    rng = np.random.default_rng(seed)
    c1 = c2 = either = 0
    for _ in range(runs):
        x = r[block_bootstrap_indices(len(r), days, block, rng)]
        sd = x.std()
        sharpe = x.mean() / sd * math.sqrt(365) if sd > 0 else 0.0
        eq = np.cumprod(1 + x)
        mdd = float((eq / np.maximum.accumulate(np.concatenate([[1.0], eq]))[1:] - 1).min())
        s1, s2 = sharpe < 0, mdd < dd_stop
        c1 += s1
        c2 += s2
        either += s1 or s2
    return {"p_sharpe_below_0": c1 / runs, "p_dd_beyond_stop": c2 / runs, "p_any_stop": either / runs}


def main() -> None:
    dd_stop = json.loads((bt.OUT / "dd_windows.json").read_text())["by_window_days"]["182"]["stop_if_live_dd_beyond"]
    bars = bt.load_bars(include_holdout=False)
    start = bt.evaluation_start(bars, bt.LIVE)
    from bot.strategy.signals import StrategyParams
    sig = bt.build_signals(bars, bt.LIVE, StrategyParams())
    out = {"days": DAYS, "runs": RUNS, "block_days": BLOCK, "dd_stop_level_182d": dd_stop, "by_cost": {}}
    for label in ("1x", "2x"):
        res = bt.run_book(bars, sig, bt.LIVE, {"BTC/USD": 0.5, "ETH/USD": 0.5}, "daily", start,
                          bt.COSTS[label], 1.0, 1000.0)
        eq = metrics.window(metrics.daily_equity(res.equity), None, "2025-01-01")
        for win, (s, e) in {"pre_holdout": (None, "2025-01-01"), "walk_forward": bt.WINDOWS["walk_forward"]}.items():
            r = metrics.window(eq, s, e).pct_change().dropna().to_numpy()
            full_sharpe = r.mean() / r.std() * math.sqrt(365)
            # Normal approximation for comparison: SE of an annualised Sharpe over T years ~ sqrt(1/T)
            approx = float(0.5 * math.erfc(full_sharpe / math.sqrt(365 / DAYS) / math.sqrt(2)))
            out["by_cost"].setdefault(label, {})[win] = {
                "source_sharpe": float(full_sharpe), **stop_rates(r, dd_stop),
                "p_sharpe_below_0_normal_approx": approx}
    (bt.OUT / "false_stop.json").write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    pd.set_option("display.width", 120)
    main()
