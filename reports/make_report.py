"""Weekly performance report from a book's trade log, net of all costs (CLAUDE.md §10).
Usage: python -m reports.make_report --book daily [--days 7] [--notify]
Writes <state-dir>/reports/report_<book>_<date>.md and prints it. --notify pushes a short summary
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

DD_WINDOWS = Path(__file__).resolve().parents[1] / "research/output/dd_windows.json"
EXPECTATIONS = Path(__file__).resolve().parents[1] / "research/output/expectations.json"
BASE_ROUND_TRIP = 0.0080   # PREREGISTRATION §5: 0.40% per side, taker on every fill


def stop_dd_level(elapsed_days: float, path: Path = DD_WINDOWS) -> tuple[int, float] | None:
    """§4.8 criterion 2: live max DD may not exceed 1.5x the backtest's worst DD over a window
    of equal length. Uses the smallest tabulated window >= elapsed time (largest if beyond)."""
    try:
        table = {int(k): v["stop_if_live_dd_beyond"] for k, v in json.loads(path.read_text())["by_window_days"].items()}
    except (OSError, KeyError, ValueError):
        return None
    w = min((d for d in table if d >= elapsed_days), default=max(table))
    return w, table[w]


def twr_index(eq: pd.DataFrame, flows: pd.DataFrame | None = None) -> pd.Series:
    """Time-weighted equity index (starts at the first snapshot's equity) with owner deposits
    and withdrawals removed (D-022). A flow is assigned to the interval it falls in and treated
    as arriving at that interval's end: r_i = (E_i - F_i) / E_(i-1) - 1."""
    e = eq.sort_values("ts").set_index("ts")["equity"].astype(float)
    if flows is None or flows.empty or len(e) < 2:
        return e
    f = pd.Series(0.0, index=e.index)
    for ts, amt in zip(pd.to_datetime(flows["ts"], utc=True, format="ISO8601"), flows["amount"], strict=True):
        later = e.index[e.index >= ts]
        if len(later) and later[0] != e.index[0]:   # flows before the first snapshot are in E_0
            f[later[0]] += amt
    r = (e - f) / e.shift(1) - 1
    return float(e.iloc[0]) * (1 + r.fillna(0.0)).cumprod()


def daily_sharpe(e: pd.Series) -> float:
    """Annualized Sharpe on daily (UTC) last values, so 4h and daily books are comparable."""
    r = e.resample("1D").last().dropna().pct_change().dropna()
    return float(r.mean() / r.std() * math.sqrt(365)) if len(r) > 2 and r.std() > 0 else float("nan")


def cost_per_round_trip(fills: pd.DataFrame) -> float | None:
    """§4.8 criterion 3: mean per-fill cost (fee in USD + fill vs intended bar-close price, signed
    so paying up is a cost) x 2. Same definition as the backtest's per-side cost assumption."""
    if fills.empty:
        return None
    px_fee = fills.apply(lambda x: x.fee_est * (x.fill_price if x.fee_asset != "USD" else 1), axis=1)
    fee_frac = px_fee / fills.notional
    ip = fills.intended_price.fillna(fills.fill_price)
    slip = (fills.fill_price / ip - 1) * fills.side.map({"buy": 1, "sell": -1})
    return 2 * float((fee_frac + slip).mean())


def failure_criteria(eq: pd.DataFrame, fills: pd.DataFrame, flows: pd.DataFrame | None = None) -> list[str]:
    """Live numbers next to the pre-registered stop criteria. Formal evaluation happens only at
    6 months AND 20 closed sub-model trades (whichever is later); before that this is monitoring."""
    e = twr_index(eq, flows)
    elapsed = (e.index[-1] - e.index[0]).total_seconds() / 86400
    out = [f"## Pre-registered stop criteria (§4.8), monitoring only: {elapsed:.0f} days elapsed",
           "Formal evaluation at ≥ 6 months and ≥ 20 closed sub-model trades, whichever is later."]
    sh = daily_sharpe(e)
    out.append(f"1. Net Sharpe since inception: {sh:.2f} (stop if < 0 at evaluation)")
    mdd = float((e / e.cummax() - 1).min())
    lvl = stop_dd_level(elapsed)
    out.append(f"2. Max drawdown since inception: {mdd:.1%}"
               + (f" (stop level for a {lvl[0]}-day window: {lvl[1]:.1%})" if lvl else " (dd_windows.json missing)"))
    rt = cost_per_round_trip(fills)
    if rt is None:
        out.append("3. Cost per round trip: no fills yet")
    else:
        out.append(f"3. Avg cost per round trip (fees + spread/slippage vs bar close): {rt:.2%} "
                   f"(assumed {BASE_ROUND_TRIP:.2%}; stop if > {2 * BASE_ROUND_TRIP:.2%})")
    out += context_lines(e)
    return out + [""]


def context_lines(e: pd.Series, path: Path = EXPECTATIONS) -> list[str]:
    """Current spell lengths next to the backtest's (research/expectations.py). Context, not a signal."""
    try:
        x = json.loads(path.read_text())
    except (OSError, ValueError):
        return []
    peak_ts = e[e >= e.cummax()].index[-1]
    under = (e.index[-1] - peak_ts).total_seconds() / 86400
    uw = x["underwater_spells_days"]
    return [f"- Context: {under:.0f} days since the last equity high (backtest: 90% of spells "
            f"<= {uw['p90']:.0f} days, longest {uw['longest']}). Normal, not a signal, unless a §4.8 line says so."]


def build(db: Path, days: int = 7, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    if not db.exists():  # book never ran yet: say so instead of creating an empty DB and crashing
        return f"# Weekly report: {db.stem}\nNo state database at {db} yet."
    con = sqlite3.connect(db)
    # explicit ISO8601/UTC parse: isoformat() omits microseconds when they are 0, and a column
    # mixing both forms (or lacking them) otherwise parses naive and breaks the window filter
    eq, fills, events = (pd.read_sql(f"SELECT * FROM {t}", con) for t in ("equity", "fills", "events"))
    for df in (eq, fills, events):
        df["ts"] = pd.to_datetime(df["ts"], utc=True, format="ISO8601")
    try:
        flows = pd.read_sql("SELECT * FROM cashflows", con)
    except Exception:   # DB created before the cashflows table existed
        flows = pd.DataFrame(columns=["ts", "amount"])
    since = pd.Timestamp(now - timedelta(days=days))
    lines = [f"# Weekly report: {db.stem}", f"Generated {now:%Y-%m-%d %H:%M} UTC. Window: last {days} days.", ""]
    if eq.empty:
        return "\n".join(lines + ["No equity snapshots yet."])
    eq = eq.sort_values("ts")
    raw = eq["equity"]
    e = twr_index(eq, flows)          # flow-neutral: deposits/withdrawals are not returns
    dd = float(e.iloc[-1] / e.cummax().iloc[-1] - 1)
    wk = e[e.index >= since]
    start_idx = float(wk.iloc[0]) if len(wk) else float(e.iloc[0])
    net_flows = float(flows["amount"].sum()) if not flows.empty else 0.0
    fts = pd.to_datetime(flows["ts"], utc=True, format="ISO8601") if not flows.empty else pd.Series(dtype="datetime64[ns, UTC]")

    def pnl_since(i0: int) -> float:
        """Dollar P&L from snapshot i0 to the last one, excluding owner flows in between."""
        t0 = eq["ts"].iloc[i0]
        f = float(flows["amount"][(fts > t0).to_numpy()].sum()) if len(fts) else 0.0
        return float(raw.iloc[-1] - raw.iloc[i0]) - f
    in_win = (eq["ts"] >= since).to_numpy().nonzero()[0]
    win_pnl = pnl_since(int(in_win[0])) if len(in_win) else 0.0
    lines += ["## Equity",
              f"- Equity: **${raw.iloc[-1]:,.2f}** (window return {e.iloc[-1] / start_idx - 1:+.2%}, net P&L "
              f"{win_pnl:+,.2f} USD; both net of deposits/withdrawals and of all costs)",
              f"- Net P&L since inception: {pnl_since(0):+,.2f} USD",
              f"- Since inception: {e.iloc[-1] / e.iloc[0] - 1:+.2%} time-weighted from ${raw.iloc[0]:,.2f}"
              + (f"; net owner cash flows {net_flows:+,.2f}" if net_flows else "")
              + f"; daily Sharpe {daily_sharpe(e):.2f} (noisy until many months of data)",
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
                  f"- Maker share: {(fw.liquidity == 'maker').mean():.0%} (paper/simulated maker fills are "
                  "optimistic: not evidence for live maker rates, CLAUDE.md §11)",
                  f"- Avg spread at order time: {fw.spread_bps.mean():.2f} bps; "
                  f"avg fill vs bar close (intended): {slip.mean():+.1f} bps",
                  "", fw[["ts", "symbol", "side", "qty", "fill_price", "liquidity", "fee_est", "fee_asset"]]
                  .to_markdown(index=False), ""]
    lines += failure_criteria(eq, fills, flows)
    try:
        closed = con.execute("SELECT COUNT(*) FROM submodel_events WHERE event = 'exit'").fetchone()[0]
        lines.insert(len(lines) - 1, f"- Closed sub-model trades so far: {closed} of the 20 the evaluation needs "
                                     "(and at least 6 months must have passed)")
    except sqlite3.OperationalError:   # DB created before the submodel_events table existed
        pass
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
    from bot.envfile import load_env
    load_env()   # alert settings for manual runs (systemd sets them via EnvironmentFile=)
    text = build(Path(args.state_dir) / f"{args.book}.sqlite", args.days)
    # live reports sit with the live state (git-ignored; regenerable from the backed-up DB)
    out = Path(args.state_dir) / "reports" / f"report_{args.book}_{datetime.now(timezone.utc):%Y%m%d}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)
    print(text)
    if args.notify:
        from bot.monitor.alerts import Alerter
        Alerter(args.book, heartbeat_file=Path(args.state_dir) / "heartbeat_report")("info", summary(text))


if __name__ == "__main__":
    main()
