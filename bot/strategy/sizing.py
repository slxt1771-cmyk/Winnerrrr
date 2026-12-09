"""Volatility-targeted sizing (PREREGISTRATION.md §3.2). Pure functions."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

ANNUALIZATION = 365  # crypto trades every day
VOL_WINDOW = 90
VOL_TARGET = 0.25
WEIGHT_CAP = 1.0     # no leverage


def realized_vol(daily_close: pd.Series, window: int = VOL_WINDOW) -> pd.Series:
    """Annualized std of the last `window` daily log returns, ending at (and including) each day.
    Indexed like `daily_close` (daily bars labelled by start date; value known at that bar's close)."""
    lr = np.log(daily_close).diff()
    return lr.rolling(window, min_periods=window).std(ddof=1) * math.sqrt(ANNUALIZATION)


def align_daily_to_bars(daily_values: pd.Series, bar_index: pd.DatetimeIndex, bar_len: pd.Timedelta) -> pd.Series:
    """For each bar (labelled by start S, decided at S + bar_len), take the value of the most
    recent COMPLETED daily bar. A daily bar D completes at D + 1 day, so the latest completed
    one is floor_day(S + bar_len) - 1 day. Works for daily bars (gives D itself) and 4h bars."""
    key = (bar_index + bar_len).floor("D") - pd.Timedelta(days=1)
    return pd.Series(daily_values.reindex(key).to_numpy(), index=bar_index)


def submodel_weight(sigma: float, target: float = VOL_TARGET, cap: float = WEIGHT_CAP) -> float:
    """Weight of one long sub-model. Bad vol (NaN, inf, <= 0) gives 0: go flat (caller alerts)."""
    if sigma is None or not math.isfinite(sigma) or sigma <= 0:
        return 0.0
    return min(target / sigma, cap)


def submodel_weight_array(sigma: np.ndarray, target: float = VOL_TARGET, cap: float = WEIGHT_CAP) -> np.ndarray:
    """Vectorized version of submodel_weight, with identical semantics."""
    s = np.asarray(sigma, dtype=float)
    ok = np.isfinite(s) & (s > 0)
    out = np.zeros_like(s)
    out[ok] = np.minimum(target / s[ok], cap)
    return out
