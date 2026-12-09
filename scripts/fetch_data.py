"""Download/extend hourly history, aggregate, run integrity checks, write data/MANIFEST.json.

Usage:  python -m scripts.fetch_data
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from bot.data import historical as h

DATA = Path("data")
SYMBOLS = ["BTC/USD", "ETH/USD", "SOL/USD"]


def main() -> None:
    manifest, report = {}, {"integrity": {}, "coinbase_vs_alpaca_daily": {}}
    for source in ("coinbase", "alpaca"):
        for sym in SYMBOLS:
            print(f"[{source}] {sym} ...", flush=True)
            hourly = h.update_cache(DATA, source, sym)
            p = h.cache_path(DATA, source, sym)
            manifest[p.name] = {"sha256": h.file_sha256(p), "rows": len(hourly),
                                "first": str(hourly.index[0]), "last": str(hourly.index[-1])}
            for rule in ("1D", "4h"):
                bars = h.aggregate(hourly, rule)
                report["integrity"][f"{source} {sym} {rule}"] = h.integrity_report(bars)
    for sym in SYMBOLS:
        cb = h.aggregate(h.load_hourly(h.cache_path(DATA, "coinbase", sym)), "1D")
        al = h.aggregate(h.load_hourly(h.cache_path(DATA, "alpaca", sym)), "1D")
        report["coinbase_vs_alpaca_daily"][sym] = h.compare_sources(cb, al)
    manifest["_generated_utc"] = str(pd.Timestamp.now(tz="UTC"))
    h.write_manifest(DATA, manifest)
    out = Path("research/output"); out.mkdir(parents=True, exist_ok=True)
    (out / "data_integrity.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
