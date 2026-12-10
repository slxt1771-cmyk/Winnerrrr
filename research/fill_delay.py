"""Execution-delay test: what if fills happen N hours after the bar close instead of at it?

The live bot decides at the close (00:00 UTC + 2 min) and works a limit order for up to
30 minutes before falling back to market. The backtest assumed a fill at the close itself.
This re-runs v1.0 with fills at the Coinbase price N hours after each close (N = 0, 1, 2, 4).
N = 1 is a conservative stand-in for the real ~30-minute execution window.

Diagnostic only: same rules, so no variant is added to the DSR count. Pre-holdout data only.
Usage: python -m research.fill_delay
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from bot.data import historical as h
from bot.strategy.signals import BAR_LEN, StrategyParams
from research import backtest as bt
from research import engine, metrics

DELAYS_H = [0, 1, 2, 4]


def delayed_prices(variant: str, assets: list[str], delay_h: int) -> pd.DataFrame:
    """Price at (bar close + delay_h hours), indexed by bar label. The price at time X is the
    close of the hourly candle that STARTS at X - 1h."""
    out = {}
    for a in assets:
        hr = h.fill_hourly_gaps(h.load_hourly(h.cache_path(bt.DATA, "coinbase", a)))
        hr = hr[hr.index < bt.HOLDOUT_START + pd.Timedelta(hours=delay_h)]  # need a few hours past the cut
        bars = h.aggregate(hr[hr.index < bt.HOLDOUT_START], "1D" if variant == "daily" else "4h")
        when = bars.index + BAR_LEN[variant] + pd.Timedelta(hours=delay_h) - pd.Timedelta(hours=1)
        out[a] = pd.Series(hr["close"].reindex(when).to_numpy(), index=bars.index)
    return pd.DataFrame(out)


def adverse_move_bps(fills: pd.DataFrame) -> float:
    """Notional-weighted price drift from decision (close) to fill; positive = worse for us."""
    if fills.empty:
        return float("nan")
    drift = fills["fill_price"] / fills["price"] - 1
    signed = np.where(fills["notional"] > 0, drift, -drift)
    w = fills["notional"].abs()
    return float((signed * w).sum() / w.sum() * 1e4)


def main() -> None:
    bars = bt.load_bars(include_holdout=False)
    start = bt.evaluation_start(bars, bt.LIVE)
    alloc = {"BTC/USD": 0.5, "ETH/USD": 0.5}
    out = {}
    for variant in ("daily", "4h"):
        sig = bt.build_signals(bars, bt.LIVE, StrategyParams(variant=variant))
        closes, targets, changed = bt.frames(bars, sig, bt.LIVE, variant)
        out[variant] = {}
        for d in DELAYS_H:
            fp = delayed_prices(variant, bt.LIVE, d)
            for clabel in ("1x", "2x"):
                res = engine.simulate(closes, targets, changed, alloc, bt.COSTS[clabel], BAR_LEN[variant],
                                      start=bt.variant_start_label(variant, start), equity0=1000.0,
                                      min_notional=1.0, fill_prices=fp)
                eq = metrics.daily_equity(res.equity)
                row = {}
                for w in ("calibration", "walk_forward", "pre_holdout"):
                    s, e = bt.WINDOWS[w]
                    m = metrics.summarize(metrics.window(eq, s, e))
                    row[w] = {k: m[k] for k in ("cagr", "sharpe", "max_dd")}
                row["adverse_move_bps_per_fill"] = adverse_move_bps(res.fills)
                row["fills"] = len(res.fills)
                out[variant][f"delay_{d}h_{clabel}"] = row
    path = bt.OUT / "fill_delay.json"
    path.write_text(json.dumps(out, indent=2, default=bt._json_default))
    for v, rows in out.items():
        for k, r in rows.items():
            print(f"{v:5} {k:14} WF sharpe {r['walk_forward']['sharpe']:.2f} cagr {r['walk_forward']['cagr']:.3f} | "
                  f"pre sharpe {r['pre_holdout']['sharpe']:.2f} cagr {r['pre_holdout']['cagr']:.3f} dd {r['pre_holdout']['max_dd']:.3f} | "
                  f"adverse {r['adverse_move_bps_per_fill']:+.1f} bps/fill")
    print(f"wrote {path}")


if __name__ == "__main__":
    main()
