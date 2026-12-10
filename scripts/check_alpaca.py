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


def load_env(path=".env") -> None:
    p = Path(path)
    if p.exists():
        for line in p.read_text().splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test-order", action="store_true", help="paper round trip of ~$10 BTC to observe fees")
    args = ap.parse_args()
    load_env()
    if os.environ.get("ALPACA_PAPER", "true").lower() == "false":
        raise SystemExit("Refusing to run: ALPACA_PAPER=false. This check is paper-only.")
    from bot.broker.alpaca import AlpacaBroker
    b = AlpacaBroker(paper=True)
    out = {}
    acct = b.trading.get_account()
    out["account"] = {"status": str(acct.status), "crypto_status": str(getattr(acct, "crypto_status", None)),
                      "equity": acct.equity, "cash": acct.cash, "currency": acct.currency}
    out["crypto_enabled"] = b.get_account().crypto_enabled
    out["assets"] = {}
    for s in ("BTC/USD", "ETH/USD", "SOL/USD"):
        a = b.trading.get_asset(s)
        q = b.get_quote(s)
        out["assets"][s] = {"tradable": a.tradable, "fractionable": getattr(a, "fractionable", None),
                            "min_order_size": a.min_order_size, "min_trade_increment": a.min_trade_increment,
                            "price_increment": a.price_increment,
                            "min_order_usd_at_mid": float(a.min_order_size or 0) * q.mid,
                            "quote": {"bid": q.bid, "ask": q.ask, "spread_bps": round(q.spread_bps, 2),
                                      "age_s": round(time.time() - q.ts.timestamp(), 1)}}
    if args.test_order:
        q = b.get_quote("BTC/USD")
        qty = round(10 / q.mid, 6)
        oid = b.submit_market("BTC/USD", "buy", qty, f"check-{int(time.time())}")
        time.sleep(3)
        st = b.get_order(oid)
        pos = b.get_positions().get("BTC/USD", 0.0)
        out["test_buy"] = {"ordered_qty": qty, "filled_qty": st.filled_qty, "fill_price": st.filled_avg_price,
                           "position_after": pos,
                           "implied_fee_in_coin_pct": round((1 - pos / st.filled_qty) * 100, 4) if st.filled_qty else None}
        if pos > 0:
            b.submit_market("BTC/USD", "sell", pos, f"check-sell-{int(time.time())}")
    Path("research/output").mkdir(parents=True, exist_ok=True)
    Path("research/output/alpaca_check.json").write_text(json.dumps(out, indent=2, default=str))
    print(json.dumps(out, indent=2, default=str))
    print("\nPhase 0 exit check:", "PASS" if out["crypto_enabled"] else "FAIL (crypto not enabled for this account)")


if __name__ == "__main__":
    main()
