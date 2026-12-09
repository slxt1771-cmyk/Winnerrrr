"""Volume-aware backtest: fills that respect real liquidity, at several account sizes.

Two pieces of evidence, each doing the job it can actually do:

1. **Price impact from Alpaca's own order book.** The spread logger walks the real book for
   market orders of $100 ... $50k. We take a conservative quantile (default p75) per asset
   and side, interpolate in log-size, and extrapolate beyond $50k with a square-root law.
   This replaces the flat "half-spread + 5 bps" of the pre-registered model.

2. **Participation cap from overall market volume.** Alpaca's own trade prints are tiny,
   because its market makers hedge on bigger venues, so they badly understate the liquidity
   behind Alpaca's quotes. The cap therefore uses Coinbase's traded USD volume in the
   execution window (the hour right after each bar close, when the live bot trades). A fill
   may take at most `max_participation` of it; the rest carries to the next bar.

Diagnostic only: this changes the COST model, not the strategy rules, so it adds no variant
to the DSR count. It is reported next to the pre-registered model and never replaces it.

Usage: python -m research.liquidity [--quantile 0.75] [--participation 0.01]
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

from bot.data import historical as h
from bot.data.spread_logger import SIZES_USD
from bot.strategy.signals import BAR_LEN, StrategyParams
from research import backtest as bt
from research import metrics

DB = Path("state/spreads.sqlite")
EQUITY_LEVELS = [1_000, 10_000, 100_000, 1_000_000, 10_000_000]


class SlippageCurve:
    """notional USD -> slippage (fraction of notional) for one asset/side, from logged books."""

    def __init__(self, sizes: list[float], bps: list[float]):
        ok = [(s, b) for s, b in zip(sizes, bps) if b is not None and math.isfinite(b)]
        if not ok:
            raise ValueError("no finite slippage points")
        self.sizes = np.array([s for s, _ in ok], float)
        self.bps = np.maximum.accumulate(np.array([b for _, b in ok], float))  # never cheaper when larger

    def __call__(self, notional: float) -> float:
        if notional <= 0:
            return 0.0
        if notional <= self.sizes[0]:
            b = self.bps[0]
        elif notional <= self.sizes[-1]:
            b = float(np.interp(math.log(notional), np.log(self.sizes), self.bps))
        else:  # beyond the deepest logged size: square-root impact law
            b = self.bps[-1] * math.sqrt(notional / self.sizes[-1])
        return b / 1e4


def load_curves(db: Path = DB, quantile: float = 0.75, stress: float = 1.0) -> tuple[dict, dict]:
    """{(symbol, side): SlippageCurve} plus coverage stats. A NaN in the log means the book was
    too thin for that size; we treat it as the worst observed value at the largest finite size."""
    con = sqlite3.connect(db)
    df = pd.read_sql("SELECT * FROM book_snapshots", con)
    curves, stats = {}, {}
    for sym, g in df.groupby("symbol"):
        stats[sym] = {"snapshots": len(g),
                      "hours_covered": round((g.ts.max() - g.ts.min()) / 3600, 2),
                      "median_spread_bps": round(float(g.spread_bps.median()), 2)}
        for side in ("buy", "sell"):
            pts = [float(g[f"{side}_slip_{n}"].quantile(quantile)) for n in SIZES_USD]
            stats[sym][f"{side}_p{int(quantile * 100)}_bps"] = dict(zip(map(str, SIZES_USD), [round(x, 2) for x in pts]))
            curves[(sym, side)] = SlippageCurve(SIZES_USD, [p * stress for p in pts])
    return curves, stats


def exec_window_volume(variant: str, assets: list[str], include_holdout: bool = False) -> pd.DataFrame:
    """USD volume traded on Coinbase in the hour starting at each bar's close, indexed by bar label."""
    out = {}
    for a in assets:
        hr = h.load_hourly(h.cache_path(bt.DATA, "coinbase", a))
        if not include_holdout:
            hr = hr[hr.index < bt.HOLDOUT_START]
        usd = hr["volume"] * hr["close"]
        bars = h.aggregate(h.fill_hourly_gaps(hr), "1D" if variant == "daily" else "4h")
        out[a] = pd.Series(usd.reindex(bars.index + BAR_LEN[variant]).to_numpy(), index=bars.index)
    return pd.DataFrame(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quantile", type=float, default=0.75)
    ap.add_argument("--participation", type=float, default=0.01)
    ap.add_argument("--variant", default="daily", choices=["daily", "4h"])
    args = ap.parse_args()

    curves, book_stats = load_curves(quantile=args.quantile)
    curves2, _ = load_curves(quantile=args.quantile, stress=2.0)
    bars = bt.load_bars(include_holdout=False)
    start = bt.evaluation_start(bars, bt.LIVE)
    sig = bt.build_signals(bars, bt.LIVE, StrategyParams(variant=args.variant))
    closes, targets, changed = bt.frames(bars, sig, bt.LIVE, args.variant)
    vol = exec_window_volume(args.variant, bt.LIVE)
    alloc = {"BTC/USD": 0.5, "ETH/USD": 0.5}

    def run(eq0, slip, part, cost=bt.TAKER_FEE):
        return __import__("research.engine", fromlist=["simulate"]).simulate(
            closes, targets, changed, alloc, cost, BAR_LEN[args.variant],
            start=bt.variant_start_label(args.variant, start), equity0=eq0, min_notional=1.0,
            slippage_fn=slip, exec_volume_usd=vol if part else None, max_participation=part)

    def summary(res):
        eq = metrics.daily_equity(res.equity)
        out = {}
        for w in ("walk_forward", "pre_holdout"):
            s, e = bt.WINDOWS[w]
            m = metrics.summarize(metrics.window(eq, s, e), fills=res.fills)
            out[w] = {k: m[k] for k in ("cagr", "sharpe", "max_dd", "fee_drag_pct_of_gross", "turnover_per_yr")}
        f = res.fills
        out["avg_cost_bps_per_fill"] = float((f["cost"] / f["notional"].abs()).mean() * 1e4) if len(f) else None
        out["median_fill_usd"] = float(f["notional"].abs().median()) if len(f) else None
        out["capped_fills"] = res.capped_fills
        out["total_fills"] = len(f)
        out["max_participation_seen"] = res.max_participation_seen
        return out

    slip = lambda a, side, n: curves[(a, side)](n)
    slip2 = lambda a, side, n: curves2[(a, side)](n)
    results = {"book_stats": book_stats, "participation_cap": args.participation,
               "quantile": args.quantile, "variant": args.variant, "by_equity": {}}
    pre = bt.run_book(bars, sig, bt.LIVE, alloc, args.variant, start, bt.COSTS["1x"], 1.0, 1000.0)
    results["prereg_flat_1x_reference"] = summary(pre)
    for eq0 in EQUITY_LEVELS:
        results["by_equity"][str(eq0)] = {
            "book_slippage": summary(run(eq0, slip, args.participation)),
            "book_slippage_2x_stress": summary(run(eq0, slip2, args.participation)),
        }
    path = bt.OUT / f"liquidity_{args.variant}.json"
    path.write_text(json.dumps(results, indent=2, default=bt._json_default))
    print(json.dumps(results, indent=1, default=bt._json_default)[:6000])
    print(f"wrote {path}")


if __name__ == "__main__":
    main()
