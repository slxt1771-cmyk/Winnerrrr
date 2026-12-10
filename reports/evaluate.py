"""Phase 5 evaluation, mechanically, exactly as pre-registered (PREREGISTRATION.md §8).

    python -m reports.evaluate --book daily

Gives NO verdict until BOTH 6 months have passed since the first equity snapshot AND 20 sub-model
round trips have closed ("whichever is later"). Then it applies the three stop rules and prints
CONTINUE or STOP, with every number it used. It reuses the weekly report's metric code, so the
two can never disagree. If D-017 is decided (e.g. criterion 1 moved to 12 months), that change
is a prereg v1.x entry and gets coded here as such; until then this is v1.0.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from reports.make_report import BASE_ROUND_TRIP, cost_per_round_trip, daily_sharpe, stop_dd_level, twr_index

MIN_DAYS = 182.5         # 6 months
MIN_CLOSED = 20          # sub-model round trips
FLAT_COIN = 1e-6         # asset position below this (coin) counts as flat


def asset_round_trips(fills: pd.DataFrame) -> dict[str, int]:
    """Asset-level round trips (0 -> >0 -> 0), reported alongside per prereg §8."""
    out: dict[str, int] = {}
    for sym, g in fills.sort_values("id").groupby("symbol"):
        pos, n = 0.0, 0
        for side, qty, fee, fee_asset in zip(g.side, g.qty, g.fee_est, g.fee_asset, strict=True):
            was_long = pos > FLAT_COIN
            fee_coin = (fee or 0.0) if fee_asset and fee_asset != "USD" else 0.0
            pos += (qty - fee_coin) if side == "buy" else -qty
            if was_long and pos <= FLAT_COIN:
                n += 1
        out[sym] = n
    return out


def evaluate(db: Path, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    con = sqlite3.connect(db)
    eq = pd.read_sql("SELECT * FROM equity", con)
    fills = pd.read_sql("SELECT * FROM fills", con)
    try:
        flows = pd.read_sql("SELECT * FROM cashflows", con)
    except Exception:
        flows = pd.DataFrame(columns=["ts", "amount"])
    try:
        closed = con.execute("SELECT COUNT(*) FROM submodel_events WHERE event = 'exit'").fetchone()[0]
    except sqlite3.OperationalError:
        closed = 0
    con.close()
    if eq.empty:
        return {"verdict": "NOT_YET", "reason": "no equity snapshots"}
    eq["ts"] = pd.to_datetime(eq["ts"], utc=True, format="ISO8601")
    e = twr_index(eq, flows)
    days = (e.index[-1] - e.index[0]).total_seconds() / 86400
    res = {"elapsed_days": round(days, 1), "closed_submodel_trades": int(closed),
           "asset_round_trips": asset_round_trips(fills) if not fills.empty else {},
           "prereg": "v1.0 §8 (D-017 still open)"}
    if days < MIN_DAYS or closed < MIN_CLOSED:
        res.update(verdict="NOT_YET", reason=f"needs >= {MIN_DAYS:.0f} days AND >= {MIN_CLOSED} closed sub-model "
                                             f"trades; have {days:.0f} days and {closed}")
        return res
    sharpe = daily_sharpe(e)
    mdd = float((e / e.cummax() - 1).min())
    window, dd_stop = stop_dd_level(days) or (None, None)
    rt = cost_per_round_trip(fills)
    stops = []
    if not sharpe >= 0:                                   # NaN (no variance) also fails: conservative
        stops.append(f"1. net Sharpe {sharpe:.2f} < 0")
    if dd_stop is None:
        stops.append("2. dd_windows.json missing: cannot evaluate drawdown, treat as STOP until fixed")
    elif mdd < dd_stop:
        stops.append(f"2. max drawdown {mdd:.1%} beyond 1.5x backtest worst for {window} days ({dd_stop:.1%})")
    if rt is not None and rt > 2 * BASE_ROUND_TRIP:
        stops.append(f"3. cost per round trip {rt:.2%} > {2 * BASE_ROUND_TRIP:.2%}")
    res.update(net_sharpe=round(sharpe, 3), max_drawdown=round(mdd, 4), dd_stop_level=dd_stop, dd_window_days=window,
               cost_per_round_trip=None if rt is None else round(rt, 5), cost_stop_level=2 * BASE_ROUND_TRIP,
               stop_reasons=stops, verdict="STOP" if stops else "CONTINUE")
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", default="daily")
    ap.add_argument("--state-dir", default="state")
    args = ap.parse_args()
    db = Path(args.state_dir) / f"{args.book}.sqlite"
    if not db.exists():
        raise SystemExit(f"no state database at {db}")
    res = evaluate(db)
    print(json.dumps(res, indent=2, default=str))
    print(f"\nVerdict: {res['verdict']}")


if __name__ == "__main__":
    main()
