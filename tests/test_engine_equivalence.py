"""The optimized engine must match the frozen reference implementation on random scenarios,
with every optional feature (caps, slippage, participation, delayed fills) exercised."""
import numpy as np
import pandas as pd
import pytest

from research import engine
from tests import reference_engine as ref


def scenario(seed, n=400):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2020-01-01", periods=n, freq="D", tz="UTC")
    px = pd.DataFrame({a: 100 * np.exp(np.cumsum(rng.normal(0, 0.03, n))) for a in "AB"}, index=idx)
    tgt = pd.DataFrame({a: np.clip(rng.normal(0.4, 0.4, n), 0, 1) * (rng.random(n) > 0.3) for a in "AB"}, index=idx)
    ch = pd.DataFrame({a: rng.random(n) < 0.1 for a in "AB"}, index=idx)
    vol = pd.DataFrame({a: rng.lognormal(10, 1, n) for a in "AB"}, index=idx)
    fp = px * np.exp(rng.normal(0, 0.005, px.shape))
    return idx, px, tgt, ch, vol, fp


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("features", [{}, {"caps": True}, {"slip": True}, {"part": True}, {"delay": True},
                                      {"caps": True, "slip": True, "part": True, "delay": True}])
def test_matches_reference(seed, features):
    idx, px, tgt, ch, vol, fp = scenario(seed)
    kw = dict(alloc={"A": 0.6, "B": 0.6}, cost_per_side=0.004, bar_len=pd.Timedelta(days=1),
              start=idx[0], equity0=1000.0, min_notional=1.0, apply_caps=features.get("caps", False))
    if features.get("slip"):
        kw["slippage_fn"] = lambda a, s, x: 1e-4 * (1 + np.log1p(x / 1000))
    if features.get("part"):
        kw["exec_volume_usd"], kw["max_participation"] = vol, 0.001
    if features.get("delay"):
        kw["fill_prices"] = fp
    a = engine.simulate(px, tgt, ch, **kw)
    b = ref.simulate(px, tgt, ch, **kw)
    np.testing.assert_allclose(a.equity.to_numpy(), b.equity.to_numpy(), rtol=1e-10)
    np.testing.assert_allclose(a.weights.to_numpy(), b.weights.to_numpy(), rtol=1e-9, atol=1e-12)
    assert len(a.fills) == len(b.fills)
    assert a.total_costs == pytest.approx(b.total_costs, rel=1e-10)
    assert (a.skipped_small, a.capped_fills) == (b.skipped_small, b.capped_fills)
