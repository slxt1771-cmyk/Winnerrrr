"""Paper execution drill: one tiny BTC round trip through the REAL order path (Executor: passive
limit, re-quotes, market fallback, fill logging, fee-in-coin ledger) on the Alpaca PAPER account.

    python -m scripts.paper_drill               # ~$15, short passive window
    python -m scripts.paper_drill --usd 25 --passive-min 6

Why: the strategy can be flat for weeks (long flat spells are normal), so Phase 3 could end
without a single real order. The drill exercises that path on purpose, once, before Phase 4.

Safety: paper only; takes the runner lock (stop trendbot-runner first); refuses unless the
account holds no crypto and no open orders, so it starts at 0 and must end at 0 (the daily
book's reconciliation would otherwise halt, which is fail-safe). Everything is recorded in
state/drill.sqlite, never in a book's track record.
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import timedelta
from pathlib import Path

from bot.envfile import load_env


def drill(broker, state_dir: Path, usd: float = 15.0, passive: timedelta = timedelta(minutes=4),
          sleep=None, clock=None) -> dict:
    from bot.execution.executor import Executor
    from bot.risk.manager import RiskManager
    from bot.state.store import Store
    sym = "BTC/USD"
    if broker.get_positions():
        raise SystemExit(f"account holds {broker.get_positions()}: the drill needs a flat account")
    st = Store(state_dir / "drill.sqlite")
    risk = RiskManager(state_dir / "drill.HALT", **({"clock": clock} if clock else {}))
    if risk.halted:
        raise SystemExit(f"drill halted earlier: read and remove {risk.halt_file}")
    kw = {"max_passive": passive}
    if sleep:
        kw["sleep"] = sleep
    if clock:
        kw["clock"] = clock
    ex = Executor(broker, risk, st, **kw)
    st.set_ledger({})
    q = broker.get_quote(sym)
    out = {"symbol": sym, "usd": usd, "start_mid": q.mid}
    buy = ex.rebalance(sym, usd / q.mid, q.mid, "drill-buy", {sym: usd / max(broker.get_account().equity, 1)})
    out["buy"] = buy.__dict__
    held = broker.get_positions().get(sym, 0.0)
    out["held_after_buy"] = held
    out["expected_after_buy"] = (st.expected_positions() or {}).get(sym, 0.0)
    if held > 0:
        q = broker.get_quote(sym)
        sell = ex.rebalance(sym, -held, q.mid, "drill-sell", {sym: 0.0}, held_qty=held)
        out["sell"] = sell.__dict__
    final = broker.get_positions().get(sym, 0.0)
    rules = broker.get_asset_rules(sym)
    out["final_position"] = final
    out["fills"] = [{k: f[k] for k in ("side", "qty", "fill_price", "fee_est", "fee_asset", "liquidity", "requotes",
                                        "spread_bps")} for f in st.fills()]
    # Alpaca's own fee records for the round trip: the only first-hand check of the fee schedule
    # (0.15% maker / 0.25% taker assumed, D-006) and of where the fee is charged.
    try:
        recs = broker.get_fee_activities()
        out["venue_fee_records"] = recs[-4:]
    except Exception as e:
        out["venue_fee_records"] = f"unavailable: {e!r}"
    problems = []
    if buy.status not in ("done", "partial"):
        problems.append(f"buy {buy.status}: {buy.note}")
    if abs(out["expected_after_buy"] - held) > 2 * rules.min_trade_increment + 0.003 * held:
        problems.append(f"ledger {out['expected_after_buy']} vs broker {held} after the buy (fee-in-coin handling)")
    if final > 2 * rules.min_trade_increment:
        problems.append(f"position not flat after the drill: {final} (sell it manually, then re-run)")
    if risk.halted:
        problems.append(f"risk manager halted: {risk.halt_file.read_text().splitlines()[0]}")
    out["problems"] = problems
    out["verdict"] = "PASS" if not problems else "FAIL"
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--usd", type=float, default=15.0)
    ap.add_argument("--passive-min", type=float, default=4.0, help="passive limit window before market fallback")
    ap.add_argument("--state-dir", default="state")
    args = ap.parse_args()
    load_env()
    if os.environ.get("ALPACA_PAPER", "true").lower() == "false":
        raise SystemExit("Refusing to run: ALPACA_PAPER=false. The drill is paper-only.")
    if not 5 <= args.usd <= 50:
        raise SystemExit("--usd must be between 5 and 50")
    from bot.broker.alpaca import AlpacaBroker
    from bot.runner import acquire_lock
    state_dir = Path(args.state_dir)
    _lock = acquire_lock(state_dir)  # noqa: F841 - no runner may trade the account meanwhile
    b = AlpacaBroker(paper=True)
    if b.trading.get_orders():
        raise SystemExit("open orders in the account: cancel them first")
    out = drill(b, state_dir, args.usd, timedelta(minutes=args.passive_min))
    Path("research/output").mkdir(parents=True, exist_ok=True)
    Path("research/output/paper_drill.json").write_text(json.dumps(out, indent=2, default=str))
    print(json.dumps(out, indent=2, default=str))
    print("\nPaper drill:", out["verdict"])


if __name__ == "__main__":
    main()
