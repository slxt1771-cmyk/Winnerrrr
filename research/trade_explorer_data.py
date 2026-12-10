"""Export the v1.0 daily backtest (pre-holdout, 1x costs) as one JSON file for the interactive
trade explorer page (research/output/trade_explorer/).

    python -m research.trade_explorer_data

Uses the exact functions research/backtest.py uses, so the numbers match results_pre_holdout.json.
The holdout (2025+) is never loaded. Every date in the output is a bar CLOSE date (UTC), i.e. the
day the bot would have acted.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from bot.strategy.signals import StrategyParams
from research import backtest as bt

OUT = bt.OUT / "trade_explorer" / "data.json"
DAY = pd.Timedelta(days=1)


def sig4(x: float) -> float | None:
    """Round to 5 significant figures (keeps the file small); NaN -> None."""
    if x is None or not np.isfinite(x):
        return None
    return float(f"{x:.5g}")


def main() -> None:
    bars = bt.load_bars(include_holdout=False)
    start = bt.evaluation_start(bars, bt.LIVE)
    params = StrategyParams(variant="daily")
    sig = bt.build_signals(bars, bt.LIVE, params)
    alloc = {"BTC/USD": 0.5, "ETH/USD": 0.5}
    cost = bt.COSTS["1x"]
    res = bt.run_book(bars, sig, bt.LIVE, alloc, "daily", start, cost, 1.0, 1000.0, True)

    eq = res.equity
    idx = eq.index                                   # close times
    labels = idx - DAY                               # bar-start labels for signal frames
    out = {
        "meta": {
            "start": str(idx[0].date()), "end": str(idx[-1].date()),
            "cost_per_side": cost, "equity0": 1000.0,
            "lookbacks": list(params.lookback_days),
            "note": "Backtest, not live trading. Daily bars, 1x costs, holdout (2025+) excluded.",
        },
        "dates": [str(d.date()) for d in idx],
        "equity": [round(float(v), 2) for v in eq],
        "assets": {},
        "fills": [],
    }

    # buy & hold 50/50, bought at the first close, never rebalanced, no costs
    bh = 0.0
    for a in bt.LIVE:
        c = bars[a]["daily"]["close"].reindex(labels)
        bh = bh + alloc[a] * c.to_numpy() / c.iloc[0]
    out["buy_hold"] = [round(1000.0 * float(v), 2) for v in bh]

    for a in bt.LIVE:
        c = bars[a]["daily"]["close"]
        t = sig[a]["targets"].reindex(labels)
        w = res.weights[a].reindex(idx).fillna(0.0)
        A = {
            "close": [sig4(v) for v in c.reindex(labels)],
            "weight": [round(float(v), 4) for v in w],          # share of equity actually held
            "n_long": [int(v) for v in t["n_long"].fillna(0)],
            "sigma": [sig4(v) for v in t["sigma"]],
            "sub": {}, "trades": [],
        }
        for n, sm in sig[a]["submodels"].items():
            hi, _lo = bt.donchian.rolling_hi_lo(c, n)
            hi = pd.Series(hi, index=c.index).reindex(labels)
            s = sm.reindex(labels)
            A["sub"][str(n)] = {"hi": [sig4(v) for v in hi], "stop": [sig4(v) for v in s["stop"]]}
            # sub-model round trips inside the window (entry may be a carried-in position)
            long_ = s["long"].fillna(False).to_numpy()
            stop = s["stop"].to_numpy()
            px = c.reindex(labels).to_numpy()
            i = 0
            while i < len(long_):
                if long_[i] and (i == 0 or not long_[i - 1]):
                    e = i
                    j = i + 1
                    while j < len(long_) and long_[j]:
                        j += 1
                    risk = px[e] - stop[e]
                    closed = j < len(long_)
                    xp = px[j] if closed else px[-1]
                    A["trades"].append({
                        "n": n, "e": e, "x": j if closed else len(long_) - 1, "open": not closed,
                        "carried": e == 0, "ep": sig4(px[e]), "xp": sig4(xp), "stop0": sig4(stop[e]),
                        "ret": round(float(xp / px[e] - 1), 4),
                        "R": round(float((xp - px[e]) / risk), 2) if risk > 0 else None,
                    })
                    i = j
                else:
                    i += 1
        A["trades"].sort(key=lambda r: (r["e"], r["n"]))
        out["assets"][a] = A

    pos = {d: k for k, d in enumerate(idx)}
    for r in res.fills.itertuples():
        k = pos.get(r.time)
        if k is None:
            continue
        out["fills"].append({"i": k, "a": r.asset, "usd": round(float(r.notional), 2),
                             "px": sig4(r.fill_price), "fee": round(float(r.cost), 2)})

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, separators=(",", ":")))
    n_tr = sum(len(v["trades"]) for v in out["assets"].values())
    print(f"{OUT}: {OUT.stat().st_size/1e3:.0f} KB, {len(idx)} days, {len(out['fills'])} fills, "
          f"{n_tr} sub-model trades, final equity {out['equity'][-1]:.0f}, "
          f"buy&hold {out['buy_hold'][-1]:.0f}")


if __name__ == "__main__":
    main()
