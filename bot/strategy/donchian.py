"""Donchian trend sub-model: a per-lookback long/flat state machine (PREREGISTRATION.md §3.1).

Pure functions, no I/O. The live runner calls `step` once per closed bar; the backtest
calls `run_submodel`, which loops over `step`, so both paths share one implementation.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class SubState:
    long: bool = False
    stop: float = math.nan   # trailing stop; NaN while flat
    entry_price: float = math.nan


def step(state: SubState, close: float, hi: float, lo: float) -> tuple[SubState, bool]:
    """Advance one bar. `hi`/`lo` = highest/lowest close of the last N bars INCLUDING this bar.

    Returns (new_state, changed). If hi/lo are NaN (fewer than N bars of history), a flat
    sub-model stays flat. A long sub-model can't see NaN hi/lo, because history only grows.
    """
    if math.isnan(hi) or math.isnan(lo):
        return state, False
    mid = (hi + lo) / 2.0
    if not state.long:
        if close >= hi:  # close is the N-bar highest close
            return SubState(True, mid, close), True
        return state, False
    # Long: ratchet the stop up (never down), then test the exit on this close.
    stop = max(state.stop, mid)
    if close <= stop:
        return SubState(), True
    return SubState(True, stop, state.entry_price), False


def rolling_hi_lo(closes: pd.Series, n: int) -> tuple[np.ndarray, np.ndarray]:
    """Highest/lowest close over the last n bars including the current one (NaN until n bars)."""
    r = closes.rolling(n, min_periods=n)
    return r.max().to_numpy(), r.min().to_numpy()


def run_submodel(closes: pd.Series, n: int) -> pd.DataFrame:
    """Run one sub-model over a whole series. Returns per-bar long (bool), stop, changed."""
    hi, lo = rolling_hi_lo(closes, n)
    c = closes.to_numpy(dtype=float)
    long_ = np.zeros(len(c), dtype=bool)
    stop = np.full(len(c), np.nan)
    changed = np.zeros(len(c), dtype=bool)
    st = SubState()
    for i in range(len(c)):
        st, ch = step(st, c[i], hi[i], lo[i])
        long_[i], stop[i], changed[i] = st.long, st.stop, ch
    return pd.DataFrame({"long": long_, "stop": stop, "changed": changed}, index=closes.index)


def trades_from_states(closes: pd.Series, long_: pd.Series) -> pd.DataFrame:
    """Round trips (entry/exit at bar closes) from a long/flat series. Open trades are excluded."""
    l = long_.to_numpy()
    prev = np.concatenate([[False], l[:-1]])
    entries = np.flatnonzero(l & ~prev)
    exits = np.flatnonzero(~l & prev)
    rows = []
    for e in entries:
        x = exits[exits > e]
        if len(x) == 0:
            break
        x = x[0]
        rows.append((closes.index[e], closes.index[x], closes.iloc[e], closes.iloc[x]))
    df = pd.DataFrame(rows, columns=["entry_time", "exit_time", "entry_price", "exit_price"])
    df["ret"] = df["exit_price"] / df["entry_price"] - 1 if len(df) else pd.Series(dtype=float)
    return df
