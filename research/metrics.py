"""Performance metrics on daily-sampled equity curves (Sharpe uses sqrt(365), rf = 0)."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

ANN = 365


def daily_equity(equity: pd.Series) -> pd.Series:
    """Sample an equity curve (indexed by bar close time) at UTC midnights, so daily and 4h
    variants are compared on the same grid."""
    return equity[equity.index == equity.index.floor("D")]


def max_drawdown(eq: pd.Series) -> float:
    return float((eq / eq.cummax() - 1).min()) if len(eq) else float("nan")


def sharpe(r: pd.Series) -> float:
    r = r.dropna()
    if len(r) < 2 or r.std(ddof=1) == 0:
        return float("nan")
    return float(r.mean() / r.std(ddof=1) * math.sqrt(ANN))


def sortino(r: pd.Series) -> float:
    r = r.dropna()
    dd = math.sqrt((np.minimum(r, 0) ** 2).mean()) if len(r) else 0
    return float(r.mean() / dd * math.sqrt(ANN)) if dd > 0 else float("nan")


def cagr(eq: pd.Series) -> float:
    if len(eq) < 2:
        return float("nan")
    years = (eq.index[-1] - eq.index[0]).total_seconds() / (365.25 * 86400)
    return float((eq.iloc[-1] / eq.iloc[0]) ** (1 / years) - 1) if years > 0 else float("nan")


def window(s, start, end):
    """Slice [start, end] inclusive by close-time index; None means open-ended."""
    m = np.ones(len(s), bool)
    if start is not None:
        m &= s.index >= pd.Timestamp(start, tz="UTC")
    if end is not None:
        m &= s.index <= pd.Timestamp(end, tz="UTC")
    return s[m]


def summarize(eq_daily: pd.Series, weights_daily: pd.DataFrame | None = None,
              fills: pd.DataFrame | None = None, trades: pd.DataFrame | None = None,
              asset_round_trips: int | None = None) -> dict:
    """Metric bundle for one equity curve slice. `trades` = sub-model round trips in the slice."""
    r = eq_daily.pct_change().dropna()
    years = max((eq_daily.index[-1] - eq_daily.index[0]).days / 365.25, 1e-9) if len(eq_daily) > 1 else float("nan")
    out = {
        "start": str(eq_daily.index[0].date()) if len(eq_daily) else None,
        "end": str(eq_daily.index[-1].date()) if len(eq_daily) else None,
        "years": round(years, 2),
        "cagr": cagr(eq_daily),
        "sharpe": sharpe(r),
        "sortino": sortino(r),
        "max_dd": max_drawdown(eq_daily),
        "worst_day": float(r.min()) if len(r) else float("nan"),
        "days_below_-5pct": int((r <= -0.05).sum()),
    }
    if weights_daily is not None and len(weights_daily):
        out["time_in_market"] = float((weights_daily.sum(axis=1) > 1e-9).mean())
        out["avg_exposure"] = float(weights_daily.sum(axis=1).mean())
    if fills is not None:
        f = fills
        if len(eq_daily):
            f = fills[(fills["time"] > eq_daily.index[0]) & (fills["time"] <= eq_daily.index[-1])]
        cost = float(f["cost"].sum())
        out["turnover_per_yr"] = float(f["notional"].abs().sum() / eq_daily.mean() / years) if len(eq_daily) else float("nan")
        out["rebalances_per_yr"] = len(f) / years
        net_pnl = float(eq_daily.iloc[-1] - eq_daily.iloc[0])
        gross_pnl = net_pnl + cost
        out["costs_usd"] = cost
        out["fee_drag_pct_of_gross"] = (cost / gross_pnl) if gross_pnl > 0 else float("nan")
    if trades is not None:
        t = trades
        wins, losses = t[t["ret"] > 0]["ret"], t[t["ret"] <= 0]["ret"]
        out["submodel_trades"] = int(len(t))
        out["submodel_trades_per_yr"] = len(t) / years
        out["win_rate"] = float(len(wins) / len(t)) if len(t) else float("nan")
        out["avg_win_over_avg_loss"] = float(wins.mean() / -losses.mean()) if len(wins) and len(losses) and losses.mean() < 0 else float("nan")
    if asset_round_trips is not None:
        out["asset_round_trips"] = asset_round_trips
    return out


def asset_round_trips(weights: pd.Series) -> int:
    """Count 0 -> >0 -> 0 cycles of one asset's weight."""
    on = (weights > 1e-12).to_numpy()
    return int(((~on[1:]) & on[:-1]).sum())
