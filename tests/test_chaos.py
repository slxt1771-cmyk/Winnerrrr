"""Chaos test: the full live pipeline against a misbehaving broker, flaky data and random
process restarts. Afterwards the books must balance exactly.

Injected: API errors on any broker call; lost acknowledgements (the order IS placed but the
client sees an error); limit orders that sometimes fill; cancels that are instant, slow (also
slower than the executor waits), fill during the cancel, or partially fill; data outages;
process restarts between loop ticks (fresh Store/RiskManager/Executor on the same files).

Invariants after a clean tail: not halted; expected positions == broker positions; every broker
fill is in the trade log exactly once; no order left unresolved; cash >= 0; exposure <= caps.
"""
from datetime import timedelta

import numpy as np
import pandas as pd
import pytest

from bot.broker.base import OrderStatus, Quote
from bot.broker.sim import SimBroker
from bot.runner import LoopState, expected_bar, tick
from tests.conftest import make_hourly
from tests.test_live import Clock, _book, bars_from


class Chaos(SimBroker):
    def __init__(self, cash, quote_fn, rng):
        super().__init__(cash, quote_fn)
        self.rng, self.on = rng, True

    def _blip(self, what):
        if self.on and self.rng.random() < 0.03:
            raise ConnectionError(f"chaos: {what}")

    # reads
    def get_account(self):
        self._blip("account")
        return super().get_account()

    def get_positions(self):
        self._blip("positions")
        return super().get_positions()

    def get_quote(self, symbol):
        self._blip("quote")
        return super().get_quote(symbol)

    def find_order_by_client_id(self, client_id):
        self._blip("find")
        return super().find_order_by_client_id(client_id)

    def get_order(self, order_id):
        self._blip("get_order")
        o = self.orders[order_id]
        if o["status"] == "pending_cancel":
            o["lag"] -= 1
            if o["lag"] <= 0:
                if o["fill_on_cancel"]:
                    self._fill_rest(order_id)
                else:
                    o["status"] = "canceled"
        return OrderStatus(order_id, o["status"], o["filled_qty"], o["filled_avg_price"])

    # writes
    def _fill_rest(self, oid):
        o = self.orders[oid]
        done = o["filled_qty"]
        o["qty"] -= done                       # SimBroker._fill fills o["qty"]; fill the remainder
        self._fill(oid, o["price"], self.maker_fee)
        o["qty"] += done
        o["filled_qty"] += done

    def _partial(self, oid, frac):
        o = self.orders[oid]
        q, sym = o["qty"] * frac, o["symbol"]
        if o["side"] == "buy":
            self.cash -= q * o["price"]
            self.positions[sym] = self.positions.get(sym, 0.0) + q * (1 - self.maker_fee)
        else:
            q = min(q, self.positions.get(sym, 0.0))
            self.positions[sym] = self.positions.get(sym, 0.0) - q
            self.cash += q * o["price"] * (1 - self.maker_fee)
        o["filled_qty"], o["filled_avg_price"] = q, o["price"]

    def submit_limit(self, symbol, side, qty, price, client_id):
        self._blip("submit_limit")
        oid = self._new(symbol, side, qty, "limit", price, client_id)
        self.orders[oid]["fill_on_cancel"] = False
        if self.on and self.rng.random() < 0.3:
            self._fill(oid, price, self.maker_fee)
        if self.on and self.rng.random() < 0.03:
            raise ConnectionError("chaos: ack lost after the order was placed")
        return oid

    def submit_market(self, symbol, side, qty, client_id):
        self._blip("submit_market")
        oid = super().submit_market(symbol, side, qty, client_id)
        if self.on and self.rng.random() < 0.03:
            raise ConnectionError("chaos: ack lost after the order was placed")
        return oid

    def cancel(self, order_id):
        o = self.orders[order_id]
        if self.on and self.rng.random() < 0.03:
            return                             # cancel request lost (AlpacaBroker swallows errors)
        if o["status"] != "new":
            return
        r = self.rng.random() if self.on else 0.0
        if r < 0.4:
            o["status"] = "canceled"
        else:
            if r < 0.6:
                self._partial(order_id, 0.5)
            # half settle in a few polls, half outlast the executor's 30-poll wait
            lag = int(self.rng.integers(1, 6)) if self.rng.random() < 0.5 else int(self.rng.integers(32, 60))
            o.update(status="pending_cancel", lag=lag,
                     fill_on_cancel=bool(self.rng.random() < 0.3))


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_chaos_books_balance(tmp_path, seed):
    rng = np.random.default_rng(seed)
    assets = {"BTC/USD": make_hourly(700, seed=seed + 20), "ETH/USD": make_hourly(700, seed=seed + 40) * 0.05}
    start = assets["BTC/USD"].index[0] + pd.Timedelta(days=420)
    clock = Clock(start.floor("D").to_pydatetime())
    px, chaos_data = {}, {"on": True}

    def data_fn(syms):
        if chaos_data["on"] and rng.random() < 0.1:
            raise ConnectionError("chaos: coinbase down")
        bars = bars_from(assets, upto=pd.Timestamp(clock()).floor("h"))
        for a in bars:
            px[a] = float(bars[a]["daily"]["close"].iloc[-1])
        return bars

    chaos_data["on"] = False
    data_fn(None)
    chaos_data["on"] = True
    broker = Chaos(1000, lambda s: Quote(px[s] * 0.9999, px[s] * 1.0001, clock()), rng)
    bk, loop, restarts = _book(tmp_path, broker, clock), LoopState(), 0

    def fake_alert(level, msg):
        pass
    fake_alert.heartbeat = lambda: None
    bk.alert = fake_alert

    days, clean_tail = 70, 5
    for d in range(days):
        if d == days - clean_tail:
            broker.on, chaos_data["on"] = False, False
            for o in broker.orders.values():  # let slow cancels finish
                if o["status"] == "pending_cancel":
                    o["lag"] = 1
        day0 = pd.Timestamp(clock()).floor("D") + pd.Timedelta(days=1)
        clock.t = (day0 + pd.Timedelta(minutes=2)).to_pydatetime()
        target = str(expected_bar("daily", clock()))
        for _ in range(200):
            tick([bk], clock(), loop, data_fn, lambda: 0.0, sleep=clock.sleep)
            if bk.store.get("last_bar") == target or bk.risk.halted:
                break
            if rng.random() < 0.15:                       # process restart
                bk.store.close()
                bk = _book(tmp_path, broker, clock)
                bk.alert = fake_alert
                loop, restarts = LoopState(), restarts + 1
            clock.t = max(clock(), loop.retry_after.get(bk.name, clock())) + timedelta(seconds=30)
        assert not bk.risk.halted, (tmp_path / "t.HALT").read_text()
        assert bk.store.get("last_bar") == target, f"day {d} never processed"

    st = bk.store
    exp, pos = st.expected_positions(), broker.get_positions()
    for a in set(exp) | set(pos):
        assert exp.get(a, 0.0) == pytest.approx(pos.get(a, 0.0), rel=1e-9, abs=1e-12), a
    logged = {}
    for f in st.fills():
        logged[f["broker_id"]] = logged.get(f["broker_id"], 0.0) + f["qty"]
    for oid, o in broker.orders.items():
        assert logged.get(oid, 0.0) == pytest.approx(o["filled_qty"], abs=1e-12), f"{oid} {o['status']}"
    assert st.unresolved_orders() == []
    assert broker.cash >= -1e-6
    eq = broker.get_account().equity
    assert sum(q * px[a] for a, q in pos.items()) <= eq * 1.0 + 1e-6
    assert restarts > 0 and len(st.fills()) > 10
