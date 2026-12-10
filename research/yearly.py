"""Year-by-year v1.0 results vs buy-and-hold, plus a block-bootstrap confidence interval for
the pre-holdout Sharpe ratio. Pre-holdout only. Usage: python -m research.yearly"""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd

from bot.strategy.signals import StrategyParams
from research import backtest as bt
from research import metrics


def sharpe_ci(r: np.ndarray, n_boot: int = 2000, block: int = 20, seed: int = 11) -> tuple[float, float]:
    """95% interval of the annualized Sharpe from a moving-block bootstrap (keeps volatility
    clustering and fat tails that a normal-theory interval ignores)."""
    rng = np.random.default_rng(seed)
    n, out = len(r), np.empty(n_boot)
    for k in range(n_boot):
        starts = rng.integers(0, n - block + 1, size=n // block + 1)
        x = np.concatenate([r[s:s + block] for s in starts])[:n]
        out[k] = x.mean() / x.std(ddof=1) * math.sqrt(365)
    return float(np.percentile(out, 2.5)), float(np.percentile(out, 97.5))


def main() -> None:
    bars = bt.load_bars(include_holdout=False)
    start = bt.evaluation_start(bars, bt.LIVE)
    res = bt.run_book(bars, bt.build_signals(bars, bt.LIVE, StrategyParams()), bt.LIVE,
                      {"BTC/USD": 0.5, "ETH/USD": 0.5}, "daily", start, bt.COSTS["1x"], 1.0, 1000.0)
    eq = metrics.daily_equity(res.equity)
    w = res.weights.loc[eq.index].sum(axis=1)
    bh = pd.concat({a: bars[a]["daily"]["close"] for a in bt.LIVE}, axis=1)
    bh.index = bh.index + pd.Timedelta(days=1)
    bh = bh.loc[eq.index]
    bh_eq = (bh / bh.iloc[0]).mean(axis=1)
    rows = []
    for y in sorted(set(eq.index.year)):
        e = eq[eq.index.year == y]
        if len(e) < 30:   # e.g. the single 2025-01-01 00:00 close that ends the 2024 sample
            continue
        prev = eq[eq.index.year < y]
        e = pd.concat([prev.iloc[-1:], e]) if len(prev) else e
        b = bh_eq.loc[e.index]
        r = e.pct_change().dropna()
        rows.append({"year": y, "return": float(e.iloc[-1] / e.iloc[0] - 1), "bh_return": float(b.iloc[-1] / b.iloc[0] - 1),
                     "sharpe": metrics.sharpe(r), "max_dd": metrics.max_drawdown(e), "bh_max_dd": metrics.max_drawdown(b),
                     "avg_exposure": float(w.loc[e.index].mean())})
    r_all = eq.pct_change().dropna().to_numpy()
    lo, hi = sharpe_ci(r_all)
    out = {"yearly": rows, "sharpe_pre_holdout": metrics.sharpe(pd.Series(r_all)), "sharpe_95ci": [lo, hi]}
    (bt.OUT / "yearly.json").write_text(json.dumps(out, indent=2))
    print("year  v1.0   B&H 50/50  Sharpe  maxDD  B&H maxDD  exposure")
    for r in rows:
        print(f"{r['year']}  {r['return']:+6.1%}  {r['bh_return']:+8.1%}  {r['sharpe']:6.2f}  {r['max_dd']:6.1%}  {r['bh_max_dd']:8.1%}  {r['avg_exposure']:6.0%}")
    print(f"pre-holdout Sharpe {out['sharpe_pre_holdout']:.2f}, 95% block-bootstrap CI [{lo:.2f}, {hi:.2f}]")


if __name__ == "__main__":
    main()
