"""Mechanical replacement of the provisional half-spread (PREREGISTRATION §5, DECISIONS D-018).

    python -m research.measured_cost          # refuses until the data condition is met

Rule (fixed before the data existed):
- Eligible only when the spread log spans >= 7 days AND every one of the 168 UTC hour x weekday
  cells has data for the asset (so no hour of the week is missing from the median).
- Half-spread per asset = median of spread_bps over ALL snapshots / 2.
- Base per-side cost per asset = 0.25% taker + half-spread + 0.05% slippage buffer.
- The engine applies one per-side cost to the whole portfolio: use the LARGER of BTC/USD and
  ETH/USD (conservative).
Writes research/output/measured_cost.json. Re-running the backtest with it is a separate, logged step.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pandas as pd

DB = Path("state/spreads.sqlite")
OUT = Path("research/output/measured_cost.json")
TAKER, SLIPPAGE = 0.0025, 0.0005
MIN_DAYS = 7.0
ASSETS = ("BTC/USD", "ETH/USD")


def measure(df: pd.DataFrame) -> dict:
    """df: ts (unix seconds), symbol, spread_bps."""
    t = pd.to_datetime(df["ts"], unit="s", utc=True)
    df = df.assign(cell=t.dt.dayofweek * 24 + t.dt.hour)
    span = (df.ts.max() - df.ts.min()) / 86400 if len(df) else 0.0
    out = {"span_days": float(span), "assets": {}}
    for a in ASSETS:
        g = df[df.symbol == a]
        cells = int(g.cell.nunique())
        half = float(g.spread_bps.median()) / 2 / 1e4 if len(g) else float("nan")
        out["assets"][a] = {"snapshots": int(len(g)), "cells_covered": cells,
                            "half_spread": half, "base_per_side": TAKER + half + SLIPPAGE}
    out["eligible"] = bool(span >= MIN_DAYS and all(v["cells_covered"] == 168 for v in out["assets"].values()))
    out["portfolio_base_per_side"] = max(v["base_per_side"] for v in out["assets"].values())
    return out


def main() -> None:
    df = pd.read_sql("SELECT ts, symbol, spread_bps FROM book_snapshots", sqlite3.connect(DB))
    m = measure(df)
    print(json.dumps(m, indent=2))
    if not m["eligible"]:
        sys.exit(f"not eligible yet: need >= {MIN_DAYS:.0f} days and all 168 hour x weekday cells per asset; "
                 "the provisional 0.10% half-spread stays")
    OUT.write_text(json.dumps(m, indent=2))
    print(f"wrote {OUT}: portfolio base per side {m['portfolio_base_per_side']:.4%} (provisional was 0.4000%)")


if __name__ == "__main__":
    main()
