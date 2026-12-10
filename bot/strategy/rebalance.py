"""Rebalance decision + portfolio weights (PREREGISTRATION.md §3.2-3.3). Pure; shared by the
backtest engine and the live runner so both apply exactly the same rules."""
from __future__ import annotations

REBALANCE_THRESHOLD = 0.20
MAX_ASSET_WEIGHT = 0.60
MAX_TOTAL_WEIGHT = 1.00


def needs_trade(target: float, current: float, changed: bool, threshold: float = REBALANCE_THRESHOLD) -> bool:
    """Trade if a sub-model changed state, or weight drifted > 20% relative, or we hold a
    position while the target is zero."""
    if changed:
        return True
    if target > 0:
        return abs(target - current) / target > threshold
    return current > 0


def portfolio_weights(asset_targets: dict[str, float], alloc: dict[str, float],
                      apply_caps: bool = True) -> dict[str, float]:
    """alloc x asset target, then the hard caps (per asset <= 60%, total <= 100%)."""
    w = {a: alloc[a] * asset_targets[a] for a in alloc}
    if apply_caps:
        w = {a: min(v, MAX_ASSET_WEIGHT) for a, v in w.items()}
        tot = sum(w.values())
        if tot > MAX_TOTAL_WEIGHT:
            w = {a: v / tot * MAX_TOTAL_WEIGHT for a, v in w.items()}
    return w
