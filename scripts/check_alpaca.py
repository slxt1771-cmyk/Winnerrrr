"""Phase 0 exit check + CLAUDE.md §11 verification. Run once with paper keys in .env:

    python -m scripts.check_alpaca

Checks: account connects, crypto trading enabled (Colorado), asset rules (minimum order size,
quantity/price increments) for BTC/ETH/SOL, live quotes, and paper fees from a tiny test
round trip ONLY if --test-order is passed (it buys ~$10 of BTC on PAPER and sells it).
Writes research/output/alpaca_check.json; paste the results into DECISIONS.md.
"""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

from bot.envfile import load_env

REQUIRED = ("BTC/USD", "ETH/USD")   # live universe; SOL is paper-only shadow (sim book)
PLANNED_MAX_CAPITAL = 2000.0         # CLAUDE.md: live starts at $500-$2,000


def run_checks(b, test_order: bool = False, sleep=time.sleep) -> dict:
    """Every check records its result or its error; nothing aborts the run, so one bad call
    still leaves a full report. out["verdict"] is PASS only if crypto is enabled and both live
    assets are tradable with readable rules and quotes."""
    out: dict = {"problems": [], "warnings": []}
    acct = b.trading.get_account()
    out["account"] = {"status": str(acct.status) if hasattr(acct, "status") else None,
                      "crypto_status": str(getattr(acct, "crypto_status", None)),
                      "equity": getattr(acct, "equity", None), "cash": getattr(acct, "cash", None),
                      "currency": getattr(acct, "currency", None)}
    out["crypto_enabled"] = b.get_account().crypto_enabled
    try:
        eq = float(getattr(acct, "equity", 0) or 0)
        if eq > 5 * PLANNED_MAX_CAPITAL:
            out["warnings"].append(
                f"paper equity ${eq:,.0f} is far above the planned live capital: orders would be ~{eq / 1000:.0f}x "
                "the live size, hiding minimum-order skips and small-order fills. Reset the paper account "
                "to ~$1,000 in the Alpaca dashboard before the paper book starts")
    except (TypeError, ValueError):
        pass
    if not out["crypto_enabled"]:
        out["problems"].append("crypto trading is not ACTIVE for this account")
    out["assets"] = {}
    for s in ("BTC/USD", "ETH/USD", "SOL/USD"):
        try:
            a = b.get_asset(s)
            q = b.get_quote(s)
            out["assets"][s] = {"tradable": a.tradable, "fractionable": getattr(a, "fractionable", None),
                                "min_order_size": a.min_order_size, "min_trade_increment": a.min_trade_increment,
                                "price_increment": a.price_increment,
                                "min_order_usd_at_mid": float(a.min_order_size or 0) * q.mid,
                                "quote": {"bid": q.bid, "ask": q.ask, "spread_bps": round(q.spread_bps, 2),
                                          "age_s": round(time.time() - q.ts.timestamp(), 1)}}
            if s in REQUIRED and not a.tradable:
                out["problems"].append(f"{s} is not tradable")
        except Exception as e:
            out["assets"][s] = {"error": repr(e)}
            (out["problems"] if s in REQUIRED else out["warnings"]).append(f"{s}: {e!r}")
    # The bot treats the whole account as its own: anything already here gets adopted into the
    # ledger at the first cycle and then traded toward the strategy's target (often 0 = sold).
    try:
        out["existing_positions"] = b.get_positions()
        if out["existing_positions"]:
            out["warnings"].append(f"account already holds {out['existing_positions']}: the bot will "
                                   "trade these toward its targets; use a fresh paper account")
    except Exception as e:
        out["warnings"].append(f"positions: {e!r}")
    # Kill switches and sizing use TOTAL account equity: stocks in the same account would move
    # it, so a bad stock day could trip the crypto bot's 5% daily-loss switch.
    try:
        other = [p.symbol for p in b.trading.get_all_positions()
                 if not str(getattr(p, "asset_class", "")).lower().endswith("crypto")]
        if other:
            out["warnings"].append(f"non-crypto positions {other}: equity-based kill switches and sizing "
                                   "would include them; use an account that holds nothing else")
    except Exception as e:
        out["warnings"].append(f"all positions: {e!r}")
    try:
        open_orders = b.trading.get_orders()
        out["open_orders"] = len(open_orders)
        if open_orders:
            out["warnings"].append(f"{len(open_orders)} open order(s) in the account: cancel them first")
    except Exception as e:
        out["warnings"].append(f"open orders: {e!r}")
    if test_order and not out["problems"]:
        out["test_buy"] = _test_round_trip(b, sleep)
    out["verdict"] = "PASS" if not out["problems"] else "FAIL"
    return out


def _test_round_trip(b, sleep) -> dict:
    """~$10 BTC buy then sell on PAPER, to see how fees show up (coin vs USD)."""
    before = b.get_positions().get("BTC/USD", 0.0)
    q = b.get_quote("BTC/USD")
    qty = round(10 / q.mid, 6)
    oid = b.submit_market("BTC/USD", "buy", qty, f"check-{int(time.time())}")
    st = b.get_order(oid)
    for _ in range(30):                     # wait for a final status, not a fixed 3 s
        if st.is_terminal:
            break
        sleep(1)
        st = b.get_order(oid)
    got = b.get_positions().get("BTC/USD", 0.0) - before
    res = {"ordered_qty": qty, "status": st.status, "filled_qty": st.filled_qty, "fill_price": st.filled_avg_price,
           "position_change": got,
           "implied_fee_in_coin_pct": round((1 - got / st.filled_qty) * 100, 4) if st.filled_qty else None}
    if got > 0:
        b.submit_market("BTC/USD", "sell", got, f"check-sell-{int(time.time())}")
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test-order", action="store_true", help="paper round trip of ~$10 BTC to observe fees")
    args = ap.parse_args()
    load_env()
    if os.environ.get("ALPACA_PAPER", "true").lower() == "false":
        raise SystemExit("Refusing to run: ALPACA_PAPER=false. This check is paper-only.")
    from bot.broker.alpaca import AlpacaBroker
    out = run_checks(AlpacaBroker(paper=True), test_order=args.test_order)
    Path("research/output").mkdir(parents=True, exist_ok=True)
    Path("research/output/alpaca_check.json").write_text(json.dumps(out, indent=2, default=str))
    print(json.dumps(out, indent=2, default=str))
    for w in out["warnings"]:
        print("WARNING:", w)
    for p in out["problems"]:
        print("PROBLEM:", p)
    print("\nPhase 0 exit check:", out["verdict"])


if __name__ == "__main__":
    main()
