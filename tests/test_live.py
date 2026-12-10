"""Mandatory tests 5 (backtest/live parity), 6 (risk manager), 7 (restart recovery),
8 (reconciliation with fee-in-coin), plus runner/executor behaviour."""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from bot.broker.base import AssetRules, Quote
from bot.broker.sim import SimBroker
from bot.data.historical import aggregate, fill_hourly_gaps
from bot.execution.executor import Executor
from bot.risk.manager import RiskManager
from bot.runner import Book, compute_targets, expected_bar, run_cycle
from bot.state.store import Store
from bot.strategy.signals import BAR_LEN, StrategyParams, compute_asset_signals
from tests.conftest import make_hourly

UTC = timezone.utc


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += timedelta(seconds=s)


def bars_from(hourly_by_sym, upto=None):
    out = {}
    for s, h in hourly_by_sym.items():
        if upto is not None:
            h = h[h.index < upto]
        f = fill_hourly_gaps(h)
        out[s] = {"daily": aggregate(f, "1D"), "4h": aggregate(f, "4h")}
    return out


@pytest.fixture
def two_assets():
    return {"BTC/USD": make_hourly(900, seed=3), "ETH/USD": make_hourly(900, seed=4) * 0.05}


# ---------------------------------------------------------------- 5. parity

@pytest.mark.parametrize("variant", ["daily", "4h"])
def test_live_targets_match_backtest(two_assets, variant):
    full = bars_from(two_assets)
    alloc = {"BTC/USD": 0.5, "ETH/USD": 0.5}
    key = "daily" if variant == "daily" else "4h"
    sig = {a: compute_asset_signals(full[a][key]["close"], full[a]["daily"]["close"], StrategyParams(variant=variant))
           for a in alloc}
    idx = full["BTC/USD"][key].index
    for label in idx[[400 * (6 if variant == "4h" else 1), -50, -1]]:
        # live: only data available at that bar's close
        cut = label + BAR_LEN[variant]
        live = compute_targets(bars_from(two_assets, upto=cut), list(alloc), alloc, variant, label)
        for a in alloc:
            back = alloc[a] * sig[a]["targets"]["target"].loc[label]
            assert live["weights"][a] == pytest.approx(back, abs=1e-12)


def test_expected_bar():
    now = datetime(2026, 12, 10, 0, 2, tzinfo=UTC)
    assert expected_bar("daily", now) == pd.Timestamp("2026-12-09", tz="UTC")
    assert expected_bar("4h", now) == pd.Timestamp("2026-12-09 20:00", tz="UTC")
    assert expected_bar("4h", datetime(2026, 12, 10, 9, 0, tzinfo=UTC)) == pd.Timestamp("2026-12-10 04:00", tz="UTC")


# ---------------------------------------------------------------- 6. risk manager

def test_each_kill_switch_halts_and_persists(tmp_path):
    clock = Clock(datetime(2026, 1, 1, tzinfo=UTC))
    cases = [
        lambda r: r.check_equity(70, 100, 100),                      # 30% drawdown
        lambda r: r.check_equity(94, 94, 100),                       # 6% daily loss
        lambda r: [r.record_rejection("x") for _ in range(3)][-1],   # rejection loop
        lambda r: r.check_quote_fresh(clock.t - timedelta(minutes=6)),
        lambda r: r.check_bar_present(pd.Timestamp("2026-01-02"), pd.Timestamp("2026-01-01")),
        lambda r: r.check_reconciliation({"BTC/USD": 1.0}, {"BTC/USD": 0.9}),
    ]
    for i, trigger in enumerate(cases):
        f = tmp_path / f"halt{i}"
        r = RiskManager(f, clock=clock)
        assert not r.halted
        assert trigger(r)
        assert r.halted
        assert RiskManager(f, clock=clock).halted          # survives "restart"


def test_no_false_halts(tmp_path):
    clock = Clock(datetime(2026, 1, 1, tzinfo=UTC))
    r = RiskManager(tmp_path / "h", clock=clock)
    assert not r.check_equity(80, 100, 82)                   # 20% DD, 2.4% day
    r.record_rejection("a"); clock.sleep(11 * 60); r.record_rejection("b"); r.record_rejection("c")
    assert not r.halted                                      # only 2 within 10 min
    assert not r.check_quote_fresh(clock.t - timedelta(minutes=4))


def test_halt_allows_exits_only(tmp_path):
    r = RiskManager(tmp_path / "h")
    r.halt("test")
    assert not r.approve_order("buy", 1, 1, 100, 100, {"A": 0.1}).ok
    assert r.approve_order("sell", 1, 1, 100, 100, {"A": 0.0}).ok


def test_order_sanity(tmp_path):
    r = RiskManager(tmp_path / "h")
    assert not r.approve_order("buy", 1.2, 1.0, 100, 100, {"A": 0.1}).ok     # >1.1x size
    assert not r.approve_order("buy", 1.0, 1.0, 102, 100, {"A": 0.1}).ok     # >1% from mid
    assert not r.approve_order("buy", 1.0, 1.0, 100, 100, {"A": 0.7}).ok     # per-asset cap
    assert not r.approve_order("buy", 1.0, 1.0, 100, 100, {"A": 0.55, "B": 0.5}).ok
    assert r.approve_order("buy", 1.0, 1.0, 100, 100, {"A": 0.5, "B": 0.5}).ok


# ---------------------------------------------------------------- executor

def quote_fn_factory(prices, clock):
    return lambda s: Quote(bid=prices[s] * 0.9999, ask=prices[s] * 1.0001, ts=clock())


def test_executor_limit_then_market_fallback(tmp_path):
    clock = Clock(datetime(2026, 1, 1, tzinfo=UTC))
    prices = {"BTC/USD": 50000.0}
    b = SimBroker(1000, quote_fn_factory(prices, clock), fill_limits=False)
    store = Store(tmp_path / "s.sqlite")
    ex = Executor(b, RiskManager(tmp_path / "h", clock=clock), store, clock=clock, sleep=clock.sleep)
    res = ex.rebalance("BTC/USD", 0.01, 50000.0, "c1", {"BTC/USD": 0.5})
    assert res.status == "done" and res.filled_qty == pytest.approx(0.01)
    f = store.fills()
    assert len(f) == 1 and f[0]["liquidity"] == "taker"
    assert f[0]["fee_asset"] == "BTC"
    assert clock.t - datetime(2026, 1, 1, tzinfo=UTC) >= timedelta(minutes=30)   # waited the passive window
    assert b.positions["BTC/USD"] == pytest.approx(0.01 * (1 - b.taker_fee))


def test_executor_maker_fill(tmp_path):
    clock = Clock(datetime(2026, 1, 1, tzinfo=UTC))
    b = SimBroker(1000, quote_fn_factory({"BTC/USD": 50000.0}, clock), fill_limits=True)
    store = Store(tmp_path / "s.sqlite")
    res = Executor(b, RiskManager(tmp_path / "h", clock=clock), store, clock=clock, sleep=clock.sleep) \
        .rebalance("BTC/USD", 0.01, 50000.0, "c1", {"BTC/USD": 0.5})
    assert res.status == "done" and store.fills()[0]["liquidity"] == "maker"


def test_executor_skips_below_minimum(tmp_path):
    clock = Clock(datetime(2026, 1, 1, tzinfo=UTC))
    rules = AssetRules(min_order_size=0.001, min_trade_increment=1e-6, price_increment=0.01)
    b = SimBroker(1000, quote_fn_factory({"BTC/USD": 50000.0}, clock), rules=rules)
    res = Executor(b, RiskManager(tmp_path / "h"), Store(tmp_path / "s.sqlite"), clock=clock, sleep=clock.sleep) \
        .rebalance("BTC/USD", 0.0005, 50000.0, "c1", {"BTC/USD": 0.1})
    assert res.status == "skipped" and not b.orders


def test_rejection_loop_halts(tmp_path):
    clock = Clock(datetime(2026, 1, 1, tzinfo=UTC))
    b = SimBroker(1000, quote_fn_factory({"BTC/USD": 50000.0}, clock), reject_all=True)
    risk = RiskManager(tmp_path / "h", clock=clock)
    res = Executor(b, risk, Store(tmp_path / "s.sqlite"), clock=clock, sleep=clock.sleep) \
        .rebalance("BTC/USD", 0.01, 50000.0, "c1", {"BTC/USD": 0.5})
    assert res.status == "rejected" and risk.halted


# ---------------------------------------------------------------- 7. restart recovery + 8. reconciliation

def _book(tmp_path, broker, clock, name="t"):
    store = Store(tmp_path / f"{name}.sqlite")
    risk = RiskManager(tmp_path / f"{name}.HALT", clock=clock)
    bk = Book(name, "daily", ["BTC/USD", "ETH/USD"], {"BTC/USD": 0.5, "ETH/USD": 0.5}, broker, store, risk,
              alert=lambda lvl, m: None)
    bk.executor = Executor(broker, risk, store, clock=clock, sleep=clock.sleep)
    return bk


def _run_days(tmp_path, two_assets, days, broker=None, clock=None, name="t"):
    start = two_assets["BTC/USD"].index[0] + pd.Timedelta(days=500)
    clock = clock or Clock(start.to_pydatetime())
    last_px = {}

    def data_fn(assets):
        bars = bars_from(two_assets, upto=pd.Timestamp(clock()).floor("h"))
        for a in assets:
            last_px[a] = float(bars[a]["daily"]["close"].iloc[-1])
        return bars

    data_fn(["BTC/USD", "ETH/USD"])
    broker = broker or SimBroker(1000, lambda s: Quote(last_px[s] * 0.9999, last_px[s] * 1.0001, clock()))
    bk = _book(tmp_path, broker, clock, name)
    statuses = []
    for _ in range(days):
        clock.t = (pd.Timestamp(clock()).floor("D") + pd.Timedelta(days=1, minutes=2)).to_pydatetime()
        statuses.append(run_cycle(bk, clock(), data_fn, sleep=clock.sleep))
    return bk, broker, clock, statuses, data_fn


def test_runner_trades_without_false_mismatch_halts(tmp_path, two_assets):
    bk, broker, clock, statuses, _ = _run_days(tmp_path, two_assets, 120)
    assert not bk.risk.halted, (tmp_path / "t.HALT").read_text() if bk.risk.halted else ""
    assert len(bk.store.fills()) > 0                          # it traded, fees taken in coin
    assert all(s.startswith("processed") for s in statuses)


def test_restart_recovers_state_and_open_orders(tmp_path, two_assets):
    bk, broker, clock, _, data_fn = _run_days(tmp_path, two_assets, 60)
    before = (bk.store.get("submodels"), bk.store.get("ledger"), bk.store.get("last_bar"))
    # simulate a crash mid-cycle: an order was submitted and filled at the broker but the
    # process died before recording it
    q = broker.get_quote("BTC/USD")
    bk.store.record_order_intent("crash-1", "BTC/USD", "buy", "limit", 0.001, q.bid, "crash")
    broker.fill_limits = True
    broker.submit_limit("BTC/USD", "buy", 0.001, q.bid, "crash-1")
    broker.fill_limits = False
    bk.store.close()
    # restart: fresh objects on the same files
    bk2 = _book(tmp_path, broker, clock)
    assert (bk2.store.get("submodels"), bk2.store.get("ledger"), bk2.store.get("last_bar")) == before
    clock.t = (pd.Timestamp(clock()).floor("D") + pd.Timedelta(days=1, minutes=2)).to_pydatetime()
    status = run_cycle(bk2, clock(), data_fn, sleep=clock.sleep)
    assert status.startswith("processed")
    assert not bk2.risk.halted                                 # recovered fill was reconciled
    assert any(f["client_id"] == "crash-1" for f in bk2.store.fills())


def test_unknown_position_change_halts(tmp_path, two_assets):
    bk, broker, clock, _, data_fn = _run_days(tmp_path, two_assets, 30)
    broker.positions["BTC/USD"] = broker.positions.get("BTC/USD", 0.0) + 0.05   # someone traded manually
    clock.t = (pd.Timestamp(clock()).floor("D") + pd.Timedelta(days=1, minutes=2)).to_pydatetime()
    run_cycle(bk, clock(), data_fn, sleep=clock.sleep)
    assert bk.risk.halted and "mismatch" in (tmp_path / "t.HALT").read_text()


def test_missing_bar_halts_after_retries(tmp_path, two_assets):
    bk, broker, clock, _, data_fn = _run_days(tmp_path, two_assets, 5)
    clock.t = (pd.Timestamp(clock()).floor("D") + pd.Timedelta(days=1, minutes=2)).to_pydatetime()
    stale = data_fn(["BTC/USD", "ETH/USD"])
    stale = {a: {k: v.iloc[:-1] for k, v in d.items()} for a, d in stale.items()}
    status = run_cycle(bk, clock(), lambda assets: stale, sleep=clock.sleep)
    assert status.startswith("halted") and bk.risk.halted


def test_weekly_report_builds(tmp_path, two_assets):
    from reports.make_report import build
    bk, broker, clock, _, _ = _run_days(tmp_path, two_assets, 40)
    text = build(tmp_path / "t.sqlite", days=400, now=clock())
    assert "Equity" in text and "Fills:" in text and "Not halted." in text
    assert "Closed sub-model trades so far:" in text


def test_weekly_report_summary_and_missing_db(tmp_path, two_assets):
    from reports.make_report import build, summary
    bk, broker, clock, _, _ = _run_days(tmp_path, two_assets, 40)
    s = summary(build(tmp_path / "t.sqlite", days=400, now=clock()))
    assert s.startswith("Weekly: Equity:") and "Drawdown" in s and s.endswith("Not halted.") and "**" not in s
    missing = tmp_path / "never_ran.sqlite"
    assert "No state database" in build(missing) and not missing.exists()


def test_executor_zero_min_order_size_reports_done(tmp_path):
    clock = Clock(datetime(2026, 1, 1, tzinfo=UTC))
    rules = AssetRules(min_order_size=0.0, min_trade_increment=1e-9, price_increment=0.01)
    b = SimBroker(1000, quote_fn_factory({"BTC/USD": 50000.0}, clock), fill_limits=True, rules=rules)
    res = Executor(b, RiskManager(tmp_path / "h", clock=clock), Store(tmp_path / "s.sqlite"),
                   clock=clock, sleep=clock.sleep).rebalance("BTC/USD", 0.01, 50000.0, "c1", {"BTC/USD": 0.5})
    assert res.status == "done" and len(b.orders) == 1


def test_fee_activities_idempotent(tmp_path):
    s = Store(tmp_path / "f.sqlite")
    rows = [{"id": "a1", "net_amount": "-0.25"}, {"id": "a2", "net_amount": "-0.10"}]
    assert s.record_fee_activities(rows) == 2
    assert s.record_fee_activities(rows) == 0


def test_alert_dedupe(tmp_path):
    from bot.monitor.alerts import Alerter
    a = Alerter("t", topic="", heartbeat_url="", heartbeat_file=tmp_path / "hb")
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    a("error", "boom", now=t0)
    a("error", "boom", now=t0 + timedelta(minutes=5))       # suppressed
    a("critical", "HALT: x", now=t0 + timedelta(minutes=5))
    a("critical", "HALT: x", now=t0 + timedelta(minutes=6))  # criticals always sent
    a("error", "boom", now=t0 + timedelta(minutes=31))      # window passed
    assert [lvl for lvl, _ in a.sent] == ["error", "critical", "critical", "error"]


@pytest.mark.parametrize("seed", [11, 12, 13])
def test_runner_fuzz_no_false_halts(tmp_path, seed):
    """Random markets through the full live pipeline: positions always reconcile, cash never
    goes negative, and no kill switch fires on a calm synthetic market."""
    assets = {"BTC/USD": make_hourly(700, seed=seed), "ETH/USD": make_hourly(700, seed=seed + 100) * 0.05}
    bk, broker, clock, statuses, _ = _run_days(tmp_path, assets, 80, name=f"f{seed}")
    assert all(s.startswith("processed") for s in statuses)
    assert broker.cash >= -1e-6
    assert bk.store.get("ledger") == broker.get_positions()
    if bk.risk.halted:  # only a genuine equity kill switch is acceptable here
        assert "drawdown" in bk.risk.halt_file.read_text() or "daily loss" in bk.risk.halt_file.read_text()


def test_alpaca_client_id_lookup_only_none_on_404():
    """Crash recovery must not mark an order never_submitted because of a network blip."""
    from bot.broker.alpaca import AlpacaBroker

    class Err(Exception):
        def __init__(self, code):
            super().__init__(f"http {code}")
            self.status_code = code

    class Trading:
        def __init__(self, code):
            self.code = code

        def get_order_by_client_id(self, cid):
            raise Err(self.code)

    b = AlpacaBroker.__new__(AlpacaBroker)  # skip the network-touching constructor
    b.trading = Trading(404)
    assert b.find_order_by_client_id("x") is None
    for code in (500, 503, None):
        b.trading = Trading(code)
        with pytest.raises(Err):
            b.find_order_by_client_id("x")


def _exec_setup(tmp_path, **sim_kw):
    clock = Clock(datetime(2026, 1, 1, tzinfo=UTC))
    b = SimBroker(1000, quote_fn_factory({"BTC/USD": 50000.0}, clock), fill_limits=False, **sim_kw)
    store = Store(tmp_path / "s.sqlite")
    ex = Executor(b, RiskManager(tmp_path / "h", clock=clock), store, clock=clock, sleep=clock.sleep)
    return clock, b, store, ex


def test_fill_during_pending_cancel_is_not_double_bought(tmp_path):
    """Order fills while its cancel is pending: the executor must see that and not buy again."""
    _, b, _, ex = _exec_setup(tmp_path, cancel_lag=3, fill_during_cancel=True)
    res = ex.rebalance("BTC/USD", 0.01, 50000.0, "c1", {"BTC/USD": 0.5})
    bought = sum(o["filled_qty"] for o in b.orders.values() if o["side"] == "buy")
    assert res.status == "done" and abs(bought - 0.01) < 1e-12
    assert abs(res.filled_qty - 0.01) < 1e-12 and len(b.orders) == 1


def test_unconfirmed_cancel_stops_and_recovery_books_once(tmp_path):
    from bot.execution.executor import recover_unresolved_orders
    _, b, store, ex = _exec_setup(tmp_path, cancel_lag=10_000, fill_during_cancel=True)
    res = ex.rebalance("BTC/USD", 0.01, 50000.0, "c1", {"BTC/USD": 0.5})
    assert res.status == "blocked" and res.filled_qty == 0 and len(b.orders) == 1  # no market fallback
    assert len(store.unresolved_orders()) == 1
    with pytest.raises(RuntimeError):            # still pending: recovery refuses to guess
        recover_unresolved_orders(b, store, sleep=lambda s: None)
    b.orders["sim-1"]["lag"] = 1                 # now the pending cancel resolves (as a fill)
    changes = recover_unresolved_orders(b, store, sleep=lambda s: None)
    assert abs(changes["BTC/USD"] - 0.01 * (1 - b.maker_fee)) < 1e-12
    assert store.unresolved_orders() == [] and recover_unresolved_orders(b, store, sleep=lambda s: None) == {}


@pytest.fixture(scope="module")
def run200(tmp_path_factory):
    """One 200-day simulated runner session shared by the read-only tests below (~7 s each)."""
    two = {"BTC/USD": make_hourly(900, seed=3), "ETH/USD": make_hourly(900, seed=4) * 0.05}
    bk, broker, clock, _, _ = _run_days(tmp_path_factory.mktemp("run200"), two, 200)
    return two, bk, broker, clock


def test_live_equity_matches_backtest_engine(run200):
    """5b. P&L parity, not just target parity: the live pipeline (executor, taker fills at the
    quote, Alpaca-style fee in coin on buys / USD on sells, ledger) must track the research
    engine's equity path when the engine is charged taker fee + half-spread per side."""
    import numpy as np

    from research import engine
    days = 200
    two_assets, bk, broker, clock = run200
    live = np.array([r["equity"] for r in bk.store.con.execute("SELECT equity FROM equity ORDER BY ts")])
    assert len(bk.store.fills()) > 20 and not bk.risk.halted
    bars = bars_from(two_assets, upto=pd.Timestamp(clock()).floor("h"))
    alloc = {"BTC/USD": 0.5, "ETH/USD": 0.5}
    sig = {a: compute_asset_signals(bars[a]["daily"]["close"], bars[a]["daily"]["close"], StrategyParams())["targets"]
           for a in alloc}
    closes = pd.concat({a: bars[a]["daily"]["close"] for a in alloc}, axis=1)
    start = (two_assets["BTC/USD"].index[0] + pd.Timedelta(days=500)).floor("D")
    cps = broker.taker_fee + 0.0001  # sim quotes are mid ± 1 bp
    res = engine.simulate(closes, pd.DataFrame({a: s["target"] for a, s in sig.items()}),
                          pd.DataFrame({a: s["changed"] for a, s in sig.items()}), alloc, cps, BAR_LEN["daily"],
                          start=start)
    eng = res.equity.to_numpy()
    assert len(eng) == len(live) == days
    assert np.max(np.abs(live / eng - 1)) < 1e-3   # measured: ~2e-4


def test_sim_snapshot_restore_keeps_open_orders_and_ids(tmp_path):
    """Shadow (sim) books must survive a restart mid-order: recovery can still find the open
    order, and new order ids never collide with old ones."""
    import json

    from bot.execution.executor import recover_unresolved_orders
    _, b, store, ex = _exec_setup(tmp_path, cancel_lag=10_000)
    res = ex.rebalance("BTC/USD", 0.01, 50000.0, "c1", {"BTC/USD": 0.5})
    assert res.status == "blocked" and len(store.unresolved_orders()) == 1
    snap = json.loads(json.dumps(b.snapshot()))           # must round-trip through the store's JSON
    clock2 = Clock(datetime(2026, 1, 1, 1, tzinfo=UTC))
    b2 = SimBroker(0, quote_fn_factory({"BTC/USD": 50000.0}, clock2), cancel_lag=1)
    b2.restore(snap)
    assert b2.cash == b.cash and list(b2.orders) == ["sim-1"]
    b2.orders["sim-1"]["lag"] = 1
    recover_unresolved_orders(b2, store, sleep=lambda s: None)                  # no KeyError; order settles as canceled
    assert store.unresolved_orders() == []
    assert b2.submit_market("BTC/USD", "buy", 0.001, "x") == "sim-2"


def test_rejection_window_survives_restart(tmp_path):
    clock = Clock(datetime(2026, 1, 1, tzinfo=UTC))
    assert not RiskManager(tmp_path / "b.HALT", clock=clock).record_rejection("r1")
    clock.sleep(60)
    assert not RiskManager(tmp_path / "b.HALT", clock=clock).record_rejection("r2")   # "restart"
    clock.sleep(60)
    r = RiskManager(tmp_path / "b.HALT", clock=clock)
    assert r.record_rejection("r3") and r.halted                                      # 3 in 10 min
    clock.sleep(3600)
    r2 = RiskManager(tmp_path / "c.HALT", clock=clock)                                # separate book
    assert not r2.record_rejection("x")


def test_damaged_rejection_file_keeps_valid_entries(tmp_path):
    clock = Clock(datetime(2026, 1, 1, tzinfo=UTC))
    r = RiskManager(tmp_path / "b.HALT", clock=clock)
    r.record_rejection("r1")
    clock.sleep(30)
    r.record_rejection("r2")
    f = tmp_path / "b.HALT.rejections"
    f.write_text(f.read_text() + "\n2026-01-01T00:0")      # torn trailing entry
    r2 = RiskManager(tmp_path / "b.HALT", clock=clock)
    clock.sleep(30)
    assert r2.record_rejection("r3") and r2.halted                   # the two valid ones still count


def test_report_failure_criteria_section():
    from reports.make_report import failure_criteria, stop_dd_level
    ts = pd.date_range("2026-01-01", periods=200, freq="1D", tz="UTC")
    eq = pd.DataFrame({"ts": ts, "equity": [1000.0] * 100 + [900.0] * 100})
    fills = pd.DataFrame({"side": ["buy", "sell"], "intended_price": [100.0, 110.0], "fill_price": [100.1, 109.9],
                          "fee_est": [0.0025, 0.25], "fee_asset": ["BTC", "USD"], "notional": [100.1, 109.9]})
    txt = "\n".join(failure_criteria(eq, fills))
    assert "199 days elapsed" in txt and "-10.0%" in txt and "273-day window" in txt
    # cost/side: buy 0.25% fee + 0.10% slip, sell ~0.2275% fee + ~0.09% slip -> round trip ~0.67%
    assert "Avg cost per round trip (fees + spread/slippage vs bar close): 0.67%" in txt
    assert stop_dd_level(10)[0] == 30 and stop_dd_level(5000)[0] == 730


def test_tax_export_matches_every_sell_on_runner_fills(run200):
    from reports.tax_export import realized_lots
    bk = run200[1]
    rows = realized_lots(bk.store.fills())
    assert rows and all(r["date_acquired"] != "UNMATCHED" for r in rows)


def test_market_fallback_refuses_stale_quote(tmp_path):
    clock = Clock(datetime(2026, 1, 1, tzinfo=UTC))
    old = clock()
    b = SimBroker(1000, lambda s: Quote(49990.0, 50010.0, old))   # quote never updates
    risk = RiskManager(tmp_path / "h", clock=clock)
    ex = Executor(b, risk, Store(tmp_path / "s.sqlite"), clock=clock, sleep=clock.sleep, max_passive=timedelta(0))
    clock.sleep(600)
    res = ex.rebalance("BTC/USD", 0.01, 50000.0, "c1", {"BTC/USD": 0.5})
    assert res.status == "blocked" and not b.orders and risk.halted


def test_status_distance_lines():
    from bot.status import distance_lines
    subs = {"BTC/USD": {"20": {"long": False, "stop": None, "entry_trigger": 110.0},
                        "60": {"long": False, "stop": None, "entry_trigger": 120.0},
                        "90": {"long": True, "stop": 95.0, "entry_trigger": None},
                        "150": {"long": True, "stop": 90.0, "entry_trigger": None}}}
    (line,) = distance_lines(subs, {"BTC/USD": 100.0})
    assert "2/7 sub-models long" in line and "(20d) on a close >= 110.00 (+10.0%)" in line
    assert "nearest stop (90d) 95.00 (-5.0%)" in line
    assert distance_lines({"BTC/USD": {}}, {}) == []


@pytest.mark.parametrize("variant", ["daily", "4h"])
def test_entry_trigger_is_exact(two_assets, variant):
    """A next close == trigger makes a new n-bar high (entry); just below it does not."""
    from bot.runner import _entry_trigger
    from bot.strategy.donchian import rolling_hi_lo
    from bot.strategy.signals import BARS_PER_DAY
    key = "daily" if variant == "daily" else "4h"
    b = bars_from(two_assets)["BTC/USD"][key]["close"]
    for n_days in (20, 90):
        n = n_days * BARS_PER_DAY[variant]
        trig = _entry_trigger(b, n)
        nxt = b.index[-1] + BAR_LEN[variant]
        for px, is_high in ((trig, True), (trig * (1 - 1e-6), False)):
            ext = pd.concat([b, pd.Series([px], index=[nxt])])
            hi, _ = rolling_hi_lo(ext, n)
            assert (ext.iloc[-1] >= hi[-1]) == is_high


def test_report_context_line():
    from reports.make_report import context_lines
    ts = pd.date_range("2026-01-01", periods=100, freq="1D", tz="UTC")
    e = pd.Series([1000.0] * 10 + [1100.0] + [1050.0] * 89, index=ts)
    (line,) = context_lines(e)
    assert "89 days since the last equity high" in line and "longest 937" in line


def test_second_runner_refuses_to_start(tmp_path):
    from bot.runner import acquire_lock
    first = acquire_lock(tmp_path)
    with pytest.raises(SystemExit, match="another runner"):
        acquire_lock(tmp_path)
    first.close()                       # process exit / crash releases it
    acquire_lock(tmp_path).close()


def test_clock_skew_halts_all_books_but_unreachable_server_does_not(tmp_path):
    from bot.runner import clock_check
    clock = Clock(datetime(2026, 1, 1, tzinfo=UTC))
    books = [type("B", (), {"risk": RiskManager(tmp_path / f"{n}.HALT", clock=clock)})() for n in ("a", "b")]

    def down():
        raise OSError("no network")
    assert clock_check(books, down) is None and not any(b.risk.halted for b in books)
    assert clock_check(books, lambda: 12.0) == 12.0 and not any(b.risk.halted for b in books)
    clock_check(books, lambda: -45.0)
    assert all(b.risk.halted for b in books)
    assert "clock skew -45s" in (tmp_path / "a.HALT").read_text()


class _FakeAlert:
    def __init__(self):
        self.sent, self.beats = [], 0

    def __call__(self, level, msg):
        self.sent.append((level, msg))

    def heartbeat(self):
        self.beats += 1


def test_tick_backoff_settle_and_watchdog(tmp_path, two_assets):
    from bot.runner import LoopState, tick
    clock = Clock(datetime(2026, 1, 1, tzinfo=UTC))
    broker = SimBroker(1000, lambda s: Quote(99.0, 101.0, clock()))
    bk = _book(tmp_path, broker, clock)
    bk.alert = _FakeAlert()
    loop, calls, skews = LoopState(), [], []

    def failing(assets):
        calls.append(clock())
        raise ConnectionError("coinbase down")

    def skew():
        skews.append(clock())
        return 0.0

    def at(h, m):
        clock.t = datetime(2026, 1, 2, h, m, tzinfo=UTC)
        tick([bk], clock(), loop, failing, skew, sleep=clock.sleep)

    at(0, 1)                      # bar closed 1 min ago: settle delay, no attempt
    assert calls == [] and len(skews) == 1 and bk.alert.beats == 1
    at(0, 2)                      # attempt 1 fails -> retry in 1 min
    at(0, 2)                      # still inside backoff window
    at(0, 3)                      # attempt 2 -> 2 min
    at(0, 4)                      # skipped
    at(0, 5)                      # attempt 3 -> 4 min
    assert [c.minute for c in calls] == [2, 3, 5] and loop.fails[bk.name] == 3
    for _ in range(10):           # keeps doubling, capped at 30 minutes
        loop.retry_after[bk.name] = clock()
        at(clock().hour, clock().minute)
    assert loop.retry_after[bk.name] - clock() == timedelta(minutes=30)
    assert bk.store.get("sim_account")["cash"] == 1000          # sim saved even on failure
    assert sum(1 for lvl, _ in bk.alert.sent if lvl == "error") == 13
    assert len(skews) == 1        # watchdog/clock check at most every 10 minutes
    at(0, 12)
    assert len(skews) == 2


def test_tick_success_resets_backoff(tmp_path, two_assets):
    from bot.runner import LoopState, tick
    start = two_assets["BTC/USD"].index[0] + pd.Timedelta(days=500)
    clock = Clock(start.to_pydatetime())
    px = {}

    def data_fn(assets):
        bars = bars_from(two_assets, upto=pd.Timestamp(clock()).floor("h"))
        for a in assets:
            px[a] = float(bars[a]["daily"]["close"].iloc[-1])
        return bars
    data_fn(["BTC/USD", "ETH/USD"])
    bk = _book(tmp_path, SimBroker(1000, lambda s: Quote(px[s] * 0.9999, px[s] * 1.0001, clock())), clock)
    bk.alert = _FakeAlert()
    loop = LoopState(fails={bk.name: 4})
    clock.t = (pd.Timestamp(clock()).floor("D") + pd.Timedelta(days=1, minutes=2)).to_pydatetime()
    tick([bk], clock(), loop, data_fn, lambda: 0.0, sleep=clock.sleep)
    assert loop.fails[bk.name] == 0 and bk.store.get("last_bar") is not None


def test_submodel_event_log_matches_backtest_transitions(run200):
    """The audit trail of sub-model entries/exits equals what the backtest signals say for the
    same bars: every transition logged once, nothing invented."""
    two_assets, bk, _, clock = run200
    logged = sorted((r["bar"], r["symbol"], r["lookback"], r["event"]) for r in
                    bk.store.con.execute("SELECT bar, symbol, lookback, event FROM submodel_events"))
    bars = bars_from(two_assets, upto=pd.Timestamp(clock()).floor("h"))
    first = (two_assets["BTC/USD"].index[0] + pd.Timedelta(days=500)).floor("D")
    expect = []
    for a in ("BTC/USD", "ETH/USD"):
        d = bars[a]["daily"]["close"]
        subs = compute_asset_signals(d, d, StrategyParams())["submodels"]
        for n, sm in subs.items():
            l = sm["long"][sm.index >= first]
            if l.iloc[0]:
                expect.append((str(l.index[0]), a, n, "initial_long"))
            for t, (p, c) in zip(l.index[1:], zip(l.iloc[:-1], l.iloc[1:], strict=True), strict=True):
                if c != p:
                    expect.append((str(t), a, n, "entry" if c else "exit"))
    assert logged == sorted(expect) and len(logged) > 20
    # idempotent: replaying a cycle's rows adds nothing
    rows = [(b, s, n, e, 1.0, None) for b, s, n, e in logged[:5]]
    assert bk.store.record_submodel_events(rows) == 0


def _live_data(two_assets, clock):
    px = {}

    def data_fn(assets):
        bars = bars_from(two_assets, upto=pd.Timestamp(clock()).floor("h"))
        for a in bars:
            px[a] = float(bars[a]["daily"]["close"].iloc[-1])
        return bars
    data_fn(None)
    return data_fn, px


def test_recovered_fill_survives_a_failed_cycle(tmp_path, two_assets):
    """Crash after an order filled -> next cycle recovers it but then fails on data -> the cycle
    after must not halt on a false mismatch, and the fill is in the trade log exactly once."""
    start = two_assets["BTC/USD"].index[0] + pd.Timedelta(days=500)
    clock = Clock((start.floor("D") + pd.Timedelta(days=1, minutes=2)).to_pydatetime())
    data_fn, px = _live_data(two_assets, clock)
    broker = SimBroker(1000, lambda s: Quote(px[s] * 0.9999, px[s] * 1.0001, clock()))
    bk = _book(tmp_path, broker, clock)
    bk.store.set("ledger", {})
    bk.store.record_order_intent("cid1", "BTC/USD", "buy", "market", 0.001, None, "c0")
    oid = broker.submit_market("BTC/USD", "buy", 0.001, "cid1")     # filled at the broker ...
    bk.store.update_order("cid1", broker_id=oid, status="submitted")  # ... then the process died

    def down(assets):
        raise ConnectionError("coinbase down")
    with pytest.raises(ConnectionError):
        run_cycle(bk, clock(), down, sleep=clock.sleep)
    run_cycle(bk, clock(), data_fn, sleep=clock.sleep)
    assert not bk.risk.halted, (tmp_path / "t.HALT").read_text()
    assert sum(1 for f in bk.store.fills() if f["client_id"] == "cid1") == 1


def test_recovery_is_atomic_on_failure(tmp_path):
    """If anything fails inside recovery, neither the fill nor the status change is kept."""
    from bot.execution.executor import recover_unresolved_orders
    clock = Clock(datetime(2026, 1, 1, tzinfo=UTC))
    b = SimBroker(1000, quote_fn_factory({"BTC/USD": 50000.0}, clock))
    st = Store(tmp_path / "s.sqlite")
    st.record_order_intent("cid1", "BTC/USD", "buy", "market", 0.001, None, "c0")
    st.update_order("cid1", broker_id=b.submit_market("BTC/USD", "buy", 0.001, "cid1"), status="submitted")
    with pytest.raises(RuntimeError), st.transaction():
        recover_unresolved_orders(b, st, sleep=lambda s: None)
        raise RuntimeError("crash before the ledger was saved")
    assert st.fills() == [] and len(st.unresolved_orders()) == 1
    st2 = Store(tmp_path / "s.sqlite")                       # a fresh process sees the same
    assert st2.fills() == [] and len(st2.unresolved_orders()) == 1


class _PartialOnCancelSim(SimBroker):
    """Limit orders rest; a cancel fills HALF immediately and stays pending_cancel (Alpaca can
    report a partial fill on an order whose cancel hasn't completed)."""

    def cancel(self, order_id):
        o = self.orders[order_id]
        if o["status"] == "new":
            half, sym = o["qty"] / 2, o["symbol"]
            if o["side"] == "buy":   # fee in coin
                self.cash -= half * o["price"]
                self.positions[sym] = self.positions.get(sym, 0.0) + half * (1 - self.maker_fee)
            else:                    # fee in USD
                self.positions[sym] = self.positions.get(sym, 0.0) - half
                self.cash += half * o["price"] * (1 - self.maker_fee)
            o.update(status="pending_cancel", lag=self.cancel_lag, filled_qty=half, filled_avg_price=o["price"])


def test_inflight_partial_fill_is_not_double_counted(tmp_path, two_assets):
    full = bars_from(two_assets)
    tgt = compute_asset_signals(full["BTC/USD"]["daily"]["close"], full["BTC/USD"]["daily"]["close"],
                                StrategyParams())["targets"]["target"]
    first = two_assets["BTC/USD"].index[0] + pd.Timedelta(days=500)
    label = tgt[(tgt.index >= first.floor("D")) & (tgt > 0.05)].index[0]       # a day BTC should be long
    clock = Clock((label + pd.Timedelta(days=1, minutes=2)).to_pydatetime())
    data_fn, px = _live_data(two_assets, clock)
    broker = _PartialOnCancelSim(1000, lambda s: Quote(px[s] * 0.9999, px[s] * 1.0001, clock()),
                                 cancel_lag=10**6)
    bk = _book(tmp_path, broker, clock)
    bk.store.set("ledger", {})
    bk.store.set("pending", {"BTC/USD": True})                                  # force a rebalance now
    run_cycle(bk, clock(), data_fn, sleep=clock.sleep)
    assert broker.positions.get("BTC/USD", 0) > 0 and len(bk.store.unresolved_orders()) >= 1
    assert not bk.risk.halted, (tmp_path / "t.HALT").read_text()
    for o in broker.orders.values():                                            # cancels complete
        if o["status"] == "pending_cancel":
            o["lag"] = 1
    broker.cancel_lag = 1                                                       # and new ones settle
    clock.t += timedelta(days=1)
    run_cycle(bk, clock(), data_fn, sleep=clock.sleep)
    assert not bk.risk.halted, (tmp_path / "t.HALT").read_text()
    assert bk.store.unresolved_orders() == []


def test_client_order_ids_unique_across_restart(tmp_path):
    """A restart mid-cycle re-runs the same cycle: new order ids must not collide with old ones."""
    clock = Clock(datetime(2026, 1, 1, tzinfo=UTC))
    b = SimBroker(1000, quote_fn_factory({"BTC/USD": 50000.0}, clock))

    def executor():  # a fresh process: new Store/Executor objects on the same DB
        st = Store(tmp_path / "s.sqlite")
        return Executor(b, RiskManager(tmp_path / "h", clock=clock), st, clock=clock, sleep=clock.sleep,
                        max_passive=timedelta(0)), st
    ex1, _ = executor()
    assert ex1.rebalance("BTC/USD", 0.001, 50000.0, "c1", {"BTC/USD": 0.05}).status == "done"
    ex2, st = executor()
    assert ex2.rebalance("BTC/USD", 0.001, 50000.0, "c1", {"BTC/USD": 0.1}).status == "done"
    ids = [r["client_id"] for r in st.con.execute("SELECT client_id FROM orders")]
    assert len(ids) == len(set(ids)) == 2


def test_open_reader_does_not_block_bot_writes_and_backup_sees_wal(tmp_path):
    """WAL mode: a report/status read in progress must not make a fill-time write fail, and an
    online backup must include writes still sitting in the -wal file."""
    import sqlite3
    st = Store(tmp_path / "b.sqlite")
    st.con.execute("PRAGMA busy_timeout=500")        # fail fast if it ever blocks again
    st.event("info", "seed")
    reader = sqlite3.connect(tmp_path / "b.sqlite", isolation_level=None)
    reader.execute("BEGIN")
    reader.execute("SELECT * FROM events").fetchall()
    st.record_fill(ts="t", cycle="c", symbol="BTC/USD", side="buy", intended_price=1.0, order_price=1.0,
                   fill_price=1.0, qty=0.5, notional=0.5, fee_est=0.0, fee_asset="BTC", liquidity="taker",
                   spread_bps=1.0, requotes=0, client_id="x", broker_id="y")
    reader.execute("COMMIT")
    assert (tmp_path / "b.sqlite-wal").exists()
    dst = sqlite3.connect(tmp_path / "copy.sqlite")
    sqlite3.connect(tmp_path / "b.sqlite").backup(dst)
    assert dst.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 1


def test_persisting_halt_condition_does_not_storm_alerts(tmp_path):
    clock = Clock(datetime(2026, 3, 1, tzinfo=UTC))
    sent = []
    r = RiskManager(tmp_path / "b.HALT", alert=lambda lvl, msg: sent.append(msg), clock=clock)
    for _ in range(6 * 12):                              # 12 h of 10-minute watchdog passes
        assert r.check_equity(700.0 + len(sent), 1000.0, 1000.0)   # numbers vary each pass
        clock.sleep(600)
    assert len(sent) == 2 and sent[0].startswith("HALT: drawdown")
    assert sent[1].startswith("STILL HALTED (since 2026-03-01T00:00:00+00:00): drawdown")
    r.check_reconciliation({"BTC/USD": 1.0}, {"BTC/USD": 2.0})   # a new kind of problem: at once
    assert len(sent) == 3 and "state mismatch" in sent[2]
    assert "drawdown" in r.halt_file.read_text()                  # first reason stays on file


def test_halts_are_logged_and_clearance_recorded(tmp_path):
    from bot.runner import _halt_logger, record_halt_clearance
    store, sent = Store(tmp_path / "b.sqlite"), []
    r = RiskManager(tmp_path / "b.HALT", alert=_halt_logger(store, lambda lvl, m: sent.append(m)))
    r.check_clock_skew(99.0)
    evs = [dict(e) for e in store.con.execute("SELECT level, message FROM events")]
    assert evs == [{"level": "critical", "message": sent[0]}] and sent[0].startswith("HALT: clock skew")
    record_halt_clearance(store, r)                 # still halted: nothing to record
    r.halt_file.unlink()                            # human clears it, restarts
    record_halt_clearance(store, RiskManager(tmp_path / "b.HALT"))
    last = store.con.execute("SELECT message FROM events ORDER BY rowid DESC LIMIT 1").fetchone()[0]
    assert last.startswith("halt cleared by operator") and "clock skew" in last
    record_halt_clearance(store, RiskManager(tmp_path / "b.HALT"))   # only once
    assert store.con.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 2


def test_preflight_clean_weeks_restart_after_last_problem(tmp_path):
    from scripts.preflight import check_paper_weeks
    st = Store(tmp_path / "state/daily.sqlite")
    for d in (1, 40):
        st.con.execute("INSERT INTO equity VALUES (?,?,?,?)", (f"2026-0{1 if d == 1 else 2}-{d if d == 1 else 9:02d}T00:05:00+00:00", 1.0, 1.0, "{}"))
    st.con.commit()
    assert check_paper_weeks(root=tmp_path)[0] == "PASS"                  # 39 days, no problems
    st.con.execute("INSERT INTO events VALUES ('2026-01-20T00:00:00+00:00', 'critical', 'HALT: x')")
    st.con.commit()
    status, msg = check_paper_weeks(root=tmp_path)
    assert status == "TODO" and "20 clean since the last problem" in msg   # 01-20 -> 02-09
    st.con.execute("UPDATE events SET ts = '2026-01-05T00:00:00+00:00'")
    st.con.commit()
    assert check_paper_weeks(root=tmp_path)[0] == "PASS"                  # 35 clean days since


def test_heartbeat_continues_during_long_cycle_waits(tmp_path):
    from bot.monitor.alerts import Alerter
    from bot.runner import pulsing_sleep
    a = Alerter("daily", topic="", heartbeat_url="", heartbeat_file=tmp_path / "hb")
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    assert a.beat_if_due(now=t0) and not a.beat_if_due(now=t0 + timedelta(minutes=4))
    assert a.beat_if_due(now=t0 + timedelta(minutes=5))
    (tmp_path / "hb").unlink()
    a._last_beat = None
    slept = []
    pulsing_sleep(a, sleep=slept.append)(120)
    assert slept == [120] and (tmp_path / "hb").exists()
    b = SimBroker(1000, lambda s: Quote(99.0, 101.0, datetime.now(UTC)))
    b.fill_limits = True                                # passive re-quote loop will actually wait
    bk = Book("daily", "daily", ["BTC/USD"], {"BTC/USD": 0.5}, b, Store(tmp_path / "s.sqlite"),
              RiskManager(tmp_path / "h"), a)
    (tmp_path / "hb").unlink()
    a._last_beat = None
    bk.executor.sleep(0)                                # an executor wait...
    assert (tmp_path / "hb").exists()                   # ...keeps the dead-man check alive


def test_evaluator_reads_runner_db(run200):
    from reports.evaluate import evaluate
    bk = run200[1]
    res = evaluate(bk.store.path)
    assert res["verdict"] in ("NOT_YET", "CONTINUE", "STOP") and res["closed_submodel_trades"] >= 0
    assert set(res["asset_round_trips"]) <= set(bk.assets)
    print(res)


def test_config_validation():
    import copy
    from pathlib import Path

    import yaml

    from bot.runner import validate_config
    cfg = yaml.safe_load(Path("config/settings.yaml").read_text())
    assert validate_config(cfg) == []                       # the shipped config is valid
    bad = copy.deepcopy(cfg)
    bad["books"][1]["broker"] = "alpaca_paper"              # two books on one account
    bad["books"][2].update(broker="alpaca_paper")           # and SOL on Alpaca
    bad["books"][0]["assets"] = ["BTC/USDT", "ETH/USD"]
    bad["books"][0]["alloc"] = {"BTC/USDT": 0.6, "ETH/USD": 0.6}
    bad["books"][1]["variant"] = "1h"
    probs = "\n".join(validate_config(bad))
    for frag in ("more than one alpaca_paper", "unknown symbols ['BTC/USDT']", "sum to <= 1",
                 "variant '1h'", "outside universe.live"):
        assert frag in probs, frag


@pytest.mark.parametrize("venue_confirms", [False, True])
def test_large_move_needs_venue_confirmation(tmp_path, two_assets, venue_confirms):
    """A >25% bar is traded on only if Alpaca's mid confirms it; a bad print halts, no orders."""
    bk, broker, clock, statuses, data_fn = _run_days(tmp_path, two_assets, 3)
    n_orders = len(broker.orders)

    def shocked(assets):
        bars = data_fn(assets)
        d = bars["BTC/USD"]["daily"]
        d.loc[d.index[-1], "close"] = float(d["close"].iloc[-2]) * 1.4     # +40% print
        return bars
    real_q = broker.quote_fn
    shock_px = {}

    def quote(s):
        q = real_q(s)
        if s == "BTC/USD" and venue_confirms:
            px = shock_px["BTC/USD"]
            return Quote(px * 0.9999, px * 1.0001, q.ts)
        return q
    clock.t = (pd.Timestamp(clock()).floor("D") + pd.Timedelta(days=1, minutes=2)).to_pydatetime()
    shock_px["BTC/USD"] = float(data_fn(["BTC/USD"])["BTC/USD"]["daily"]["close"].iloc[-2]) * 1.4
    broker.quote_fn = quote
    status = run_cycle(bk, clock(), shocked, sleep=clock.sleep)
    if venue_confirms:
        assert status.startswith("processed") and not bk.risk.halted
        assert any("confirmed by venue mid" in e["message"] for e in bk.store.con.execute("SELECT message FROM events"))
    else:
        assert status == "halted: unconfirmed bar" and bk.risk.halted and len(broker.orders) == n_orders
        assert "unconfirmed large move on BTC/USD" in bk.risk.halt_file.read_text()


def test_tick_runs_simulated_books_before_the_real_one(tmp_path, monkeypatch):
    import bot.runner as r
    from bot.monitor.alerts import Alerter
    order = []
    monkeypatch.setattr(r, "run_cycle", lambda b, now, data_fn, sleep: order.append(b.name) or "up-to-date")
    q = lambda s: Quote(99.0, 101.0, datetime.now(UTC))   # noqa: E731

    class FakeReal:                                       # anything that is not a SimBroker
        def get_account(self):
            return SimBroker(1000, q).get_account()
    mk = lambda name, broker: Book(name, "daily", ["BTC/USD"], {"BTC/USD": 0.5}, broker,  # noqa: E731
                                   Store(tmp_path / f"{name}.sqlite"), RiskManager(tmp_path / f"{name}.HALT"),
                                   Alerter(name, topic="", heartbeat_url="", heartbeat_file=tmp_path / "hb"))
    books = [mk("daily", SimBroker(1000, q)), mk("h4", SimBroker(1000, q))]
    books[0].broker = FakeReal()
    now = datetime(2026, 1, 2, 0, 5, tzinfo=UTC)
    r.tick(books, now, r.LoopState(), data_fn=None, skew_fn=lambda: 0.0, sleep=lambda s: None)
    assert order == ["h4", "daily"]


@pytest.mark.parametrize("case", ["agrees", "disagrees", "source_down", "no_bar"])
def test_cross_source_check_on_new_bar(tmp_path, two_assets, case):
    """D-027: the bar about to be traded must agree with Alpaca's own bar within 3%."""
    bk, broker, clock, _, data_fn = _run_days(tmp_path, two_assets, 3)
    n_orders, asked = len(broker.orders), []

    def ref(sym, hour):
        asked.append((sym, hour))
        if case == "source_down":
            raise ConnectionError("alpaca data down")
        if case == "no_bar":
            return None
        h = two_assets[sym]
        px = float(h.loc[hour, "close"])
        return px * (1.05 if case == "disagrees" and sym == "ETH/USD" else 1.0005)
    bk.ref_close_fn = ref
    clock.t = (pd.Timestamp(clock()).floor("D") + pd.Timedelta(days=1, minutes=2)).to_pydatetime()
    status = run_cycle(bk, clock(), data_fn, sleep=clock.sleep)
    exp = expected_bar("daily", clock())
    assert ("BTC/USD", exp + pd.Timedelta(hours=23)) in asked               # the bar's final hour
    if case == "disagrees":
        assert status == "halted: unconfirmed bar" and len(broker.orders) == n_orders
        assert "bar source disagrees on ETH/USD" in bk.risk.halt_file.read_text()
    else:
        assert status.startswith("processed") and not bk.risk.halted
    if case == "source_down":
        msgs = [r[0] for r in bk.store.con.execute("SELECT message FROM events")]
        assert any("cross-source check skipped" in m for m in msgs)
