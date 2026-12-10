"""Portfolio simulator for the backtest (PREREGISTRATION.md §3.3–3.4).

Executes target weights bar by bar with the pre-registered rebalance rules. Every fill is at
the bar close and pays `cost_per_side` on traded notional (taker assumed on every fill).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from bot.strategy.rebalance import (MAX_ASSET_WEIGHT, MAX_TOTAL_WEIGHT,  # noqa: F401
                                    REBALANCE_THRESHOLD, needs_trade)


@dataclass
class SimResult:
    equity: pd.Series          # net equity, indexed by bar CLOSE time (UTC)
    weights: pd.DataFrame      # post-trade weight per asset at each bar close
    fills: pd.DataFrame        # every executed rebalance
    total_costs: float
    skipped_small: int
    capped_fills: int = 0          # fills cut short by the volume-participation cap
    max_participation_seen: float = 0.0


def simulate(closes: pd.DataFrame, targets: pd.DataFrame, changed: pd.DataFrame,
             alloc: dict[str, float], cost_per_side: float, bar_len: pd.Timedelta,
             start: pd.Timestamp, end: pd.Timestamp | None = None,
             equity0: float = 1000.0, min_notional: float = 1.0,
             apply_caps: bool = True,
             slippage_fn=None, exec_volume_usd: pd.DataFrame | None = None,
             max_participation: float | None = None,
             fill_prices: pd.DataFrame | None = None,
             trade_mask: pd.Series | None = None,
             rebalance_threshold: float = REBALANCE_THRESHOLD) -> SimResult:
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

    trade_mask (optional): boolean per bar; on False bars no order is placed at all (e.g. a
    weekly decision schedule). The first bar of the simulation always trades.
    """
    idx = closes.index[(closes.index >= start) & ((closes.index <= end) if end is not None else True)]
    assets = list(alloc)
    P = closes.loc[idx, assets].to_numpy(float)
    T = targets.loc[idx, assets].to_numpy(float) * np.array([alloc[a] for a in assets])
    C = changed.loc[idx, assets].to_numpy(bool)
    F = fill_prices.reindex(idx)[assets].to_numpy(float) if fill_prices is not None else P
    V = exec_volume_usd.reindex(idx)[assets].to_numpy(float) if exec_volume_usd is not None else None
    capped, max_part = 0, 0.0
    if apply_caps:
        T = np.minimum(T, MAX_ASSET_WEIGHT)
        tot = T.sum(axis=1, keepdims=True)
        scale = np.divide(MAX_TOTAL_WEIGHT, tot, out=np.ones_like(tot), where=tot > MAX_TOTAL_WEIGHT)
        T = T * scale

    # Hot loop on plain Python floats/lists: numpy scalar indexing is ~10x slower per element.
    # tests/test_engine_equivalence.py proves this matches the frozen reference implementation.
    nA = len(assets)
    Pl, Tl, Cl, Fl = P.tolist(), T.tolist(), C.tolist(), F.tolist()
    Vl = V.tolist() if V is not None else None
    use_cap = Vl is not None and max_participation is not None
    pend = [False] * nA
    cash, units = float(equity0), [0.0] * nA
    eq_out = [0.0] * len(idx)
    w_out = [[0.0] * nA for _ in range(len(idx))]
    fills, costs, skipped = [], 0.0, 0
    isfinite = math.isfinite
    bad = np.isnan(P).any(axis=1)
    if bad.any():
        raise ValueError(f"NaN price at {idx[int(np.argmax(bad))]}; evaluation start must be after all assets have data")
    rng_a = range(nA)
    M = trade_mask.reindex(idx).fillna(False).to_numpy(bool).tolist() if trade_mask is not None else None
    for i in range(len(idx)):
        p = Pl[i]
        equity = cash
        for k in rng_a:
            equity += units[k] * p[k]
        for j in range(nA):
            if M is not None and not M[i] and i > 0:
                break
            pj = p[j]
            cur = units[j] * pj / equity
            tgt = Tl[i][j]
            if not needs_trade(tgt, cur, Cl[i][j] or i == 0 or pend[j], rebalance_threshold):
                continue
            pend[j] = False
            # USD to buy (+) / sell (-), sized so the POST-fee weight equals the target:
            # (V + d) = tgt * (E - c|d|)  =>  d = (tgt*E - V) / (1 + tgt*c*sign(d)).
            raw = tgt * equity - units[j] * pj
            sgn = 1.0 if raw > 0 else (-1.0 if raw < 0 else 0.0)
            c = cost_per_side
            if slippage_fn is not None:
                c += float(slippage_fn(assets[j], "buy" if raw > 0 else "sell", abs(raw)))
            delta = raw / (1 + tgt * c * sgn)
            if use_cap:
                vij = Vl[i][j]
                cap = max_participation * vij if isfinite(vij) else 0.0
                if abs(delta) > cap:
                    delta = math.copysign(cap, delta) if delta != 0 else 0.0
                    pend[j] = True
                    capped += 1
                if vij > 0:
                    max_part = max(max_part, abs(delta) / vij)
            if abs(delta) < min_notional:
                if abs(delta) > 0:
                    skipped += 1
                continue
            if slippage_fn is not None:  # re-price at the (possibly capped) actual size
                c = cost_per_side + float(slippage_fn(assets[j], "buy" if delta > 0 else "sell", abs(delta)))
            # Order QUANTITY is fixed at decision time (close price), as a real order is; with a
            # delayed fill the cash leg uses the later price, and a full exit sells exactly the
            # units held (no residual, no accidental short).
            fj = Fl[i][j]
            fp = fj if isfinite(fj) else pj
            qty = delta / pj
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
            fills.append((idx[i] + bar_len, assets[j], notional, pj, fee, fp))
        equity = cash
        for k in rng_a:
            equity += units[k] * p[k]
        eq_out[i] = equity
        w_out[i] = [units[k] * p[k] / equity for k in rng_a]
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
