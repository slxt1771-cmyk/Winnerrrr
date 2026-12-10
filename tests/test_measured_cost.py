"""The mechanical half-spread rule (D-018) refuses thin data and computes the prereg formula."""
import numpy as np
import pandas as pd
import pytest

from research.measured_cost import measure


def frame(days, spread=(2.0, 4.0)):
    t0 = pd.Timestamp("2026-01-05", tz="UTC").timestamp()        # unix seconds, like the logger
    ts = t0 + 60.0 * np.arange(int(days * 1440))
    rows = [pd.DataFrame({"ts": ts, "symbol": s, "spread_bps": v}) for s, v in zip(("BTC/USD", "ETH/USD"), spread, strict=True)]
    return pd.concat(rows, ignore_index=True)


def test_eligible_week_uses_formula_and_larger_asset():
    m = measure(frame(7.01))
    assert m["eligible"]
    assert m["assets"]["BTC/USD"]["base_per_side"] == pytest.approx(0.0025 + 1e-4 + 0.0005)
    assert m["portfolio_base_per_side"] == pytest.approx(0.0025 + 2e-4 + 0.0005)   # ETH is wider


def test_short_or_gappy_log_is_not_eligible():
    assert not measure(frame(3))["eligible"]
    df = frame(8)
    t = pd.to_datetime(df.ts, unit="s", utc=True)
    hole = (t.dt.dayofweek == 2) & (t.dt.hour == 5)        # every Wednesday 05:00 missing
    assert not measure(df[~hole])["eligible"]
    assert np.isnan(measure(frame(0.0))["assets"]["BTC/USD"]["half_spread"])
