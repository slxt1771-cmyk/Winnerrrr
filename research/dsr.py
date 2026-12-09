"""Deflated Sharpe Ratio (Bailey & López de Prado, 2014) and Probability of Backtest
Overfitting via CSCV (Bailey, Borwein, López de Prado & Zhu, 2017).

Sharpe ratios here are PER-PERIOD (daily, not annualized), as the formulas require.
"""
from __future__ import annotations

import itertools
import math
from statistics import NormalDist

import numpy as np
import pandas as pd

N01 = NormalDist()
EULER_GAMMA = 0.5772156649015329


def _moments(r: np.ndarray) -> tuple[float, float, float]:
    r = np.asarray(r, float)
    r = r[np.isfinite(r)]
    sd = r.std(ddof=1)
    sr = r.mean() / sd
    z = (r - r.mean()) / r.std(ddof=0)
    skew = float((z ** 3).mean())
    kurt = float((z ** 4).mean())  # non-excess (normal = 3)
    return float(sr), skew, kurt


def sr_std(sr: float, n_obs: int, skew: float, kurt: float) -> float:
    """Std of the Sharpe estimator under non-normal returns (Mertens 2002 / Bailey-LdP)."""
    return math.sqrt(max(1 - skew * sr + (kurt - 1) / 4 * sr ** 2, 1e-12) / (n_obs - 1))


def expected_max_sr(n_trials: int, sr_var: float) -> float:
    """SR0: expected maximum Sharpe among n_trials unskilled strategies (False Strategy Theorem)."""
    if n_trials <= 1:
        return 0.0
    g = EULER_GAMMA
    return math.sqrt(sr_var) * ((1 - g) * N01.inv_cdf(1 - 1 / n_trials)
                                + g * N01.inv_cdf(1 - 1 / (n_trials * math.e)))


def deflated_sharpe(returns, n_trials: int, trial_sr_var: float | None = None) -> dict:
    """DSR = P(true SR > SR0). With no cross-trial Sharpe variance supplied (too few trials to
    estimate it), the estimator's own variance is used as V[SR]. That is the conservative
    convention in common implementations; it is stated in every report."""
    sr, skew, kurt = _moments(returns)
    n = int(np.isfinite(np.asarray(returns, float)).sum())
    sd = sr_std(sr, n, skew, kurt)
    var = trial_sr_var if trial_sr_var is not None else sd ** 2
    sr0 = expected_max_sr(n_trials, var)
    dsr = N01.cdf((sr - sr0) / sd)
    return {"sr_daily": sr, "sr_annual": sr * math.sqrt(365), "sr0_daily": sr0, "skew": skew,
            "kurtosis": kurt, "n_obs": n, "n_trials": n_trials, "dsr": dsr,
            "sr_var_source": "cross-trial" if trial_sr_var is not None else "estimator"}


def pbo_cscv(returns: pd.DataFrame, n_splits: int = 16) -> dict:
    """Probability of Backtest Overfitting via combinatorially symmetric cross-validation.
    `returns`: T x N matrix (rows = periods, columns = configurations)."""
    R = returns.dropna().to_numpy(float)
    T, N = R.shape
    blocks = np.array_split(np.arange(T), n_splits)
    logits = []
    for combo in itertools.combinations(range(n_splits), n_splits // 2):
        is_idx = np.concatenate([blocks[k] for k in combo])
        oos_idx = np.concatenate([blocks[k] for k in range(n_splits) if k not in combo])

        def srs(ix):
            x = R[ix]
            return x.mean(0) / x.std(0, ddof=1)

        best = int(np.argmax(srs(is_idx)))
        oos = srs(oos_idx)
        rank = (oos < oos[best]).sum() + 1  # 1..N
        w = rank / (N + 1)
        logits.append(math.log(w / (1 - w)))
    logits = np.array(logits)
    return {"pbo": float((logits <= 0).mean()), "n_combinations": len(logits),
            "n_configs": N, "median_logit": float(np.median(logits))}
