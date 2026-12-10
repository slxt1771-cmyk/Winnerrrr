"""Evaluate pre-registered strategy candidates against v1.0.

Guardrails, enforced in code:
  * a candidate's spec file must be tracked by git with no uncommitted changes, so the rules
    were frozen before this run;
  * the candidate must appear in research/variants_log.md, so it counts toward the DSR's N;
  * the holdout is never loaded (data cut at 2024-12-31).

Usage: python -m research.candidates C1 C2 C3
"""
from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

from bot.strategy import sizing
from bot.strategy.signals import BAR_LEN, StrategyParams
from research import backtest as bt
from research import dsr as dsrmod
from research import engine, metrics

SignalFn = Callable[[pd.Series], pd.DataFrame]  # daily close -> DataFrame of bool "long" per sub-model


@dataclass(frozen=True)
class Candidate:
    name: str
    spec: str
    submodels: SignalFn | None = None
    tradable: bool = True
    always_long: bool = False
    # Cross-asset candidates supply the whole book instead:
    # bars -> (targets DataFrame, changed DataFrame, sub-model trades DataFrame, trade_mask or None)
    book_fn: Callable | None = None


# --------------------------------------------------------------------------- pure signal rules

def tsmom(close: pd.Series, lookbacks=(30, 90, 180, 365)) -> pd.DataFrame:
    return pd.DataFrame({L: (close / close.shift(L) - 1 > 0) for L in lookbacks}, index=close.index)


def above_sma(close: pd.Series, ns=(20, 50, 100, 200)) -> pd.DataFrame:
    return pd.DataFrame({n: close > close.rolling(n, min_periods=n).mean() for n in ns}, index=close.index)


def always(close: pd.Series) -> pd.DataFrame:
    return pd.DataFrame({"hold": np.ones(len(close), bool)}, index=close.index)


def _v1_signals(bars):
    return {a: bt.build_signals(bars, [a], StrategyParams())[a] for a in bt.LIVE}


def _trades_from_long(long_df: pd.DataFrame, close: pd.Series) -> pd.DataFrame:
    return sub_trades(long_df, close)


def d1_btc_regime(bars):
    """v1.0, with ETH sub-model weights gated by 'any BTC sub-model long' (prereg batch 2)."""
    sig = _v1_signals(bars)
    t, c, trades = {}, {}, []
    regime = sig["BTC/USD"]["targets"]["n_long"] > 0
    for a in bt.LIVE:
        subs = pd.DataFrame({n: sm["long"] for n, sm in sig[a]["submodels"].items()})
        if a == "ETH/USD":
            subs = subs.mul(regime.reindex(subs.index).fillna(False), axis=0).astype(bool)
        w = sizing.submodel_weight_array(sig[a]["targets"]["sigma"].to_numpy())
        t[a] = pd.Series((subs.to_numpy() * w[:, None]).mean(axis=1), index=subs.index)
        ch = (subs != subs.shift(1)).any(axis=1)
        ch.iloc[0] = False
        c[a] = ch
        trades.append(sub_trades(subs, bars[a]["daily"]["close"]))
    return pd.DataFrame(t), pd.DataFrame(c), pd.concat(trades, ignore_index=True), None


def d2_weekly(bars):
    """v1.0 signals, orders only at the Sunday 00:00 UTC close (bar labelled Saturday)."""
    sig = _v1_signals(bars)
    t, c, trades = {}, {}, []
    for a in bt.LIVE:
        subs = pd.DataFrame({n: sm["long"] for n, sm in sig[a]["submodels"].items()})
        t[a] = sig[a]["targets"]["target"]
        decision = pd.Series(subs.index.dayofweek == 5, index=subs.index)  # Saturday label
        # changed on a decision day = state differs from the previous decision day's state
        dec_states = subs[decision]
        ch_dec = (dec_states != dec_states.shift(1)).any(axis=1)
        c[a] = ch_dec.reindex(subs.index).fillna(False).astype(bool)
        trades.append(sub_trades(subs, bars[a]["daily"]["close"]))
        mask = decision
    return pd.DataFrame(t), pd.DataFrame(c), pd.concat(trades, ignore_index=True), mask


def e1_blend(bars):
    """Mean of three family targets: v1.0 Donchian, C1 TSMOM, C2 SMA (prereg batch 3)."""
    sig = _v1_signals(bars)
    t, c, trades = {}, {}, []
    for a in bt.LIVE:
        close = bars[a]["daily"]["close"]
        w = sizing.submodel_weight_array(sizing.realized_vol(close).to_numpy())
        fams = {"don": pd.DataFrame({n: sm["long"] for n, sm in sig[a]["submodels"].items()}).reindex(close.index),
                "ts": tsmom(close), "sma": above_sma(close)}
        fams = {k: v.fillna(False).astype(bool) for k, v in fams.items()}
        fam_t = [(f.to_numpy() * w[:, None]).mean(axis=1) for f in fams.values()]
        t[a] = pd.Series(np.mean(fam_t, axis=0), index=close.index)
        allsubs = pd.concat(fams, axis=1)
        ch = (allsubs != allsubs.shift(1)).any(axis=1)
        ch.iloc[0] = False
        c[a] = ch
        trades.append(sub_trades(allsubs, close))
    return pd.DataFrame(t), pd.DataFrame(c), pd.concat(trades, ignore_index=True), None


CANDIDATES = {
    "C1": Candidate("C1", "research/prereg/candidates_batch1.md", tsmom),
    "C2": Candidate("C2", "research/prereg/candidates_batch1.md", above_sma),
    "C3": Candidate("C3", "research/prereg/candidates_batch1.md", always, tradable=False, always_long=True),
    "D1": Candidate("D1", "research/prereg/candidates_batch2.md", book_fn=d1_btc_regime),
    "D2": Candidate("D2", "research/prereg/candidates_batch2.md", book_fn=d2_weekly),
    "E1": Candidate("E1", "research/prereg/candidates_batch3.md", book_fn=e1_blend),
}


# --------------------------------------------------------------------------- guardrails

def assert_registered(c: Candidate) -> None:
    tracked = subprocess.run(["git", "ls-files", "--error-unmatch", c.spec], capture_output=True).returncode == 0
    dirty = subprocess.run(["git", "status", "--porcelain", c.spec], capture_output=True, text=True).stdout.strip()
    if not tracked or dirty:
        raise SystemExit(f"{c.name}: spec {c.spec} must be committed and unmodified before evaluation")
    log = bt.VARIANTS_LOG.read_text()
    if not any(line.startswith("|") and f" {c.name} " in line and "[counts]" in line for line in log.splitlines()):
        raise SystemExit(f"{c.name}: not registered in {bt.VARIANTS_LOG}")


# --------------------------------------------------------------------------- evaluation

def asset_targets(c: Candidate, daily_close: pd.Series) -> pd.DataFrame:
    """target (mean of vol-targeted sub-model weights) + changed flag, per daily bar."""
    subs = c.submodels(daily_close).fillna(False).astype(bool)
    sig = sizing.realized_vol(daily_close)
    w = sizing.submodel_weight_array(sig.to_numpy())
    target = (subs.to_numpy() * w[:, None]).mean(axis=1)
    changed = (subs != subs.shift(1)).any(axis=1).to_numpy() & (not c.always_long)
    changed[0] = False
    return pd.DataFrame({"target": target, "changed": changed}, index=daily_close.index), subs


def sub_trades(subs: pd.DataFrame, close: pd.Series) -> pd.DataFrame:
    rows = []
    for col in subs.columns:
        l = subs[col].to_numpy()
        e = None
        for i in range(1, len(l)):
            if l[i] and not l[i - 1]:
                e = i
            elif not l[i] and l[i - 1] and e is not None:
                rows.append((close.index[i] + BAR_LEN["daily"], close.iloc[i] / close.iloc[e] - 1))
    return pd.DataFrame(rows, columns=["exit_close", "ret"])


def evaluate(c: Candidate, bars: dict, start: pd.Timestamp, n_trials: int, v1_returns: pd.Series,
             v1_wf2: float) -> dict:
    closes = pd.concat({a: bars[a]["daily"]["close"] for a in bt.LIVE}, axis=1)
    mask = None
    if c.book_fn is not None:
        targets, changed, trades, mask = c.book_fn(bars)
    else:
        t, s, trades = {}, {}, []
        for a in bt.LIVE:
            t[a], s[a] = asset_targets(c, bars[a]["daily"]["close"])
            trades.append(sub_trades(s[a], bars[a]["daily"]["close"]))
        trades = pd.concat(trades, ignore_index=True)
        targets = pd.concat({a: t[a]["target"] for a in bt.LIVE}, axis=1)
        changed = pd.concat({a: t[a]["changed"] for a in bt.LIVE}, axis=1)
    out = {"name": c.name, "n_trials": n_trials, "results": {}}
    for clabel in ("1x", "2x", "3x"):
        res = engine.simulate(closes, targets, changed, {"BTC/USD": 0.5, "ETH/USD": 0.5}, bt.COSTS[clabel],
                              BAR_LEN["daily"], start=start, equity0=1000.0, trade_mask=mask)
        out["results"][clabel] = bt.summarize_windows(res, trades, bt.WINDOWS)
        if clabel == "1x":
            r = metrics.window(metrics.daily_equity(res.equity), None, "2025-01-01").pct_change().dropna()
            out["dsr_1x"] = dsrmod.deflated_sharpe(r.to_numpy(), n_trials)
            out["corr_with_v1_1x"] = float(pd.concat([r, v1_returns], axis=1, join="inner").corr().iloc[0, 1])
    wf2 = out["results"]["2x"]["walk_forward"]["sharpe"]
    if c.tradable:
        out["acceptance"] = {
            "B1_wf_sharpe_2x>=0.5": {"value": wf2, "pass": bool(wf2 >= 0.5)},
            "B2_dsr>=0.95": {"value": out["dsr_1x"]["dsr"], "pass": bool(out["dsr_1x"]["dsr"] >= 0.95)},
            "B3_calibration_sharpe_1x>0": {"value": out["results"]["1x"]["calibration"]["sharpe"],
                                           "pass": bool(out["results"]["1x"]["calibration"]["sharpe"] > 0)},
            "B4_beats_v1_wf_2x_by_0.2": {"value": wf2 - v1_wf2, "pass": bool(wf2 - v1_wf2 >= 0.2)},
        }
        out["eligible_for_v1_1_proposal"] = all(x["pass"] for x in out["acceptance"].values())
    return out


def main(names: list[str]) -> None:
    cands = [CANDIDATES[n] for n in names]
    for c in cands:
        assert_registered(c)
    bars = bt.load_bars(include_holdout=False)
    start = bt.evaluation_start(bars, bt.LIVE)
    n_trials = bt.count_variants()
    v1 = bt.run_book(bars, bt.build_signals(bars, bt.LIVE, StrategyParams()), bt.LIVE,
                     {"BTC/USD": 0.5, "ETH/USD": 0.5}, "daily", start, bt.COSTS["1x"], 1.0, 1000.0)
    v1r = metrics.window(metrics.daily_equity(v1.equity), None, "2025-01-01").pct_change().dropna()
    v1_2x = bt.run_book(bars, bt.build_signals(bars, bt.LIVE, StrategyParams()), bt.LIVE,
                        {"BTC/USD": 0.5, "ETH/USD": 0.5}, "daily", start, bt.COSTS["2x"], 1.0, 1000.0)
    eqw = metrics.window(metrics.daily_equity(v1_2x.equity), *bt.WINDOWS["walk_forward"])
    v1_wf2 = metrics.sharpe(eqw.pct_change().dropna())
    for c in cands:
        out = evaluate(c, bars, start, n_trials, v1r, v1_wf2)
        (bt.OUT / f"candidate_{c.name}.json").write_text(json.dumps(out, indent=2, default=bt._json_default))
        r1, r2 = out["results"]["1x"], out["results"]["2x"]
        print(f"{c.name}: cal {r1['calibration']['sharpe']:.2f} | WF 1x {r1['walk_forward']['sharpe']:.2f} 2x {r2['walk_forward']['sharpe']:.2f} "
              f"(v1.0 {v1_wf2:.2f}) | pre CAGR {r1['pre_holdout']['cagr']:.1%} DD {r1['pre_holdout']['max_dd']:.1%} "
              f"exposure {r1['pre_holdout'].get('avg_exposure', float('nan')):.0%} trades/yr {r1['pre_holdout'].get('submodel_trades_per_yr', 0):.0f} "
              f"| DSR {out['dsr_1x']['dsr']:.3f} (N={n_trials}) | corr v1 {out['corr_with_v1_1x']:.2f}"
              + (f" | eligible: {out['eligible_for_v1_1_proposal']}" if c.tradable else " | benchmark"))


if __name__ == "__main__":
    main(sys.argv[1:] or list(CANDIDATES))
