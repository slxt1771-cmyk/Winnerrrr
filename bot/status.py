"""One-screen status of every book: halt state, last processed bar, positions, targets, equity,
recent warnings. Read-only. Usage: python -m bot.status [--state-dir state] [--dry-run]"""
from __future__ import annotations

import argparse
from pathlib import Path

import yaml

from bot.monitor.alerts import local_time
from bot.state.store import Store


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
        print(f"   positions: {s.get('ledger')}   pending: {s.get('pending')}")
        row = s.con.execute("SELECT ts, equity, cash FROM equity ORDER BY rowid DESC LIMIT 1").fetchone()
        if row:
            print(f"   equity: ${row['equity']:,.2f} (cash ${row['cash']:,.2f}) at {row['ts'][:16]}  "
                  f"peak ${s.get('peak_equity', 0):,.2f}")
        n_fills = s.con.execute("SELECT COUNT(*) FROM fills").fetchone()[0]
        print(f"   fills logged: {n_fills}")
        for e in s.con.execute("SELECT ts, level, message FROM events WHERE level != 'info' "
                               "ORDER BY rowid DESC LIMIT 3"):
            print(f"   {e['level']}: {e['message'][:100]} ({e['ts'][:16]})")
        s.close()


if __name__ == "__main__":
    main()
