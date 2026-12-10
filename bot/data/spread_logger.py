"""Spread + order-book depth logger (CLAUDE.md §7). Runs forever; one snapshot per minute.

For BTC/USD, ETH/USD and SOL/USD it records into SQLite:
  - best bid/ask, mid, spread (bps)
  - resting depth (USD) within 10/25/50 bps of mid on each side
  - the cost of a market order of $100 ... $50k, found by walking the actual book:
    slippage in bps vs mid (this includes the half-spread). This is what the backtest's
    volume-aware fill model uses.
  - the top 25 levels each side (raw JSON), so other models can be fitted later

Alpaca's historical crypto data needs no API key. Usage:
    python -m bot.data.spread_logger            # forever
    python -m bot.data.spread_logger --once     # single snapshot (testing)
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import sqlite3
import time
from pathlib import Path

import requests

URL = "https://data.alpaca.markets/v1beta3/crypto/us/latest/orderbooks"
SYMBOLS = ["BTC/USD", "ETH/USD", "SOL/USD"]
SIZES_USD = [100, 500, 1000, 2000, 5000, 10000, 50000]
DEPTH_BPS = [10, 25, 50]
RAW_LEVELS = 25
DB = Path("state/spreads.sqlite")
log = logging.getLogger("spread_logger")


# --------------------------------------------------------------------------- pure helpers

def walk_book(levels: list[tuple[float, float]], notional: float, mid: float) -> float:
    """Average fill price slippage (bps vs mid, positive = worse) for a market order of
    `notional` USD consuming `levels` [(price, size)] best-first. NaN if the book is too thin."""
    remaining, cost_qty, spent = notional, 0.0, 0.0
    for p, s in levels:
        take = min(remaining, p * s)
        spent += take
        cost_qty += take / p
        remaining -= take
        if remaining <= 1e-9:
            vwap = spent / cost_qty
            return abs(vwap / mid - 1) * 1e4
    return math.nan


def depth_within(levels: list[tuple[float, float]], mid: float, bps: float, side: str) -> float:
    lim = mid * (1 - bps / 1e4) if side == "bid" else mid * (1 + bps / 1e4)
    ok = (lambda p: p >= lim) if side == "bid" else (lambda p: p <= lim)
    return sum(p * s for p, s in levels if ok(p))


def snapshot_row(symbol: str, book: dict, now_utc: float) -> dict:
    bids = sorted(((x["p"], x["s"]) for x in book["b"]), key=lambda x: -x[0])
    asks = sorted(((x["p"], x["s"]) for x in book["a"]), key=lambda x: x[0])
    bb, ba = bids[0][0], asks[0][0]
    mid = (bb + ba) / 2
    row = {
        "ts": now_utc, "book_ts": book["t"], "symbol": symbol,
        "bid": bb, "ask": ba, "mid": mid, "spread_bps": (ba - bb) / mid * 1e4,
        "n_bid_levels": len(bids), "n_ask_levels": len(asks),
    }
    for b in DEPTH_BPS:
        row[f"bid_depth_{b}"] = depth_within(bids, mid, b, "bid")
        row[f"ask_depth_{b}"] = depth_within(asks, mid, b, "ask")
    for n in SIZES_USD:
        row[f"buy_slip_{n}"] = walk_book(asks, n, mid)   # buy consumes asks
        row[f"sell_slip_{n}"] = walk_book(bids, n, mid)
    row["raw"] = json.dumps({"b": bids[:RAW_LEVELS], "a": asks[:RAW_LEVELS]})
    return row


# --------------------------------------------------------------------------- I/O

def _connect(db: Path) -> sqlite3.Connection:
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db, timeout=30)
    con.execute("PRAGMA journal_mode=WAL")   # heatmap/measured-cost reads never block logging
    cols = ["ts REAL", "book_ts TEXT", "symbol TEXT", "bid REAL", "ask REAL", "mid REAL", "spread_bps REAL",
            "n_bid_levels INT", "n_ask_levels INT"]
    cols += [f"{s}_depth_{b} REAL" for b in DEPTH_BPS for s in ("bid", "ask")]
    cols += [f"{s}_slip_{n} REAL" for n in SIZES_USD for s in ("buy", "sell")]
    cols += ["raw TEXT"]
    con.execute(f"CREATE TABLE IF NOT EXISTS book_snapshots ({', '.join(cols)})")
    con.execute("CREATE INDEX IF NOT EXISTS ix_sym_ts ON book_snapshots(symbol, ts)")
    return con


def take_snapshot(con: sqlite3.Connection) -> int:
    r = requests.get(URL, params={"symbols": ",".join(SYMBOLS)}, timeout=20)
    r.raise_for_status()
    books = r.json()["orderbooks"]
    now = time.time()
    n = 0
    for sym in SYMBOLS:
        b = books.get(sym)
        if not b or not b.get("b") or not b.get("a"):
            log.warning("empty book for %s", sym)
            continue
        row = snapshot_row(sym, b, now)
        con.execute(f"INSERT INTO book_snapshots ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                    list(row.values()))
        n += 1
    con.commit()
    return n


FAIL_ALERT_AFTER = 15  # consecutive failed minutes before the phone hears about it


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--interval", type=float, default=60.0)
    args = ap.parse_args()
    from bot.envfile import load_env
    load_env()   # alert settings for manual runs (systemd sets them via EnvironmentFile=)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    con = _connect(Path(args.db))
    from bot.monitor.alerts import Alerter
    # Its own dead-man check, never HEARTBEAT_URL: if both processes pinged one check, a live
    # logger would hide a dead trading runner.
    alert = Alerter("spreads", heartbeat_url=os.environ.get("SPREADS_HEARTBEAT_URL", ""),
                    heartbeat_file=Path(args.db).with_name("heartbeat_spreads"))
    failing = 0
    while True:
        try:
            n = take_snapshot(con)
            log.info("logged %d books", n)
            alert.beat_if_due()          # only after a successful snapshot
            if failing >= FAIL_ALERT_AFTER:
                alert("info", f"spread logger recovered after {failing} failed minutes")
            failing = 0
        except Exception as e:  # never die: log and retry next minute
            failing += 1
            log.error("snapshot failed: %s", e)
            if failing == FAIL_ALERT_AFTER:  # once per outage, not every minute
                alert("warning", f"spread logger failing for {failing} minutes: {e!r}")
        if args.once:
            break
        time.sleep(args.interval - (time.time() % args.interval))  # align to the minute


if __name__ == "__main__":
    main()
