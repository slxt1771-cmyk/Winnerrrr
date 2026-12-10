"""Backtest runner for strategy v1.0 (PREREGISTRATION.md).

Usage:
    python -m research.backtest                # pre-holdout only (data cut at 2024-12-31)
    python -m research.backtest --open-holdout # ALSO evaluates 2025+ ; recorded in research/HOLDOUT_OPENED

The holdout is locked by default: for a pre-holdout run, hourly data from 2025-01-01 onward is
dropped BEFORE any bar, signal or metric is computed.
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd

from bot.data import historical as h
from bot.strategy import donchian
from bot.strategy.signals import BAR_LEN, StrategyParams, compute_asset_signals
from research import dsr as dsrmod
from research import engine, metrics

DATA = Path("data")
OUT = Path("research/output")
HOLDOUT_FLAG = Path("research/HOLDOUT_OPENED")
VARIANTS_LOG = Path("research/variants_log.md")

LIVE = ["BTC/USD", "ETH/USD"]
SHADOW = ["SOL/USD"]
HOLDOUT_START = pd.Timestamp("2025-01-01", tz="UTC")

# --- cost model (prereg §5) ---
TAKER_FEE = 0.0025
HALF_SPREAD_PROVISIONAL = 0.0010
SLIPPAGE_BUFFER = 0.0005
MEASURED_COST_FILE = Path(__file__).resolve().parent / "output" / "measured_cost.json"


def half_spread(path: Path = MEASURED_COST_FILE) -> tuple[float, str]:
    """Prereg §5 + D-018: the provisional 0.10% is replaced mechanically once
    research/measured_cost.py has written an ELIGIBLE measurement (it refuses otherwise).
    Portfolio half-spread = the larger asset's, matching measured_cost's conservative rule."""
    try:
        m = json.loads(path.read_text())
    except (OSError, ValueError):
        return HALF_SPREAD_PROVISIONAL, "provisional (no eligible spread measurement yet)"
    if not m.get("eligible"):
        return HALF_SPREAD_PROVISIONAL, "provisional (measurement present but not eligible)"
    hs = max(v["half_spread"] for v in m["assets"].values())
    return hs, f"measured: median over {m['span_days']:.1f} days of spread logs (D-018)"


HALF_SPREAD, HALF_SPREAD_STATUS = half_spread()
BASE_COST = TAKER_FEE + HALF_SPREAD + SLIPPAGE_BUFFER  # 0.40% per side while provisional
COSTS = {"1x": BASE_COST, "2x": 2 * BASE_COST, "3x": 3 * BASE_COST,
         "10bps": 0.0010, "25bps": 0.0025, "50bps": 0.0050}

# Windows by bar-CLOSE time. A daily bar for day D closes at D+1 00:00 UTC.
WINDOWS = {
    "calibration": (None, "2021-01-01"),
    "walk_forward": ("2021-01-01", "2025-01-01"),
    "pre_holdout": (None, "2025-01-01"),
    "holdout": ("2025-01-01", None),
}


# --------------------------------------------------------------------------- data

def load_bars(include_holdout: bool) -> dict:
    """{symbol: {"hourly": df, "daily": df, "4h": df}} from the Coinbase cache."""
    out = {}
    for sym in LIVE + SHADOW:
        hourly = h.load_hourly(h.cache_path(DATA, "coinbase", sym))
        if not include_holdout:
            hourly = hourly[hourly.index < HOLDOUT_START]  # lock: holdout data never loaded
        filled = h.fill_hourly_gaps(hourly)
        out[sym] = {"daily": h.aggregate(filled, "1D"), "4h": h.aggregate(filled, "4h")}
    return out


def evaluation_start(bars: dict, assets: list[str], warmup_days: int = 360) -> pd.Timestamp:
    """First daily bar label at which every asset has `warmup_days` closes and a valid sigma_90."""
    starts = []
    for a in assets:
        d = bars[a]["daily"]
        starts.append(d.index[max(warmup_days, 91) - 1])
    return max(starts)


def variant_start_label(variant: str, daily_label: pd.Timestamp) -> pd.Timestamp:
    """The variant's first bar label whose CLOSE coincides with daily bar `daily_label`'s close."""
    return daily_label + pd.Timedelta(days=1) - BAR_LEN[variant]


# --------------------------------------------------------------------------- core

def build_signals(bars: dict, assets: list[str], params: StrategyParams) -> dict:
    sig = {}
    for a in assets:
        b = bars[a]["daily" if params.variant == "daily" else "4h"]["close"]
        sig[a] = compute_asset_signals(b, bars[a]["daily"]["close"], params)
    return sig


def frames(bars, sig, assets, variant):
    key = "daily" if variant == "daily" else "4h"
    closes = pd.concat({a: bars[a][key]["close"] for a in assets}, axis=1)
    targets = pd.concat({a: sig[a]["targets"]["target"] for a in assets}, axis=1)
    changed = pd.concat({a: sig[a]["targets"]["changed"] for a in assets}, axis=1)
    return closes, targets, changed


def submodel_trades(sig, assets, variant, closes) -> pd.DataFrame:
    rows = []
    for a in assets:
        for n, sm in sig[a]["submodels"].items():
            t = donchian.trades_from_states(closes[a].dropna(), sm["long"].reindex(closes[a].dropna().index))
            t["asset"], t["lookback"] = a, n
            rows.append(t)
    t = pd.concat(rows, ignore_index=True)
    # stamp at bar CLOSE time for window filtering
    t["exit_close"] = t["exit_time"] + BAR_LEN[variant]
    return t


def run_book(bars, sig, assets, alloc, variant, start_label, cost, min_notional, equity0, apply_caps=True):
    closes, targets, changed = frames(bars, sig, assets, variant)
    return engine.simulate(closes, targets, changed, alloc, cost, BAR_LEN[variant],
                           start=variant_start_label(variant, start_label),
                           equity0=equity0, min_notional=min_notional, apply_caps=apply_caps)


def summarize_windows(res: engine.SimResult, trades: pd.DataFrame, windows: dict) -> dict:
    eq = metrics.daily_equity(res.equity)
    w = res.weights.loc[eq.index]
    out = {}
    for name, (s, e) in windows.items():
        eqw = metrics.window(eq, s, e)
        if len(eqw) < 30:
            continue
        ww = metrics.window(w, s, e)
        tw = trades[(trades["exit_close"] > eqw.index[0]) & (trades["exit_close"] <= eqw.index[-1])]
        art = sum(metrics.asset_round_trips(ww[c]) for c in ww.columns)
        out[name] = metrics.summarize(eqw, ww, res.fills, tw, art)
    return out


def buy_and_hold(bars, assets, alloc, start_label, windows) -> dict:
    """Buy at the evaluation-start close, never rebalance, no costs. Daily-sampled."""
    d = pd.concat({a: bars[a]["daily"]["close"] for a in assets}, axis=1)
    d.index = d.index + pd.Timedelta(days=1)  # close time
    d = d[d.index >= start_label + pd.Timedelta(days=1)]
    out = {}
    for name, (s, e) in windows.items():
        dw = metrics.window(d, s, e)
        if len(dw) < 30:
            continue
        eq = sum(alloc[a] * dw[a] / dw[a].iloc[0] for a in assets) / sum(alloc.values())
        out[name] = metrics.summarize(eq)
    return out


def count_variants() -> int:
    return sum(1 for line in VARIANTS_LOG.read_text().splitlines()
               if line.startswith("|") and "| [counts] |" in line)


def run_all(include_holdout: bool, equity0: float = 1000.0, min_notional: float = 1.0) -> dict:
    bars = load_bars(include_holdout)
    start = evaluation_start(bars, LIVE)
    windows = {k: v for k, v in WINDOWS.items() if include_holdout or k != "holdout"}
    n_trials = count_variants()
    results = {"meta": {
        "evaluation_start_daily_label": str(start.date()),
        "include_holdout": include_holdout,
        "data_end": {a: str(bars[a]["daily"].index[-1].date()) for a in bars},
        "costs_per_side": COSTS,
        "half_spread_used": HALF_SPREAD,
        "half_spread_status": HALF_SPREAD_STATUS,
        "n_trials_for_dsr": n_trials,
        "git_commit": _git_hash(),
    }, "variants": {}}

    for variant in ("daily", "4h"):
        params = StrategyParams(variant=variant)
        sig_live = build_signals(bars, LIVE, params)
        sig_sol = build_signals(bars, SHADOW, params)
        key = "daily" if variant == "daily" else "4h"
        closes_live = pd.concat({a: bars[a][key]["close"] for a in LIVE}, axis=1)
        trades_live = submodel_trades(sig_live, LIVE, variant, closes_live)
        trades_sol = submodel_trades(sig_sol, SHADOW, variant,
                                     pd.concat({a: bars[a][key]["close"] for a in SHADOW}, axis=1))
        sol_start = evaluation_start(bars, SHADOW)
        books = {
            "portfolio": (LIVE, {"BTC/USD": 0.5, "ETH/USD": 0.5}, start, sig_live, trades_live, True),
            "BTC": (["BTC/USD"], {"BTC/USD": 1.0}, start, sig_live, trades_live[trades_live.asset == "BTC/USD"], False),
            "ETH": (["ETH/USD"], {"ETH/USD": 1.0}, start, sig_live, trades_live[trades_live.asset == "ETH/USD"], False),
            "SOL_shadow": (SHADOW, {"SOL/USD": 1.0}, sol_start, sig_sol, trades_sol, False),
        }
        vres = {}
        for book, (assets, alloc, st, sig, trades, caps) in books.items():
            vres[book] = {"buy_and_hold": buy_and_hold(bars, assets, alloc, st, windows)}
            for clabel, c in COSTS.items():
                res = run_book(bars, sig, assets, alloc, variant, st, c, min_notional, equity0, caps)
                vres[book][clabel] = summarize_windows(res, trades, windows)
                if book == "portfolio" and clabel == "1x":
                    eq = metrics.daily_equity(res.equity)
                    r_pre = metrics.window(eq, None, "2025-01-01").pct_change().dropna()
                    vres[book]["dsr_pre_holdout_1x"] = {
                        f"N={n}": dsrmod.deflated_sharpe(r_pre.to_numpy(), n)
                        for n in sorted({n_trials, 10, 50})}
                    vres[book]["skipped_small_orders"] = res.skipped_small
                    eq.to_csv(OUT / f"equity_{variant}_portfolio_1x{'_full' if include_holdout else ''}.csv")
        results["variants"][variant] = vres
    results["acceptance"] = acceptance(results)
    return results


def acceptance(results: dict) -> dict:
    """Prereg §7. Holdout criterion A4 is 'pending' until the holdout is opened."""
    d = results["variants"]["daily"]["portfolio"]
    n = results["meta"]["n_trials_for_dsr"]
    a = {
        "A1_walk_forward_sharpe_2x>=0.5": _chk(d["2x"]["walk_forward"]["sharpe"], lambda x: x >= 0.5),
        "A2_dsr_pre_holdout_1x>=0.95": _chk(d["dsr_pre_holdout_1x"][f"N={n}"]["dsr"], lambda x: x >= 0.95),
        "A3_calibration_sharpe_1x>0": _chk(d["1x"]["calibration"]["sharpe"], lambda x: x > 0),
        "A4_holdout_sharpe_1x>0": (_chk(d["1x"]["holdout"]["sharpe"], lambda x: x > 0)
                                   if "holdout" in d["1x"] else {"value": None, "pass": "pending"}),
    }
    q = results["variants"]["4h"]["portfolio"]
    wf_gap = q["2x"]["walk_forward"]["sharpe"] - d["2x"]["walk_forward"]["sharpe"]
    ho_gap = (q["2x"]["holdout"]["sharpe"] - d["2x"]["holdout"]["sharpe"]) if "holdout" in q["2x"] else None
    q_dsr = q["dsr_pre_holdout_1x"][f"N={n}"]["dsr"]
    a["4h_replaces_daily"] = {
        "wf_sharpe_gap_2x": wf_gap, "holdout_sharpe_gap_2x": ho_gap, "dsr_4h": q_dsr,
        "pass": (wf_gap >= 0.2 and q_dsr >= 0.95 and (ho_gap >= 0.2 if ho_gap is not None else None))
        if ho_gap is not None else ("pending" if wf_gap >= 0.2 and q_dsr >= 0.95 else False),
    }
    return a


def _chk(v, f):
    ok = v is not None and not (isinstance(v, float) and math.isnan(v)) and f(v)
    return {"value": v, "pass": bool(ok)}


def _git_hash() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        return "unknown"


def _json_default(o):
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    if isinstance(o, np.bool_):
        return bool(o)
    return str(o)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--open-holdout", action="store_true",
                    help="Evaluate the 2025+ holdout. Do this ONCE, after pre-holdout results are recorded.")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.open_holdout:
        if HOLDOUT_FLAG.exists():
            print(f"NOTE: holdout was already opened: {HOLDOUT_FLAG.read_text().strip()}")
        else:
            HOLDOUT_FLAG.write_text(f"opened_utc={pd.Timestamp.now(tz='UTC')} commit={_git_hash()}\n")
    res = run_all(include_holdout=args.open_holdout)
    name = "results_full.json" if args.open_holdout else "results_pre_holdout.json"
    (OUT / name).write_text(json.dumps(res, indent=2, default=_json_default))
    print(json.dumps(res["acceptance"], indent=2, default=_json_default))
    print(f"wrote {OUT / name}")


if __name__ == "__main__":
    main()
