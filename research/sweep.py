"""Landscape sweep: ~750 trend configurations, to see whether the trend result is robust
across the design space and where v1.0 sits in it.

THIS IS A DIAGNOSTIC, NOT A SELECTION. Nothing from it is adopted. If any configuration found
here is ever proposed for trading, it must be pre-registered and the DSR must count every
configuration in this sweep as a trial (N >= the sweep size). Pre-holdout data only.

Dimensions: lookback set {all 7, fast 4, slow 3} x lookback scale {0.5 .. 2.0} x vol target
{15, 25, 35%} x rebalance threshold {10, 20, 30, 40%} x assets {BTC, ETH, BTC+ETH}.
Usage: python -m research.sweep
"""
from __future__ import annotations

import itertools
import json
import time

import numpy as np
import pandas as pd

from bot.strategy import donchian, sizing
from bot.strategy.signals import BAR_LEN, LOOKBACK_DAYS
from research import backtest as bt
from research import dsr as dsrmod
from research import engine, metrics

SETS = {"all7": LOOKBACK_DAYS, "fast4": (20, 30, 60, 90), "slow3": (150, 250, 360)}
SCALES = (0.5, 0.65, 0.8, 1.0, 1.25, 1.5, 2.0)
VOL_TARGETS = (0.15, 0.25, 0.35)
THRESHOLDS = (0.10, 0.20, 0.30, 0.40)
BOOKS = {"BTC": {"BTC/USD": 1.0}, "ETH": {"ETH/USD": 1.0}, "BTC+ETH": {"BTC/USD": 0.5, "ETH/USD": 0.5}}


def main() -> None:
    t0 = time.time()
    bars = bt.load_bars(include_holdout=False)
    start = bt.evaluation_start(bars, bt.LIVE)
    closes = pd.concat({a: bars[a]["daily"]["close"] for a in bt.LIVE}, axis=1)
    sigma = {a: sizing.realized_vol(bars[a]["daily"]["close"]).to_numpy() for a in bt.LIVE}
    sub_cache: dict[tuple, pd.DataFrame] = {}

    def subs(a, n):
        if (a, n) not in sub_cache:
            sub_cache[(a, n)] = donchian.run_submodel(bars[a]["daily"]["close"], n)
        return sub_cache[(a, n)]

    rows, rets = [], {}
    for set_name, scale, vt, thr, book in itertools.product(SETS, SCALES, VOL_TARGETS, THRESHOLDS, BOOKS):
        lbs = tuple(sorted({max(5, int(round(n * scale))) for n in SETS[set_name]}))
        alloc = BOOKS[book]
        T, C = {}, {}
        for a in bt.LIVE:
            w = sizing.submodel_weight_array(sigma[a], vt)
            L = np.column_stack([subs(a, n)["long"].to_numpy() for n in lbs])
            ix = bars[a]["daily"].index
            T[a] = pd.Series((L * w[:, None]).mean(axis=1), index=ix)
            C[a] = pd.Series(np.column_stack([subs(a, n)["changed"].to_numpy() for n in lbs]).any(axis=1), index=ix)
        res = engine.simulate(closes, pd.DataFrame(T), pd.DataFrame(C).fillna(False).astype(bool), alloc, bt.COSTS["2x"], BAR_LEN["daily"],
                              start=start, equity0=1000.0, apply_caps=len(alloc) > 1, rebalance_threshold=thr)
        eq = metrics.daily_equity(res.equity)
        r = eq.pct_change().dropna()
        wf = metrics.window(eq, *bt.WINDOWS["walk_forward"])
        key = f"{set_name}|x{scale}|vt{int(vt * 100)}|thr{int(thr * 100)}|{book}"
        rets[key] = r
        rows.append({"config": key, "set": set_name, "scale": scale, "vol_target": vt, "threshold": thr, "book": book,
                     "lookbacks": lbs, "sharpe_pre_2x": metrics.sharpe(r), "sharpe_wf_2x": metrics.sharpe(wf.pct_change().dropna()),
                     "cagr_pre_2x": metrics.cagr(eq), "max_dd_pre_2x": metrics.max_drawdown(eq)})
    df = pd.DataFrame(rows)
    v1 = df[df.config == "all7|x1.0|vt25|thr20|BTC+ETH"].iloc[0]
    port = df[df.book == "BTC+ETH"]
    R = pd.DataFrame({k: v for k, v in rets.items() if k.endswith("BTC+ETH")})
    pbo = dsrmod.pbo_cscv(R, n_splits=10)
    summary = {
        "n_configs": len(df), "seconds": round(time.time() - t0, 1),
        "share_wf_sharpe_2x_gt_0": float((df.sharpe_wf_2x > 0).mean()),
        "share_wf_sharpe_2x_gt_0.5": float((df.sharpe_wf_2x > 0.5).mean()),
        "portfolio_wf_sharpe_2x_quantiles": {q: float(port.sharpe_wf_2x.quantile(q)) for q in (0.05, 0.25, 0.5, 0.75, 0.95)},
        "v1_wf_sharpe_2x": float(v1.sharpe_wf_2x),
        "v1_percentile_among_portfolio_configs_wf": float((port.sharpe_wf_2x < v1.sharpe_wf_2x).mean()),
        "v1_percentile_among_portfolio_configs_pre": float((port.sharpe_pre_2x < v1.sharpe_pre_2x).mean()),
        "pbo_portfolio_configs": pbo,
        "by_set_median_wf": df.groupby("set").sharpe_wf_2x.median().to_dict(),
        "by_threshold_median_wf": df.groupby("threshold").sharpe_wf_2x.median().to_dict(),
        "by_vol_target_median_wf": df.groupby("vol_target").sharpe_wf_2x.median().to_dict(),
        "by_scale_median_wf": df.groupby("scale").sharpe_wf_2x.median().to_dict(),
        "by_book_median_wf": df.groupby("book").sharpe_wf_2x.median().to_dict(),
    }
    df.to_csv(bt.OUT / "sweep_configs.csv", index=False)
    (bt.OUT / "sweep_summary.json").write_text(json.dumps(summary, indent=2, default=str))
    print(json.dumps(summary, indent=1, default=str))


if __name__ == "__main__":
    main()
