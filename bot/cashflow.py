"""Record an owner deposit or withdrawal so it is not mistaken for P&L (D-022).

Usage:
  python -m bot.cashflow --book daily --amount 500 --note "initial top-up"     # deposit
  python -m bot.cashflow --book daily --amount -200 --note "withdrawal"        # withdrawal
  python -m bot.cashflow --book daily --list

When: AFTER the transfer shows in the Alpaca account's equity, and before the next cycle if you
can. The next cycle rescales the drawdown and daily-loss baselines by the flow, and reports use
a time-weighted (flow-neutral) equity index. If a withdrawal lands and a cycle runs before you
record it, the bot may halt on drawdown: that is fail-safe. Record the flow, then clear the halt.
Rows are append-only; to correct a mistake, record an offsetting flow with a note.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from bot.state.store import Store


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", default="daily")
    ap.add_argument("--state-dir", default="state")
    ap.add_argument("--amount", type=float, help="USD; positive = deposit, negative = withdrawal")
    ap.add_argument("--note", default="")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()
    db = Path(args.state_dir) / f"{args.book}.sqlite"
    if not db.exists():
        raise SystemExit(f"no state database at {db}: has this book run yet?")
    st = Store(db)
    if args.amount is not None:
        if args.amount == 0:
            raise SystemExit("amount must be non-zero")
        fid = st.record_cashflow(args.amount, args.note)
        st.event("info", f"cash flow #{fid} recorded: {args.amount:+.2f} USD ({args.note})")
        print(f"recorded cash flow #{fid}: {args.amount:+.2f} USD; applied at the next cycle")
    applied = st.get("cashflow_applied_id", 0)
    for f in st.cashflows_after(0):
        mark = "applied" if f["id"] <= applied else "pending"
        print(f"#{f['id']} {f['ts']} {f['amount']:+.2f} {mark} {f['note']}")


if __name__ == "__main__":
    main()
