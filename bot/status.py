"""One-screen status of every book: halt state, last processed bar, positions, targets, equity,
recent warnings. Read-only. Usage: python -m bot.status [--state-dir state] [--dry-run]"""
from __future__ import annotations

import argparse
from pathlib import Path

import yaml

from bot.state.store import Store


def distance_lines(submodels: dict, closes: dict) -> list[str]:
    """How far price is from the next sub-model entry (flat ones) and the nearest stop (long ones),
    as of the last processed close."""
    out = []
    for a, subs in submodels.items():
        c = closes.get(a)
        if not c:
            continue
        n_long = sum(1 for v in subs.values() if v["long"])
        trig = [(float(v["entry_trigger"]), n) for n, v in subs.items() if not v["long"] and v.get("entry_trigger")]
        stops = [(float(v["stop"]), n) for n, v in subs.items() if v["long"] and v.get("stop")]
        txt = f"{a} close {c:,.2f}: {n_long}/7 sub-models long"
        if trig:
            p, n = min(trig)
            txt += f"; next entry ({n}d) on a close >= {p:,.2f} ({p / c - 1:+.1%})"
        if stops:
            p, n = max(stops)
            txt += f"; nearest stop ({n}d) {p:,.2f} ({p / c - 1:+.1%})"
        out.append(txt)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config/settings.yaml")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    cfg = yaml.safe_load(Path(args.config).read_text())
    sd = Path(cfg["paths"]["state_dir"]) / ("dryrun" if args.dry_run else "")
    hb = sd / "heartbeat"
    print(f"heartbeat: {hb.read_text().strip() if hb.exists() else 'never'}")
    for bc in cfg["books"]:
        db = sd / f"{bc['name']}.sqlite"
        halt = sd / f"{bc['name']}.HALT"
        print(f"\n== {bc['name']} ({bc['variant']}, {bc['broker']})")
        if not db.exists():
            print("   not started")
            continue
        s = Store(db)
        print(f"   HALTED: {halt.read_text().splitlines()[0]}" if halt.exists() else "   running (not halted)")
        sig = s.get("signals_at") or {}
        print(f"   last bar: {s.get('last_bar')}   targets: {sig.get('weights')}")
        print(f"   positions (expected): {s.expected_positions()}   pending: {s.get('pending')}")
        for line in distance_lines(s.get("submodels") or {}, sig.get("close") or {}):
            print("   " + line)
        row = s.con.execute("SELECT ts, equity, cash FROM equity ORDER BY rowid DESC LIMIT 1").fetchone()
        if row:
            print(f"   equity: ${row['equity']:,.2f} (cash ${row['cash']:,.2f}) at {row['ts'][:16]}  "
                  f"peak ${s.get('peak_equity', 0):,.2f}")
        n_fills = s.con.execute("SELECT COUNT(*) FROM fills").fetchone()[0]
        print(f"   fills logged: {n_fills}")
        flows = s.cashflows_after(0)
        if flows:
            pending = len(s.cashflows_after(s.get("cashflow_applied_id", 0)))
            print(f"   owner cash flows: {len(flows)} recorded, net {sum(f['amount'] for f in flows):+,.2f}"
                  + (f", {pending} pending (applied at the next cycle)" if pending else ""))
        for e in s.con.execute("SELECT ts, level, message FROM events WHERE level != 'info' "
                               "ORDER BY rowid DESC LIMIT 3"):
            print(f"   {e['level']}: {e['message'][:100]} ({e['ts'][:16]})")
        s.close()


if __name__ == "__main__":
    main()
