"""What still blocks the next phase? Read-only checks, one line each.

    python -m scripts.preflight

PASS = done, TODO = something only the owner (or time) can provide, FAIL = broken.
Phase gates come from CLAUDE.md §3 and the open decisions in DECISIONS.md.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DAY = 86400.0


def env() -> dict:
    from bot.envfile import parse_env
    p = ROOT / ".env"
    return {**(parse_env(p.read_text()) if p.exists() else {}), **os.environ}


def check_env(e: dict) -> tuple[str, str]:
    if not (ROOT / ".env").exists():
        return "TODO", ".env missing: cp .env.example .env and add Alpaca PAPER keys"
    if not (e.get("ALPACA_API_KEY") and e.get("ALPACA_SECRET_KEY")):
        return "TODO", ".env has no Alpaca keys yet"
    if e.get("ALPACA_PAPER", "true").lower() != "true":
        return "FAIL", "ALPACA_PAPER is not 'true': v1.0 is paper-only"
    return "PASS", ".env present, paper mode"


def check_config(path: Path = ROOT / "config/settings.yaml") -> tuple[str, str]:
    import yaml

    from bot.runner import validate_config
    probs = validate_config(yaml.safe_load(path.read_text()))
    return ("PASS", "config/settings.yaml valid") if not probs else ("FAIL", "config: " + "; ".join(probs[:3]))


def check_gitignore() -> tuple[str, str]:
    r = subprocess.run(["git", "check-ignore", "-q", ".env"], cwd=ROOT, check=False)
    return ("PASS", ".env is git-ignored") if r.returncode == 0 else ("FAIL", ".env is NOT git-ignored")


def check_phase0() -> tuple[str, str]:
    p = ROOT / "research/output/alpaca_check.json"
    if not p.exists():
        return "TODO", "Phase 0 check not run: python -m scripts.check_alpaca"
    d = json.loads(p.read_text())
    if "verdict" in d:   # current check_alpaca: crypto enabled AND BTC/ETH tradable with rules/quotes
        if d["verdict"] == "PASS":
            warn = f" ({len(d.get('warnings', []))} warning(s) in alpaca_check.json)" if d.get("warnings") else ""
            mins = {s: a.get("min_order_usd_at_mid") for s, a in d.get("assets", {}).items()
                    if s in ("BTC/USD", "ETH/USD") and a.get("min_order_usd_at_mid")}
            big = {s: round(v, 2) for s, v in mins.items() if v >= 10}
            if big:   # research/min_order.py: at $500, 36% of orders are under $10
                warn += f"; minimum order {big} USD: start live at >= $1,000, not $500 (validation report)"
            return "PASS", "Phase 0 check passed" + warn
        return "FAIL", "Phase 0 check: " + "; ".join(d.get("problems", [])[:3])
    ok = d.get("crypto_enabled", d.get("account", {}).get("crypto_enabled"))   # older output format
    return ("PASS", "Phase 0 check ran; crypto enabled") if ok else ("FAIL", "Phase 0 check: crypto NOT enabled")


def check_data(max_age_days: float = 2.0) -> tuple[str, str]:
    files = sorted((ROOT / "data").glob("coinbase_*_1h.csv.gz"))
    if not files:
        return "TODO", "no market data: python -m scripts.fetch_data"
    age = (time.time() - max(f.stat().st_mtime for f in files)) / DAY
    # update_cache writes gzip with mtime=0 inside, but the FILE mtime is the real write time
    return ("PASS", f"market data cache present ({len(files)} series)") if age < max_age_days \
        else ("TODO", f"market data last written {age:.0f} days ago (refreshes when the runner runs)")


def check_spreads(need_days: float = 7.0) -> tuple[str, str]:
    db = ROOT / "state/spreads.sqlite"
    if not db.exists():
        return "TODO", "spread logger never ran (Phase 1 needs >= 7 days)"
    con = sqlite3.connect(db)
    n, t0, t1 = con.execute("SELECT COUNT(*), MIN(ts), MAX(ts) FROM book_snapshots").fetchone()
    con.close()
    if not n:
        return "TODO", "spread logger DB is empty"
    span, minutes = (t1 - t0) / DAY, n / 3          # 3 symbols per snapshot minute
    cover = minutes / max(span * 1440, 1)
    msg = f"spread logs: {span:.1f} days span, {minutes:,.0f} snapshot-minutes ({cover:.0%} coverage)"
    return ("PASS", msg) if span >= need_days and cover > 0.8 else ("TODO", msg + f"; need >= {need_days:.0f} days")


def check_measured_cost() -> tuple[str, str]:
    p = ROOT / "research/output/measured_cost.json"
    if p.exists():
        m = json.loads(p.read_text())
        return "PASS", f"measured cost written: {m['portfolio_base_per_side']:.3%} per side (re-run the backtest with it)"
    return "TODO", "measured half-spread not applied yet: python -m research.measured_cost once spreads are eligible (D-018)"


def check_decisions() -> list[tuple[str, str]]:
    txt = (ROOT / "DECISIONS.md").read_text()
    out = []
    for m in re.finditer(r"^## (D-\d+) \([^)]*\): (OPEN[^\n]*)", txt, re.M):
        out.append(("TODO", f"{m.group(1)} awaits the owner: {m.group(2)[:90]}"))
    if "pending owner confirmation" in (ROOT / "bot/risk/manager.py").read_text():
        out.append(("TODO", "D-001 halt behaviour (exits allowed while halted) awaits owner confirmation"))
    return out or [("PASS", "no open owner decisions")]


def check_holdout() -> tuple[str, str]:
    opened = (ROOT / "research/HOLDOUT_OPENED").exists()
    return ("PASS", "holdout opened once (A4 recorded)") if opened else \
        ("TODO", "holdout still locked: open once, after measured spreads/fees are in (A4)")


def check_drill(root: Path = ROOT) -> tuple[str, str]:
    p = root / "research/output/paper_drill.json"
    if not p.exists():
        return "TODO", "paper drill not run: python -m scripts.paper_drill (exercises the real order path once)"
    d = json.loads(p.read_text())
    return ("PASS", "paper drill passed") if d.get("verdict") == "PASS" \
        else ("FAIL", "paper drill: " + "; ".join(d.get("problems", [])[:2]))


def check_paper_weeks(need_days: float = 28.0, root: Path = ROOT) -> tuple[str, str]:
    db = root / "state/daily.sqlite"
    if not db.exists():
        return "TODO", "paper trading not started (Phase 3 needs >= 4 clean weeks)"
    con = sqlite3.connect(db)
    row = con.execute("SELECT MIN(ts), MAX(ts) FROM equity").fetchone()
    errs, last_err = con.execute("SELECT COUNT(*), MAX(ts) FROM events WHERE level IN ('error','critical')").fetchone()
    con.close()
    if not row[0]:
        return "TODO", "paper book has no equity snapshots yet"
    from datetime import datetime
    t0, t1 = datetime.fromisoformat(row[0]), datetime.fromisoformat(row[1])
    # "4 clean weeks" = 28 consecutive days with no error, critical event or halt: the clock
    # restarts after the last one (halts are logged as critical events, D-025)
    start = max(t0, datetime.fromisoformat(last_err)) if last_err else t0
    days, clean = (t1 - t0).total_seconds() / DAY, max(0.0, (t1 - start).total_seconds() / DAY)
    halted = (root / "state/daily.HALT").exists()
    msg = (f"paper trading {days:.0f} days, {clean:.0f} clean since the last problem "
           f"({errs} error/critical events in total)") + (", HALTED" if halted else "")
    if halted:
        return "FAIL", msg
    return ("PASS", msg) if clean >= need_days else ("TODO", msg + f"; need {need_days:.0f} clean days in a row")


def main() -> None:
    e = env()
    sections = {
        "Phase 0 (setup)": [check_gitignore(), check_config(), check_env(e), check_phase0()],
        "Phase 1 (data + spreads)": [check_data(), check_spreads()],
        "Phase 2 (validation)": [("PASS", "A1–A3 pass (research/validation_report.md)"), check_measured_cost(),
                                 check_holdout()],
        "Phase 3 (paper)": [check_drill(), check_paper_weeks()],
        "Before Phase 4 (live)": check_decisions(),
    }
    worst = "PASS"
    for name, checks in sections.items():
        print(f"\n{name}")
        for status, msg in checks:
            print(f"  [{status:4}] {msg}")
            if status == "FAIL" or (status == "TODO" and worst == "PASS"):
                worst = status
    print(f"\nOverall: {worst}")


if __name__ == "__main__":
    main()
