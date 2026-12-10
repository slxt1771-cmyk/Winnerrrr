"""Combine sub-models + sizing into per-asset target weights (PREREGISTRATION.md §3). Pure.

The output target is the ASSET target (mean of the sub-model weights, 0..1). The portfolio
layer multiplies it by the asset's allocation (0.5 for the 50/50 BTC/ETH split).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from bot.strategy import donchian, sizing

LOOKBACK_DAYS = (20, 30, 60, 90, 150, 250, 360)
BARS_PER_DAY = {"daily": 1, "4h": 6}
BAR_LEN = {"daily": pd.Timedelta(days=1), "4h": pd.Timedelta(hours=4)}


@dataclass(frozen=True)
class StrategyParams:
    lookback_days: tuple[int, ...] = LOOKBACK_DAYS
    vol_target: float = sizing.VOL_TARGET
    variant: str = "daily"  # "daily" or "4h"

    def lookback_bars(self) -> list[int]:
        return [n * BARS_PER_DAY[self.variant] for n in self.lookback_days]


def compute_asset_signals(bars_close: pd.Series, daily_close: pd.Series,
                          params: StrategyParams = StrategyParams()) -> dict:
    """Signals for one asset.

    bars_close : closes of the variant's bars (daily or 4h), labelled by bar start (UTC).
    daily_close: daily closes (labelled by day start), used for sigma_90 in both variants.

    Returns a dict with:
      targets  : DataFrame [target, changed, n_long, sigma] indexed like bars_close
      submodels: {lookback_days: DataFrame(long, stop, changed)}
    """
    sigma_d = sizing.realized_vol(daily_close)
    sigma = sizing.align_daily_to_bars(sigma_d, bars_close.index, BAR_LEN[params.variant])
    w = sizing.submodel_weight_array(sigma.to_numpy(), params.vol_target)

    subs, weight_sum, any_changed, n_long = {}, np.zeros(len(bars_close)), np.zeros(len(bars_close), bool), np.zeros(len(bars_close), int)
    for n_days, n_bars in zip(params.lookback_days, params.lookback_bars(), strict=True):
        sm = donchian.run_submodel(bars_close, n_bars)
        subs[n_days] = sm
        l = sm["long"].to_numpy()
        weight_sum += np.where(l, w, 0.0)
        any_changed |= sm["changed"].to_numpy()
        n_long += l
    targets = pd.DataFrame({
        "target": weight_sum / len(params.lookback_days),
        "changed": any_changed,
        "n_long": n_long,
        "sigma": sigma.to_numpy(),
    }, index=bars_close.index)
    return {"targets": targets, "submodels": subs}
