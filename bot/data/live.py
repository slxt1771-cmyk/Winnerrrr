"""Live bar source for signals: the SAME Coinbase hourly data the backtest used, refreshed
incrementally and aggregated by the same code (backtest/live parity). Alpaca is the
execution venue; its BTC/ETH prices match Coinbase to ~2 bps median (DECISIONS.md D-009, D-010)."""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from bot.data import historical as h


def refresh_bars(symbols: list[str], data_dir: Path | str = "data", now: pd.Timestamp | None = None) -> dict:
    """{symbol: {"daily": df, "4h": df}} with all fully closed bars up to `now`."""
    out = {}
    for s in symbols:
        hourly = h.update_cache(Path(data_dir), "coinbase", s, now=now)
        filled = h.fill_hourly_gaps(hourly)
        out[s] = {"daily": h.aggregate(filled, "1D"), "4h": h.aggregate(filled, "4h")}
    return out
