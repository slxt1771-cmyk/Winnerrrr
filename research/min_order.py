"""How often would a small account's orders fall below an exchange minimum? (validation report
item 7: "minimum order size not yet modelled").

Each v1.0 backtest fill (daily BTC/ETH, pre-holdout, 1x cost) is expressed as a fraction of
equity at the time, then scaled to a live account of $500 / $1,000 / $2,000, so the backtest's
compounding does not make later orders look bigger than a small account's would be. Reported:
order size quantiles and the share of orders (and of traded notional) under $1/$5/$10/$25.
Descriptive only: no rule changes, does not count toward N. Alpaca's actual minimum comes from
the Phase 0 check (scripts/check_alpaca.py prints min_order_size and its USD value).
Usage: python -m research.min_order  -> research/output/min_order.json
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from bot.strategy.signals import StrategyParams
from research import backtest as bt

ACCOUNTS = (500.0, 1000.0, 2000.0)
THRESHOLDS = (1.0, 5.0, 10.0, 25.0)


def main() -> None:
    bars = bt.load_bars(include_holdout=False)
    start = bt.evaluation_start(bars, bt.LIVE)
    sig = bt.build_signals(bars, bt.LIVE, StrategyParams())
    res = bt.run_book(bars, sig, bt.LIVE, {"BTC/USD": 0.5, "ETH/USD": 0.5}, "daily", start,
                      bt.COSTS["1x"], 0.0, 1000.0)            # min_notional 0: see every order
    f = res.fills
    # equity at (or just before) each order; the first orders predate the first mark: equity0
    eq_before = res.equity.asof(pd.DatetimeIndex(f["time"])).fillna(1000.0)
    frac = f["notional"].abs().to_numpy() / eq_before.to_numpy()
    frac = frac[np.isfinite(frac)]
    out = {"source": "v1.0 daily BTC/ETH fills, evaluation start -> 2024-12-31, sized as fraction of equity",
           "n_orders": int(len(frac)), "order_size_pct_of_equity": {
               "p10": float(np.percentile(frac, 10)), "median": float(np.median(frac)), "p90": float(np.percentile(frac, 90))},
           "by_account": {}}
    for acct in ACCOUNTS:
        usd = frac * acct
        out["by_account"][f"{acct:.0f}"] = {
            "median_order_usd": float(np.median(usd)), "p10_order_usd": float(np.percentile(usd, 10)),
            "share_orders_below": {f"{t:.0f}": float((usd < t).mean()) for t in THRESHOLDS},
            "share_notional_below": {f"{t:.0f}": float(usd[usd < t].sum() / usd.sum()) for t in THRESHOLDS}}
    (bt.OUT / "min_order.json").write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
