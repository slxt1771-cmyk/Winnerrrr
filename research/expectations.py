"""What "normal" looks like for v1.0, so live behaviour can be judged without panic or tuning.

Descriptive statistics of the pre-registered v1.0 daily BTC/ETH book, pre-holdout, at 1x cost.
Not a variant and not a test: it changes nothing and does not count toward N.
Usage: python -m research.expectations  -> research/output/expectations.json
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from bot.strategy.signals import StrategyParams
from research import backtest as bt
from research import metrics

FLAT = 1e-6


def runs(mask: np.ndarray) -> list[int]:
    """Lengths of consecutive True runs."""
    out, n = [], 0
    for m in mask:
        if m:
            n += 1
        elif n:
            out.append(n)
            n = 0
    if n:
        out.append(n)
    return out


def underwater_spells(eq: pd.Series) -> list[int]:
    """Days from each new equity peak until it is regained (open spell counted to the end)."""
    return runs((eq < eq.cummax()).to_numpy())


def losing_streaks(rets: np.ndarray) -> list[int]:
    return runs(rets <= 0)


def main() -> None:
    bars = bt.load_bars(include_holdout=False)
    start = bt.evaluation_start(bars, bt.LIVE)
    sig = bt.build_signals(bars, bt.LIVE, StrategyParams())
    res = bt.run_book(bars, sig, bt.LIVE, {"BTC/USD": 0.5, "ETH/USD": 0.5}, "daily", start,
                      bt.COSTS["1x"], 1.0, 1000.0)
    eq = metrics.window(metrics.daily_equity(res.equity), None, "2025-01-01")
    w = res.weights.loc[eq.index]
    flat = (w.abs().sum(axis=1) < FLAT).to_numpy()
    closes, _, _ = bt.frames(bars, sig, bt.LIVE, "daily")
    trades = bt.submodel_trades(sig, bt.LIVE, "daily", closes)   # closed trade = one sub-model round trip
    trades = trades[(trades["exit_close"] > eq.index[0]) & (trades["exit_close"] <= eq.index[-1])].sort_values("exit_close")
    tr = trades["ret"].to_numpy()
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    monthly = eq.resample("ME").last().pct_change().dropna()
    flat_runs, uw = runs(flat), underwater_spells(eq)
    pct = lambda xs, q: float(np.percentile(xs, q)) if len(xs) else None  # noqa: E731
    out = {
        "source": "v1.0 daily BTC/ETH, 1x cost, evaluation start -> 2024-12-31 (pre-holdout)",
        "years": round(years, 2),
        "time_fully_flat": float(flat.mean()),
        "flat_spells_days": {"count": len(flat_runs), "median": pct(flat_runs, 50), "p90": pct(flat_runs, 90),
                             "longest": max(flat_runs, default=0)},
        "underwater_spells_days": {"median": pct(uw, 50), "p90": pct(uw, 90), "longest": max(uw, default=0)},
        "submodel_trades": {"per_year": len(tr) / years, "win_rate": float((tr > 0).mean()),
                            "avg_win": float(tr[tr > 0].mean()), "avg_loss": float(tr[tr <= 0].mean()),
                            "longest_losing_streak": max(losing_streaks(tr), default=0),
                            "p90_losing_streak": pct(losing_streaks(tr), 90)},
        "months": {"share_negative": float((monthly < 0).mean()), "share_exactly_flat": float((monthly.abs() < 1e-9).mean()),
                   "worst": float(monthly.min()), "best": float(monthly.max()),
                   "longest_negative_streak": max(runs((monthly < 0).to_numpy()), default=0)},
        "days_to_first_20_closed_trades_median": float(20 / (len(tr) / years) * 365.25),
    }
    (bt.OUT / "expectations.json").write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
