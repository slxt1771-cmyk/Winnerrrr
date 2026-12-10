"""Mandatory tests 1 (no lookahead), 3 (stop monotonicity), 4 (sizing), 5 (parity, strategy layer)."""
import math

import numpy as np
import pandas as pd
import pytest

from bot.data.historical import aggregate
from bot.strategy import donchian, sizing
from bot.strategy.signals import StrategyParams, compute_asset_signals


def _signals(hourly, variant, cut=None):
    h = hourly if cut is None else hourly[hourly.index < cut]
    d = aggregate(h, "1D")
    b = d if variant == "daily" else aggregate(h, "4h")
    return compute_asset_signals(b["close"], d["close"], StrategyParams(variant=variant))


@pytest.mark.parametrize("variant", ["daily", "4h"])
def test_no_lookahead_truncation_and_absurd_future(hourly, variant):
    full = _signals(hourly, variant)["targets"]
    rng = np.random.default_rng(1)
    for _ in range(5):
        day = pd.Timestamp(hourly.index[0].floor("D")) + pd.Timedelta(days=int(rng.integers(400, 850)))
        trunc = _signals(hourly, variant, cut=day)["targets"]
        common = trunc.index
        pd.testing.assert_frame_equal(full.loc[common], trunc, check_freq=False)
        # absurd future: multiply all prices after `day` by 50 -> nothing before `day` changes
        h2 = hourly.copy()
        h2.loc[h2.index >= day, ["open", "high", "low", "close"]] *= 50
        absurd = _signals(h2, variant)["targets"]
        pd.testing.assert_frame_equal(absurd.loc[common], trunc, check_freq=False)


def test_sigma_alignment_uses_only_completed_days(hourly):
    d = aggregate(hourly, "1D")
    sig_d = sizing.realized_vol(d["close"])
    b4 = aggregate(hourly, "4h")
    s4 = sizing.align_daily_to_bars(sig_d, b4.index, pd.Timedelta(hours=4))
    day = d.index[200]
    # 4h bars of `day` that close before midnight see the PREVIOUS day's sigma
    for hr in (0, 4, 8, 12, 16):
        assert s4.loc[day + pd.Timedelta(hours=hr)] == sig_d.loc[day - pd.Timedelta(days=1)]
    # the 20:00 bar closes at midnight, when `day` is complete
    assert s4.loc[day + pd.Timedelta(hours=20)] == sig_d.loc[day]
    sd = sizing.align_daily_to_bars(sig_d, d.index, pd.Timedelta(days=1))
    assert sd.loc[day] == sig_d.loc[day]


def test_stop_never_decreases_while_long(hourly):
    d = aggregate(hourly, "1D")["close"]
    for n in (20, 60, 150):
        sm = donchian.run_submodel(d, n)
        stop = sm["stop"].to_numpy(); long_ = sm["long"].to_numpy()
        for i in range(1, len(d)):
            if long_[i] and long_[i - 1]:
                assert stop[i] >= stop[i - 1]
        assert np.isnan(stop[~long_]).all()


def test_entry_exit_rules_small_example():
    c = pd.Series([1, 2, 3, 4, 3.6, 3.4, 2.4, 5.0], index=pd.date_range("2020", periods=8, tz="UTC"))
    sm = donchian.run_submodel(c, 3)
    # bar 2 (close 3) is the 3-bar high -> long, stop = mid(3,1)=2
    assert sm["long"].tolist() == [False, False, True, True, True, False, False, True]
    assert sm.loc[c.index[2], "stop"] == 2.0
    assert sm.loc[c.index[3], "stop"] == 3.0          # mid(4,2)
    assert sm.loc[c.index[4], "stop"] == 3.5          # window [3,4,3.6] -> (4+3)/2
    # bar 5: window [4,3.6,3.4] -> stop 3.7, close 3.4 <= 3.7 -> exit
    assert sm.loc[c.index[5], "changed"] and not sm.loc[c.index[5], "long"]
    assert sm.loc[c.index[7], "stop"] == pytest.approx(3.7)   # re-entry: mid(5, 2.4)


def test_step_matches_run_submodel(hourly):
    """Parity: incremental live-style stepping == whole-series backtest path."""
    d = aggregate(hourly, "1D")["close"]
    for n in (5, 30, 90):
        sm = donchian.run_submodel(d, n)
        st = donchian.SubState()
        for i in range(len(d)):
            w = d.iloc[max(0, i - n + 1): i + 1]
            hi, lo = (w.max(), w.min()) if len(w) == n else (math.nan, math.nan)
            st, ch = donchian.step(st, d.iloc[i], hi, lo)
            assert st.long == sm["long"].iloc[i] and ch == sm["changed"].iloc[i]
            assert (math.isnan(st.stop) and math.isnan(sm["stop"].iloc[i])) or st.stop == sm["stop"].iloc[i]


def test_sizing_caps_and_bad_vol():
    assert sizing.submodel_weight(0.10) == 1.0             # 0.25/0.10 capped at 1
    assert sizing.submodel_weight(0.50) == 0.5
    for bad in (0.0, -1.0, math.nan, math.inf, None):
        assert sizing.submodel_weight(bad) == 0.0
    arr = sizing.submodel_weight_array(np.array([0.1, 0.5, 0.0, np.nan, np.inf]))
    assert arr.tolist() == [1.0, 0.5, 0.0, 0.0, 0.0]


def test_asset_target_bounded(hourly):
    t = _signals(hourly, "daily")["targets"]
    assert (t["target"] >= 0).all() and (t["target"] <= 1.0).all()
    assert (t["n_long"] <= 7).all()
