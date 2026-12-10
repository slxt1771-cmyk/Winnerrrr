"""Gross P&L attribution of v1.0 by asset x lookback (descriptive; not a variant, no N).

Each sub-model's slice of the portfolio is alloc[asset] * w(t) / 7 while it is long, where
w = min(0.25 / sigma_90, 1). Its contribution on day t+1 is that slice times the asset's
close-to-close return (decided at close t, earned over the next bar). Summed over the
pre-holdout window, before costs and caps, so slices sum close to (not exactly) the book.
Usage: python -m research.attribution -> research/output/attribution.json
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from bot.strategy import sizing
from bot.strategy.signals import StrategyParams
from research import backtest as bt

ALLOC = {"BTC/USD": 0.5, "ETH/USD": 0.5}


def main() -> None:
    bars = bt.load_bars(include_holdout=False)
    start = bt.evaluation_start(bars, bt.LIVE)
    sig = bt.build_signals(bars, bt.LIVE, StrategyParams())
    rows = {}
    for a in bt.LIVE:
        close = bars[a]["daily"]["close"]
        nxt = close.pct_change().shift(-1)                      # return earned after deciding at t
        w = pd.Series(sizing.submodel_weight_array(sig[a]["targets"]["sigma"].to_numpy()), index=close.index)
        keep = (close.index >= start) & (close.index < pd.Timestamp("2024-12-31", tz="UTC"))
        for n, sm in sig[a]["submodels"].items():
            slice_ = ALLOC[a] * w * sm["long"].astype(float) / len(sig[a]["submodels"])
            contrib = (slice_ * nxt)[keep].fillna(0.0)
            rows[f"{a} {n}d"] = {"sum_simple_return": float(contrib.sum()),
                                 "time_long": float(sm["long"][keep].mean()),
                                 "sharpe_of_slice": float(contrib.mean() / contrib.std() * np.sqrt(365))
                                 if contrib.std() > 0 else 0.0}
    total = sum(r["sum_simple_return"] for r in rows.values())
    for r in rows.values():
        r["share_of_total"] = r["sum_simple_return"] / total
    by_n = {}
    for k, r in rows.items():
        n = k.split()[1]
        by_n[n] = by_n.get(n, 0.0) + r["share_of_total"]
    by_asset = {a: sum(r["share_of_total"] for k, r in rows.items() if k.startswith(a)) for a in bt.LIVE}
    out = {"window": "evaluation start -> 2024-12-30, gross, uncapped", "sum_of_slices": total,
           "share_by_lookback": by_n, "share_by_asset": by_asset, "slices": rows}
    (bt.OUT / "attribution.json").write_text(json.dumps(out, indent=2))
    print("share of gross P&L by lookback:", {k: f"{v:.0%}" for k, v in by_n.items()})
    print("by asset:", {k: f"{v:.0%}" for k, v in by_asset.items()})
    for k, r in rows.items():
        print(f"  {k:14} share {r['share_of_total']:6.1%}  long {r['time_long']:5.1%}  slice Sharpe {r['sharpe_of_slice']:.2f}")


if __name__ == "__main__":
    main()
