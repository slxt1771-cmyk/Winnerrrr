"""Portfolio simulator for the backtest (PREREGISTRATION.md §3.3–3.4).

Executes target weights bar by bar with the pre-registered rebalance rules. Every fill is at
the bar close and pays `cost_per_side` on traded notional (taker assumed on every fill).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

REBALANCE_THRESHOLD = 0.20
MAX_ASSET_WEIGHT = 0.60
MAX_TOTAL_WEIGHT = 1.00


@dataclass
class SimResult:
    equity: pd.Series          # net equity, indexed by bar CLOSE time (UTC)
    weights: pd.DataFrame      # post-trade weight per asset at each bar close
    fills: pd.DataFrame        # every executed rebalance
    total_costs: float
    skipped_small: int


def needs_trade(target: float, current: float, changed: bool, threshold: float = REBALANCE_THRESHOLD) -> bool:
    """Rebalance decision, shared with the live executor."""
    if changed:
        return True
    if target > 0:
        return abs(target - current) / target > threshold
    return current > 0


def simulate(closes: pd.DataFrame, targets: pd.DataFrame, changed: pd.DataFrame,
             alloc: dict[str, float], cost_per_side: float, bar_len: pd.Timedelta,
             start: pd.Timestamp, end: pd.Timestamp | None = None,
             equity0: float = 1000.0, min_notional: float = 1.0,
             apply_caps: bool = True) -> SimResult:
    """closes/targets/changed: DataFrames with one column per asset, indexed by bar start.
    `targets` holds ASSET targets (0..1); the portfolio weight is alloc[asset] * target.
    Simulates bars with start <= label <= end. The first bar forces a rebalance, building
    the starting positions from signals already in progress (prereg §3.4)."""
    idx = closes.index[(closes.index >= start) & ((closes.index <= end) if end is not None else True)]
    assets = list(alloc)
    P = closes.loc[idx, assets].to_numpy(float)
    T = targets.loc[idx, assets].to_numpy(float) * np.array([alloc[a] for a in assets])
    C = changed.loc[idx, assets].to_numpy(bool)
    if apply_caps:
        T = np.minimum(T, MAX_ASSET_WEIGHT)
        tot = T.sum(axis=1, keepdims=True)
        scale = np.divide(MAX_TOTAL_WEIGHT, tot, out=np.ones_like(tot), where=tot > MAX_TOTAL_WEIGHT)
        T = T * scale

    cash, units = equity0, np.zeros(len(assets))
    eq_out = np.empty(len(idx))
    w_out = np.empty((len(idx), len(assets)))
    fills, costs, skipped = [], 0.0, 0
    for i in range(len(idx)):
        p = P[i]
        if np.isnan(p).any():
            raise ValueError(f"NaN price at {idx[i]}; evaluation start must be after all assets have data")
        equity = cash + units @ p
        for j in range(len(assets)):
            cur = units[j] * p[j] / equity
            tgt = T[i, j]
            if not needs_trade(tgt, cur, C[i, j] or i == 0):
                continue
            # USD to buy (+) / sell (-), sized so the POST-fee weight equals the target:
            # (V + d) = tgt * (E - c|d|)  =>  d = (tgt*E - V) / (1 + tgt*c*sign(d)).
            # This also keeps cash >= 0 at tgt <= 1 (fees never create leverage).
            raw = tgt * equity - units[j] * p[j]
            delta = raw / (1 + tgt * cost_per_side * np.sign(raw))
            if abs(delta) < min_notional:
                if abs(delta) > 0:
                    skipped += 1
                continue
            fee = abs(delta) * cost_per_side
            cash -= delta + fee
            units[j] += delta / p[j]
            costs += fee
            fills.append((idx[i] + bar_len, assets[j], delta, p[j], fee))
        equity = cash + units @ p
        eq_out[i] = equity
        w_out[i] = units * p / equity
    close_idx = idx + bar_len
    return SimResult(
        equity=pd.Series(eq_out, index=close_idx, name="equity"),
        weights=pd.DataFrame(w_out, index=close_idx, columns=assets),
        fills=pd.DataFrame(fills, columns=["time", "asset", "notional", "price", "cost"]),
        total_costs=costs,
        skipped_small=skipped,
    )
