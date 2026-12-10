"""Weekly performance report from a book's trade log, net of all costs (CLAUDE.md §10).
Usage: python -m reports.make_report --book daily [--days 7] [--notify]
Writes research/output/report_<book>_<date>.md and prints it. --notify pushes a short summary
(equity, window change, drawdown, fills, halt state) through the normal alert channel."""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from bot.risk.manager import MAX_DAILY_LOSS, MAX_DRAWDOWN


def build(db: Path, days: int = 7, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    if not db.exists():  # book never ran yet: say so instead of creating an empty DB and crashing
        return f"# Weekly report: {db.stem}\nNo state database at {db} yet."
    con = sqlite3.connect(db)
    eq = pd.read_sql("SELECT * FROM equity", con, parse_dates=["ts"])
    fills = pd.read_sql("SELECT * FROM fills", con, parse_dates=["ts"])
    events = pd.read_sql("SELECT * FROM events", con, parse_dates=["ts"])
    since = pd.Timestamp(now - timedelta(days=days))
    lines = [f"# Weekly report: {db.stem}", f"Generated {now:%Y-%m-%d %H:%M} UTC. Window: last {days} days.", ""]
    if eq.empty:
        return "\n".join(lines + ["No equity snapshots yet."])
    eq = eq.sort_values("ts")
    e = eq["equity"]
    peak = e.cummax()
    dd = float(e.iloc[-1] / peak.iloc[-1] - 1)
    wk = eq[eq.ts >= since]
    start_eq = float(wk["equity"].iloc[0]) if len(wk) else float(e.iloc[0])
    r = e.pct_change().dropna()
    sharpe = float(r.mean() / r.std() * math.sqrt(365)) if len(r) > 2 and r.std() > 0 else float("nan")
    lines += ["## Equity",
              f"- Equity: **${e.iloc[-1]:,.2f}** (start of window ${start_eq:,.2f}, {e.iloc[-1] / start_eq - 1:+.2%})",
              f"- Since inception: {e.iloc[-1] / e.iloc[0] - 1:+.2%} from ${e.iloc[0]:,.2f}; "
              f"daily-snapshot Sharpe {sharpe:.2f} (noisy until many months of data)",
              f"- Drawdown from peak: {dd:.2%} (kill switch at -{MAX_DRAWDOWN:.0%}; daily-loss switch at -{MAX_DAILY_LOSS:.0%})",
              f"- Positions: {json.loads(eq['positions'].iloc[-1])}", ""]
    fw = fills[fills.ts >= since]
    lines += ["## Trades (window)"]
    if fw.empty:
        lines += ["No fills this window (long flat or holding periods are normal for this strategy).", ""]
    else:
        usd_fee = fw.apply(lambda x: x.fee_est * (x.fill_price if x.fee_asset != "USD" else 1), axis=1)
        slip = ((fw.fill_price / fw.intended_price - 1) * fw.side.map({"buy": 1, "sell": -1}) * 1e4)
        lines += [f"- Fills: {len(fw)} (buys {int((fw.side == 'buy').sum())}, sells {int((fw.side == 'sell').sum())}); "
                  f"notional ${fw.notional.sum():,.2f}",
                  f"- Fees (estimated): ${usd_fee.sum():,.2f} = {usd_fee.sum() / fw.notional.sum() * 1e4:.1f} bps of notional",
                  f"- Maker share: {(fw.liquidity == 'maker').mean():.0%}",
                  f"- Avg spread at order time: {fw.spread_bps.mean():.2f} bps; "
                  f"avg fill vs bar close (intended): {slip.mean():+.1f} bps",
                  "", fw[["ts", "symbol", "side", "qty", "fill_price", "liquidity", "fee_est", "fee_asset"]]
                  .to_markdown(index=False), ""]
    ew = events[(events.ts >= since) & events.level.isin(["warning", "error", "critical"])]
    lines += ["## Warnings / errors (window)", "None." if ew.empty else ew.to_markdown(index=False), ""]
    halt = db.with_suffix(".HALT")
    lines += [f"**HALTED:** {halt.read_text().strip()}" if halt.exists() else "Not halted."]
    return "\n".join(lines)


def summary(text: str) -> str:
    """One-paragraph phone summary pulled from the report's bullet lines."""
    keep = [ln[2:] for ln in text.splitlines()
            if ln.startswith(("- Equity:", "- Drawdown", "- Fills:", "- Fees"))]
    if "No fills this window" in text:
        keep.append("No fills this window.")
    keep.append(next((ln for ln in text.splitlines() if ln.startswith(("**HALTED", "Not halted"))), ""))
    return "Weekly: " + " | ".join(k.replace("**", "") for k in keep if k)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", default="daily")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--state-dir", default="state")
    ap.add_argument("--notify", action="store_true", help="push a short summary via ALERT_NTFY_TOPIC")
    args = ap.parse_args()
    text = build(Path(args.state_dir) / f"{args.book}.sqlite", args.days)
    out = Path("research/output") / f"report_{args.book}_{datetime.now(timezone.utc):%Y%m%d}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)
    print(text)
    if args.notify:
        from bot.monitor.alerts import Alerter
        Alerter(args.book, heartbeat_file=Path(args.state_dir) / "heartbeat_report")("info", summary(text))


if __name__ == "__main__":
    main()
