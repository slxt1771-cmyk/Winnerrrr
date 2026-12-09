"""Robustness diagnostics (PREREGISTRATION.md §7 flags). Pre-holdout data only.

- Lookbacks x {0.8, 1.0, 1.2} x vol target {15..35%}: Sharpe at 1x cost (fragility flag)
- PBO via CSCV across that grid
- Block-bootstrap Monte Carlo of the base config's daily returns -> drawdown distribution
- Historical kill-switch trip counts

Usage: python -m research.robustness [--variant daily]
"""
from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd

from bot.strategy.signals import LOOKBACK_DAYS, StrategyParams
from research import backtest as bt
from research import dsr as dsrmod
from research import metrics

SCALES = (0.8, 1.0, 1.2)
VOL_TARGETS = (0.15, 0.20, 0.25, 0.30, 0.35)
ALLOC = {"BTC/USD": 0.5, "ETH/USD": 0.5}


def block_bootstrap_dd(r: np.ndarray, horizon: int, n_runs: int = 1000, block: int = 20, seed: int = 7) -> np.ndarray:
    """Moving-block bootstrap: resample `block`-day chunks to build paths of `horizon` days;
    return each path's max drawdown."""
    rng = np.random.default_rng(seed)
    n = len(r)
    dds = np.empty(n_runs)
    for k in range(n_runs):
        starts = rng.integers(0, n - block + 1, size=horizon // block + 1)
        path = np.concatenate([r[s:s + block] for s in starts])[:horizon]
        eq = np.cumprod(1 + path)
        dds[k] = (eq / np.maximum.accumulate(eq) - 1).min()
    return dds


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--variant", default="daily", choices=["daily", "4h"])
    args = ap.parse_args()
    bars = bt.load_bars(include_holdout=False)  # holdout stays locked
    start = bt.evaluation_start(bars, bt.LIVE)
    rets, grid = {}, []
    for s in SCALES:
        lbs = tuple(int(round(n * s)) for n in LOOKBACK_DAYS)
        for vt in VOL_TARGETS:
            p = StrategyParams(lookback_days=lbs, vol_target=vt, variant=args.variant)
            sig = bt.build_signals(bars, bt.LIVE, p)
            res = bt.run_book(bars, sig, bt.LIVE, ALLOC, args.variant, start, bt.COSTS["1x"], 1.0, 1000.0)
            eq = metrics.daily_equity(res.equity)
            r = eq.pct_change().dropna()
            key = f"x{s}_vt{int(vt * 100)}"
            rets[key] = r
            grid.append({"config": key, "lookbacks": lbs, "vol_target": vt,
                         "sharpe_1x": metrics.sharpe(r), "cagr": metrics.cagr(eq), "max_dd": metrics.max_drawdown(eq)})
    base = next(g for g in grid if g["config"] == "x1.0_vt25")
    for g in grid:
        g["fragile_flag"] = bool(g["sharpe_1x"] < 0.5 * base["sharpe_1x"])
    R = pd.DataFrame(rets)
    pbo = dsrmod.pbo_cscv(R)
    trial_var = float((R.mean() / R.std(ddof=1)).var(ddof=1))  # cross-config SR variance (daily)

    r_base = R["x1.0_vt25"].dropna().to_numpy()
    full_dd = block_bootstrap_dd(r_base, len(r_base))
    six_m = block_bootstrap_dd(r_base, 182)
    eq_base = np.cumprod(1 + r_base)
    hist_dd = eq_base / np.maximum.accumulate(eq_base) - 1
    out = {
        "variant": args.variant,
        "grid": grid,
        "pbo": pbo,
        "cross_config_sr_var_daily": trial_var,
        "bootstrap": {
            "runs": 1000, "block_days": 20,
            "full_length_days": len(r_base),
            "p50_max_dd_full": float(np.percentile(full_dd, 50)),
            "p95_max_dd_full": float(np.percentile(full_dd, 5)),   # 5th pct of negative numbers = 95th worst
            "p95_max_dd_6m": float(np.percentile(six_m, 5)),
            "prob_dd_beyond_25pct_full": float((full_dd < -0.25).mean()),
            "prob_dd_beyond_25pct_6m": float((six_m < -0.25).mean()),
        },
        "historical_kill_switch": {
            "days_daily_loss_ge_5pct": int((r_base <= -0.05).sum()),
            "first_time_dd_beyond_25pct": (str(R.index[np.argmax(hist_dd < -0.25)].date())
                                           if (hist_dd < -0.25).any() else None),
            "max_dd": float(hist_dd.min()),
        },
        "flags": {
            "bootstrap_p95_dd_exceeds_kill_switch": bool(np.percentile(full_dd, 5) < -0.25),
            "any_fragile_config": any(g["fragile_flag"] for g in grid),
            "pbo_gt_0.5": pbo["pbo"] > 0.5,
        },
    }
    path = bt.OUT / f"robustness_{args.variant}.json"
    path.write_text(json.dumps(out, indent=2, default=bt._json_default))
    print(json.dumps({k: out[k] for k in ("pbo", "bootstrap", "historical_kill_switch", "flags")}, indent=2, default=bt._json_default))
    print(f"wrote {path}")


if __name__ == "__main__":
    main()
