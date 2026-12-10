"""Portfolio simulator: rebalance rules, costs, caps."""
import numpy as np
import pandas as pd

from research import engine


def _frames(n=10, price=100.0):
    idx = pd.date_range("2020-01-01", periods=n, freq="D", tz="UTC")
    closes = pd.DataFrame({"A": np.full(n, price)}, index=idx)
    return idx, closes


def test_needs_trade_rules():
    assert engine.needs_trade(0.5, 0.0, changed=True)
    assert not engine.needs_trade(0.5, 0.45, changed=False)      # 10% drift
    assert engine.needs_trade(0.5, 0.39, changed=False)          # 22% drift
    assert engine.needs_trade(0.0, 0.1, changed=False)
    assert not engine.needs_trade(0.0, 0.0, changed=False)


def test_costs_charged_per_side():
    idx, closes = _frames()
    tgt = pd.DataFrame({"A": [1.0] * 5 + [0.0] * 5}, index=idx)
    ch = pd.DataFrame({"A": [True] + [False] * 4 + [True] + [False] * 4}, index=idx)
    r = engine.simulate(closes, tgt, ch, {"A": 1.0}, 0.01, pd.Timedelta(days=1), idx[0], equity0=1000, apply_caps=False)
    assert abs(r.weights["A"].iloc[0] - 1.0) < 1e-12   # post-fee weight hits target, no leverage
    # buy 1000 notional -> fee ~10, sell ~990 -> fee ~9.9 ; flat price so equity drops by fees only
    assert len(r.fills) == 2
    assert abs(r.equity.iloc[-1] - (1000 - r.total_costs)) < 1e-9
    assert 19 < r.total_costs < 20.1


def test_portfolio_caps():
    idx = pd.date_range("2020-01-01", periods=3, freq="D", tz="UTC")
    closes = pd.DataFrame({"A": [1.0] * 3, "B": [1.0] * 3}, index=idx)
    tgt = pd.DataFrame({"A": [1.0] * 3, "B": [1.0] * 3}, index=idx)
    ch = pd.DataFrame({"A": [True] * 3, "B": [True] * 3}, index=idx)
    r = engine.simulate(closes, tgt, ch, {"A": 0.9, "B": 0.9}, 0.0, pd.Timedelta(days=1), idx[0])
    assert (r.weights.max() <= 0.6 + 1e-9).all()
    assert (r.weights.sum(axis=1) <= 1.0 + 1e-9).all()


def test_min_notional_skips():
    idx, closes = _frames(3)
    tgt = pd.DataFrame({"A": [0.0005] * 3}, index=idx)
    ch = pd.DataFrame({"A": [True] * 3}, index=idx)
    r = engine.simulate(closes, tgt, ch, {"A": 1.0}, 0.0, pd.Timedelta(days=1), idx[0], equity0=1000, min_notional=1.0)
    assert len(r.fills) == 0 and r.skipped_small == 3


def test_participation_cap_carries_remainder():
    idx, closes = _frames(6)
    tgt = pd.DataFrame({"A": [1.0] * 6}, index=idx)
    ch = pd.DataFrame({"A": [True] + [False] * 5}, index=idx)
    vol = pd.DataFrame({"A": [10_000.0] * 6}, index=idx)   # cap = 1% -> $100 per bar
    r = engine.simulate(closes, tgt, ch, {"A": 1.0}, 0.0, pd.Timedelta(days=1), idx[0], equity0=1000,
                        apply_caps=False, exec_volume_usd=vol, max_participation=0.01)
    assert (r.fills["notional"].abs() <= 100 + 1e-9).all()
    assert len(r.fills) == 6 and r.capped_fills == 6        # keeps buying every bar
    assert abs(r.weights["A"].iloc[-1] - 0.6) < 1e-9


def test_slippage_fn_charged():
    idx, closes = _frames(3)
    tgt = pd.DataFrame({"A": [1.0] * 3}, index=idx)
    ch = pd.DataFrame({"A": [True, False, False]}, index=idx)
    r = engine.simulate(closes, tgt, ch, {"A": 1.0}, 0.0, pd.Timedelta(days=1), idx[0], equity0=1000,
                        apply_caps=False, slippage_fn=lambda a, s, n: 0.001)
    assert abs(r.total_costs - r.fills["notional"].abs().sum() * 0.001) < 1e-9


def test_slippage_curve_monotone_and_extrapolates():
    from research.liquidity import SlippageCurve
    c = SlippageCurve([100, 1000, 50000], [5.0, 4.0, 20.0])   # dip is smoothed to non-decreasing
    assert c(50) == c(100) == 5e-4
    assert c(1000) >= c(100)
    assert abs(c(200000) - 20e-4 * 2) < 1e-12               # sqrt(4) x


def test_fill_delay_price_used():
    idx = pd.date_range("2020-01-01", periods=3, freq="D", tz="UTC")
    closes = pd.DataFrame({"A": [100.0, 100.0, 100.0]}, index=idx)
    fills = pd.DataFrame({"A": [110.0, 110.0, 110.0]}, index=idx)   # price moved 10% against us
    tgt = pd.DataFrame({"A": [1.0] * 3}, index=idx)
    ch = pd.DataFrame({"A": [True, False, False]}, index=idx)
    r = engine.simulate(closes, tgt, ch, {"A": 1.0}, 0.0, pd.Timedelta(days=1), idx[0], equity0=1000,
                        apply_caps=False, fill_prices=fills)
    # paid 1000 for 1000/110 units, marked at 100 -> equity ~909
    assert abs(r.equity.iloc[-1] - 1000 / 110 * 100) < 1e-6


def test_delayed_full_exit_leaves_no_residual_or_short():
    idx = pd.date_range("2020-01-01", periods=4, freq="D", tz="UTC")
    closes = pd.DataFrame({"A": [100.0] * 4}, index=idx)
    fills = pd.DataFrame({"A": [100.0, 100.0, 90.0, 90.0]}, index=idx)   # exit fills 10% lower
    tgt = pd.DataFrame({"A": [0.5, 0.5, 0.0, 0.0]}, index=idx)
    ch = pd.DataFrame({"A": [True, False, True, False]}, index=idx)
    r = engine.simulate(closes, tgt, ch, {"A": 1.0}, 0.0, pd.Timedelta(days=1), idx[0], equity0=1000,
                        apply_caps=False, fill_prices=fills)
    assert r.weights["A"].iloc[-1] == 0.0
    assert abs(r.equity.iloc[-1] - 950.0) < 1e-9          # lost 10% on the $500 position


def test_trade_mask_blocks_orders():
    idx, closes = _frames(6)
    tgt = pd.DataFrame({"A": [0.5, 0.5, 0.0, 0.0, 0.5, 0.5]}, index=idx)
    ch = pd.DataFrame({"A": [True, False, True, False, True, False]}, index=idx)
    mask = pd.Series([True, False, False, True, False, True], index=idx)
    r = engine.simulate(closes, tgt, ch, {"A": 1.0}, 0.0, pd.Timedelta(days=1), idx[0], apply_caps=False, trade_mask=mask)
    # day 0 buys; day 2's exit is blocked; day 3 (allowed, target 0, holding) sells; day 4 blocked; day 5 drift-buys
    assert [str(t.date()) for t in r.fills["time"]] == ["2020-01-02", "2020-01-05", "2020-01-07"]
