"""Fuzz the simulator with random markets and targets; core invariants must always hold."""
import numpy as np
import pandas as pd
import pytest

from research import engine


@pytest.mark.parametrize("seed", range(40))
def test_engine_invariants(seed):
    rng = np.random.default_rng(seed)
    n = int(rng.integers(50, 300))
    idx = pd.date_range("2020-01-01", periods=n, freq="D", tz="UTC")
    vol = rng.uniform(0.01, 0.15)                         # up to crash-level daily volatility
    px = pd.DataFrame({a: 100 * np.exp(np.cumsum(rng.normal(0, vol, n))) for a in "AB"}, index=idx)
    tgt = pd.DataFrame({a: rng.uniform(0, 1.2, n) * (rng.random(n) > 0.4) for a in "AB"}, index=idx)
    ch = pd.DataFrame({a: rng.random(n) < 0.2 for a in "AB"}, index=idx)
    fp = px * np.exp(rng.normal(0, vol / 3, px.shape)) if seed % 2 else None
    r = engine.simulate(px, tgt, ch, {"A": 0.5, "B": 0.5}, float(rng.uniform(0, 0.02)), pd.Timedelta(days=1),
                        idx[0], equity0=1000.0, min_notional=1.0, fill_prices=fp)
    w = r.weights.to_numpy()
    assert (r.equity > 0).all()
    assert (w >= -1e-12).all(), "never short"
    cash_share = 1 - w.sum(axis=1)
    assert (cash_share >= -1e-9).all(), "fees/delays never create leverage"
    assert (r.fills["cost"] >= 0).all()
