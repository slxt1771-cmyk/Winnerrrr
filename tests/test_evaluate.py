"""Phase 5 evaluator: no verdict before the pre-registered point, then mechanical STOP/CONTINUE."""
from __future__ import annotations

import numpy as np

from bot.state.store import Store
from reports.evaluate import asset_round_trips, evaluate


def make_db(tmp_path, equity, exits=25, fills=()):
    st = Store(tmp_path / "daily.sqlite")
    for i, e in enumerate(equity):
        ts = f"{(np.datetime64('2026-01-01') + np.timedelta64(i, 'D'))}T00:05:00+00:00"
        st.con.execute("INSERT INTO equity VALUES (?,?,?,?)", (ts, float(e), float(e), "{}"))
    for k in range(exits):
        st.con.execute("INSERT INTO submodel_events VALUES ('t', ?, 'BTC/USD', 20, 'exit', 1, 1)", (f"bar{k}",))
    st.con.commit()
    for f in fills:
        st.record_fill(**f)
    return tmp_path / "daily.sqlite"


def fill(side, qty, price, intended, fee, fee_asset):
    return dict(ts="t", cycle="c", symbol="BTC/USD", side=side, intended_price=intended, order_price=price,
                fill_price=price, qty=qty, notional=qty * price, fee_est=fee, fee_asset=fee_asset,
                liquidity="taker", spread_bps=1.0, requotes=0, client_id="x", broker_id="y")


def rising(n=200, seed=0):
    r = np.random.default_rng(seed).normal(0.001, 0.01, n)
    return 1000 * np.cumprod(1 + r)


def test_no_verdict_before_six_months_and_twenty_trades(tmp_path):
    assert evaluate(make_db(tmp_path / "a", rising(100)))["verdict"] == "NOT_YET"            # too early
    assert evaluate(make_db(tmp_path / "b", rising(200), exits=19))["verdict"] == "NOT_YET"  # too few trades


def test_continue_when_all_criteria_hold(tmp_path):
    res = evaluate(make_db(tmp_path, rising(200)))
    assert res["verdict"] == "CONTINUE" and res["stop_reasons"] == [] and res["net_sharpe"] > 0


def test_stop_on_negative_sharpe_and_drawdown(tmp_path):
    res = evaluate(make_db(tmp_path, rising(200)[::-1]))       # same path, falling
    assert res["verdict"] == "STOP"
    assert any(s.startswith("1. net Sharpe") for s in res["stop_reasons"])
    assert any(s.startswith("2. max drawdown") for s in res["stop_reasons"])


def test_stop_on_costs(tmp_path):
    expensive = [fill("buy", 0.01, 101.0, 100.0, 0.0, "USD"), fill("sell", 0.01, 99.0, 100.0, 0.0, "USD")]
    res = evaluate(make_db(tmp_path, rising(200), fills=expensive))   # 1% slippage per side
    assert res["verdict"] == "STOP" and res["stop_reasons"] == ["3. cost per round trip 2.00% > 1.60%"]


def test_asset_round_trips_with_fee_in_coin():
    import pandas as pd
    f = pd.DataFrame([fill("buy", 0.01, 100, 100, 0.000025, "BTC"), fill("sell", 0.009975, 100, 100, 0.25, "USD"),
                      fill("buy", 0.02, 100, 100, 0.00005, "BTC"), fill("sell", 0.01, 100, 100, 0.25, "USD")])
    f["id"] = range(len(f))
    assert asset_round_trips(f) == {"BTC/USD": 1}               # second position still partly open
