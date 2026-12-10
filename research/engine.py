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
    capped_fills: int = 0          # fills cut short by the volume-participation cap
    max_participation_seen: float = 0.0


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
             apply_caps: bool = True,
             slippage_fn=None, exec_volume_usd: pd.DataFrame | None = None,
             max_participation: float | None = None,
             fill_prices: pd.DataFrame | None = None) -> SimResult:
    """closes/targets/changed: DataFrames with one column per asset, indexed by bar start.
    `targets` holds ASSET targets (0..1); the portfolio weight is alloc[asset] * target.
    Simulates bars with start <= label <= end. The first bar forces a rebalance, building
    the starting positions from signals already in progress (prereg §3.4).

    Volume-aware fills (optional; all three default to off = the pre-registered model):
      slippage_fn(asset, side, notional_usd) -> extra cost as a fraction of notional, e.g. from
          walking Alpaca's recorded order book. Added on top of `cost_per_side` (then the fee).
      exec_volume_usd: USD market volume traded in the execution window after each bar's close.
      max_participation: max fraction of that volume one fill may take. The unfilled remainder
          is carried forward: the asset is forced to re-trade at the next bar.

    Execution delay (optional): `fill_prices` (same shape as closes) gives the price actually
    paid/received for orders decided at each bar close, e.g. the price one hour later. Order
    SIZE is still decided from the close; only the fill price moves. Positions are marked at
    closes, so the delay's cost shows up in later equity.
    """
    idx = closes.index[(closes.index >= start) & ((closes.index <= end) if end is not None else True)]
    assets = list(alloc)
    P = closes.loc[idx, assets].to_numpy(float)
    T = targets.loc[idx, assets].to_numpy(float) * np.array([alloc[a] for a in assets])
    C = changed.loc[idx, assets].to_numpy(bool)
    F = fill_prices.reindex(idx)[assets].to_numpy(float) if fill_prices is not None else P
    V = exec_volume_usd.reindex(idx)[assets].to_numpy(float) if exec_volume_usd is not None else None
    pending = np.zeros(len(assets), dtype=bool)  # a capped fill must keep trading next bar
    capped, max_part = 0, 0.0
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
            if not needs_trade(tgt, cur, C[i, j] or i == 0 or pending[j]):
                continue
            pending[j] = False
            # USD to buy (+) / sell (-), sized so the POST-fee weight equals the target:
            # (V + d) = tgt * (E - c|d|)  =>  d = (tgt*E - V) / (1 + tgt*c*sign(d)).
            # This also keeps cash >= 0 at tgt <= 1 (fees never create leverage).
            raw = tgt * equity - units[j] * p[j]
            c = cost_per_side
            if slippage_fn is not None:
                c += slippage_fn(assets[j], "buy" if raw > 0 else "sell", abs(raw))
            delta = raw / (1 + tgt * c * np.sign(raw))
            if V is not None and max_participation is not None:
                cap = max_participation * V[i, j] if np.isfinite(V[i, j]) else 0.0
                if abs(delta) > cap:
                    delta = np.sign(delta) * cap
                    pending[j] = True
                    capped += 1
                if V[i, j] > 0:
                    max_part = max(max_part, abs(delta) / V[i, j])
            if abs(delta) < min_notional:
                if abs(delta) > 0:
                    skipped += 1
                continue
            if slippage_fn is not None:  # re-price at the (possibly capped) actual size
                c = cost_per_side + slippage_fn(assets[j], "buy" if delta > 0 else "sell", abs(delta))
            # The order QUANTITY is fixed at decision time (close price), as a real order is.
            # With a delayed fill the cash leg uses the later price, so a full exit sells exactly
            # the units held (no residual or accidental short).
            fp = F[i, j] if np.isfinite(F[i, j]) else p[j]
            qty = delta / p[j]
            if tgt == 0 and delta < 0:
                qty = -units[j]
            notional = qty * fp
            if notional > 0 and notional * (1 + c) > cash:   # never spend cash we don't have
                notional = max(cash, 0.0) / (1 + c)
                qty = notional / fp
            fee = abs(notional) * c
            cash -= notional + fee
            units[j] += qty
            costs += fee
            fills.append((idx[i] + bar_len, assets[j], notional, p[j], fee, fp))
        equity = cash + units @ p
        eq_out[i] = equity
        w_out[i] = units * p / equity
    close_idx = idx + bar_len
    return SimResult(
        equity=pd.Series(eq_out, index=close_idx, name="equity"),
        weights=pd.DataFrame(w_out, index=close_idx, columns=assets),
        fills=pd.DataFrame(fills, columns=["time", "asset", "notional", "price", "cost", "fill_price"]),
        total_costs=costs,
        skipped_small=skipped,
        capped_fills=capped,
        max_participation_seen=max_part,
    )
