"""Form 8949-style export of realized gains from a book's trade log (CLAUDE.md §10).

Usage: python -m reports.tax_export --book daily --year 2027 [--state-dir state]
Writes state/tax_<book>_<year>.csv: one row per (sale, matched purchase lot).

What this is FOR: reconciling your own records against Alpaca's 1099-DA. It is not tax advice,
and the 1099-DA is the authoritative broker record. Known approximations:
- Lot matching is FIFO per asset (the usual broker default when no other method is elected).
- Fees come from the bot's fill log (`fee_est`, computed from the fee schedule). Actual fees
  are synced separately from Alpaca's CFEE activities (DECISIONS D-015); check for differences.
- Alpaca takes the fee on a BUY in the coin: you pay USD for `qty` coins but receive
  `qty - fee`. Cost basis = full USD paid, spread over the coins actually received.
  On a SELL the fee is in USD and reduces proceeds.
- Timestamps are UTC. Holding period > 1 year = long term.
"""
from __future__ import annotations

import argparse
import csv
import sqlite3
from collections import deque
from datetime import datetime
from pathlib import Path

COLUMNS = ["description", "date_acquired", "date_sold", "proceeds_usd", "cost_basis_usd",
           "gain_usd", "term", "sell_fill_id", "buy_fill_id"]
EPS = 1e-12


def realized_lots(fills: list[dict]) -> list[dict]:
    """fills: rows from the `fills` table, any order (sorted by ts, id here)."""
    lots: dict[str, deque] = {}
    rows: list[dict] = []
    for f in sorted(fills, key=lambda x: (x["ts"], x.get("id") or 0)):
        sym, qty, px = f["symbol"], float(f["qty"]), float(f["fill_price"])
        fee, fee_usd = float(f.get("fee_est") or 0.0), f.get("fee_asset") == "USD"
        coin = sym.split("/")[0]
        q = lots.setdefault(sym, deque())
        if f["side"] == "buy":
            received = qty if fee_usd else qty - fee
            basis = qty * px + (fee if fee_usd else 0.0)
            if received > EPS:
                q.append({"ts": f["ts"], "qty": received, "basis": basis, "id": f.get("id")})
            continue
        proceeds = qty * px - (fee if fee_usd else fee * px)
        left = qty
        while left > EPS:
            if not q:  # selling more than the log shows was bought: flag, never invent a basis
                rows.append(_row(coin, left, None, f, proceeds * left / qty, None, None))
                break
            lot = q[0]
            take = min(left, lot["qty"])
            basis = lot["basis"] * take / lot["qty"]
            rows.append(_row(coin, take, lot["ts"], f, proceeds * take / qty, basis, lot["id"]))
            lot["basis"] -= basis
            lot["qty"] -= take
            left -= take
            if lot["qty"] <= EPS:
                q.popleft()
    return rows


def _row(coin, qty, acquired, sell, proceeds, basis, buy_id) -> dict:
    sold = datetime.fromisoformat(sell["ts"])
    term = ""
    if acquired is not None:
        acq = datetime.fromisoformat(acquired)
        # "more than one year": held past the same calendar date next year
        try:
            anniversary = acq.replace(year=acq.year + 1)
        except ValueError:          # Feb 29 purchase
            anniversary = acq.replace(year=acq.year + 1, day=28)
        term = "long" if sold.date() > anniversary.date() else "short"
    return {"description": f"{qty:.8f} {coin}",
            "date_acquired": acquired[:10] if acquired else "UNMATCHED",
            "date_sold": sell["ts"][:10],
            "proceeds_usd": round(proceeds, 2),
            "cost_basis_usd": round(basis, 2) if basis is not None else "",
            "gain_usd": round(proceeds - basis, 2) if basis is not None else "",
            "term": term, "sell_fill_id": sell.get("id"), "buy_fill_id": buy_id}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", default="daily")
    ap.add_argument("--year", type=int, required=True)
    ap.add_argument("--state-dir", default="state")
    args = ap.parse_args()
    db = Path(args.state_dir) / f"{args.book}.sqlite"
    if not db.exists():
        raise SystemExit(f"no state database at {db}")
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    fills = [dict(r) for r in con.execute("SELECT * FROM fills")]
    rows = [r for r in realized_lots(fills) if r["date_sold"].startswith(str(args.year))]
    out = Path(args.state_dir) / f"tax_{args.book}_{args.year}.csv"
    with out.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    g = [r["gain_usd"] for r in rows if r["gain_usd"] != ""]
    print(f"{len(rows)} lot rows -> {out}; net realized gain ${sum(g):,.2f}"
          + ("; WARNING: unmatched sells present" if any(r["date_acquired"] == "UNMATCHED" for r in rows) else ""))


if __name__ == "__main__":
    main()
