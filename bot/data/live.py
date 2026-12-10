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


def alpaca_hour_close(symbol: str, hour_start: pd.Timestamp) -> float | None:
    """Close of Alpaca's own 1h bar starting at `hour_start` (keyless data API), or None if
    Alpaca has no bar for that hour. An independent second source for the bar we trade on."""
    df = h.fetch_alpaca_hourly(symbol, hour_start, hour_start + pd.Timedelta(hours=1))
    df = df[df.index == hour_start]
    return float(df["close"].iloc[0]) if len(df) else None


def clock_skew_seconds(timeout: float = 10.0) -> float:
    """Exchange server time minus local time, in seconds, using Coinbase's public /time endpoint.
    The local reading is taken at the middle of the request to cancel out network latency."""
    import time

    import requests
    t0 = time.time()
    r = requests.get("https://api.exchange.coinbase.com/time", timeout=timeout)
    t1 = time.time()
    r.raise_for_status()
    return float(r.json()["epoch"]) - (t0 + t1) / 2


def keyless_quote(symbol: str):
    """Latest Alpaca quote via the public market-data endpoint (no API key), for dry runs and
    simulated books when no keys are configured."""
    import requests
    from bot.broker.base import Quote
    r = requests.get("https://data.alpaca.markets/v1beta3/crypto/us/latest/quotes",
                     params={"symbols": symbol}, timeout=15)
    r.raise_for_status()
    q = r.json()["quotes"][symbol]
    import pandas as pd
    return Quote(bid=float(q["bp"]), ask=float(q["ap"]), ts=pd.Timestamp(q["t"]).floor("us").to_pydatetime())  # floor: no ns warning
