"""Median spread by hour-of-day (UTC) x weekday from the spread logger (CLAUDE.md §7).
Writes research/output/spread_heatmap_<SYMBOL>.md (and .csv). Usage: python -m reports.spread_heatmap"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

DB = Path("state/spreads.sqlite")
OUT = Path("research/output")
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def heatmap(df: pd.DataFrame, col: str = "spread_bps") -> pd.DataFrame:
    t = pd.to_datetime(df["ts"], unit="s", utc=True)
    g = df.assign(hour=t.dt.hour, dow=t.dt.dayofweek).pivot_table(index="hour", columns="dow", values=col, aggfunc="median")
    return g.reindex(index=range(24), columns=range(7)).rename(columns=dict(enumerate(DAYS)))


def main() -> None:
    df = pd.read_sql("SELECT ts, symbol, spread_bps, buy_slip_1000, sell_slip_1000 FROM book_snapshots", sqlite3.connect(DB))
    OUT.mkdir(parents=True, exist_ok=True)
    for sym, g in df.groupby("symbol"):
        hm = heatmap(g)
        name = sym.replace("/", "-")
        hm.to_csv(OUT / f"spread_heatmap_{name}.csv")
        span_h = (g.ts.max() - g.ts.min()) / 3600
        md = [f"# Median spread (bps) by UTC hour x weekday: {sym}",
              f"{len(g)} snapshots over {span_h:.1f} hours. Blank = no data yet. "
              f"Overall median {g.spread_bps.median():.2f} bps; $1k market-buy cost median {g.buy_slip_1000.median():.2f} bps.", "",
              hm.round(2).to_markdown()]
        (OUT / f"spread_heatmap_{name}.md").write_text("\n".join(md) + "\n")
        print(f"{sym}: {len(g)} snapshots, median spread {g.spread_bps.median():.2f} bps")


if __name__ == "__main__":
    main()
