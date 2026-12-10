"""AlpacaBroker against alpaca-py's real request/enum models with a fake client: catches field
typos and mapping mistakes before the first paper session (this code can't run without keys)."""
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest

alpaca = pytest.importorskip("alpaca")
from alpaca.trading.enums import AccountStatus, AssetClass, OrderSide, TimeInForce  # noqa: E402
from alpaca.trading.enums import OrderStatus as AOS  # noqa: E402

from bot.broker.alpaca import AlpacaBroker, qty9  # noqa: E402
from bot.broker.base import OrderRejected  # noqa: E402


class E404(Exception):
    status_code = 404


class FakeTrading:
    def __init__(self):
        self.submitted, self.asset_calls = [], []
        self.account = NS(equity="1000.5", cash="400.25", crypto_status=AccountStatus.ACTIVE)
        self.asset_404_first = False

    def get_account(self):
        return self.account

    def get_all_positions(self):
        return [NS(symbol="BTCUSD", asset_class=AssetClass.CRYPTO, qty="0.012345678"),
                NS(symbol="AAPL", asset_class=AssetClass.US_EQUITY, qty="3")]

    def get_asset(self, sym):
        self.asset_calls.append(sym)
        if self.asset_404_first and len(self.asset_calls) == 1:
            raise E404("not found")
        return NS(min_order_size="0.0001", min_trade_increment="0.000000001", price_increment="0.01")

    def submit_order(self, req):
        if getattr(self, "reject", False):
            from alpaca.common.exceptions import APIError
            raise APIError('{"code": 40310000, "message": "insufficient balance"}')
        self.submitted.append(req)
        return NS(id="ord-1")

    def get_order_by_id(self, oid):
        return NS(id=oid, status=AOS.PARTIALLY_FILLED, filled_qty="0.1", filled_avg_price=None)

    def get(self, path, params):
        assert path == "/account/activities/CFEE" and params["direction"] == "asc"
        return [{"id": "x1", "net_amount": "-0.02"}]


@pytest.fixture
def broker():
    b = AlpacaBroker.__new__(AlpacaBroker)   # skip the network-touching constructor
    b.trading = FakeTrading()
    b.data = NS(get_crypto_latest_quote=lambda req: {
        "BTC/USD": NS(bid_price=49000.5, ask_price=49010.0, timestamp=datetime(2026, 1, 1, 0, 0))})
    return b


def test_account_crypto_status_exact(broker):
    assert broker.get_account().crypto_enabled and broker.get_account().equity == 1000.5
    for st in (AccountStatus.INACTIVE, AccountStatus.REJECTED, None):
        broker.trading.account.crypto_status = st
        assert not broker.get_account().crypto_enabled, st


def test_positions_crypto_only_normalized(broker):
    assert broker.get_positions() == {"BTC/USD": 0.012345678}


def test_asset_rules_symbol_in_url(broker):
    r = broker.get_asset_rules("BTC/USD")
    assert broker.trading.asset_calls == ["BTCUSD"] and r.min_order_size == 0.0001
    broker.trading.asset_calls.clear()
    broker.trading.asset_404_first = True
    broker.get_asset_rules("BTC/USD")
    assert broker.trading.asset_calls == ["BTCUSD", "BTC%2FUSD"]


def test_orders_use_real_request_models(broker):
    broker.submit_limit("BTC/USD", "buy", 0.1 + 0.2, 49000.5, "cid-1")
    broker.submit_market("ETH/USD", "sell", 1.0, "cid-2")
    lim, mkt = broker.trading.submitted
    assert (lim.symbol, lim.qty, lim.limit_price, lim.side, lim.time_in_force, lim.client_order_id) == \
        ("BTC/USD", 0.3, 49000.5, OrderSide.BUY, TimeInForce.GTC, "cid-1")
    assert (mkt.side, mkt.time_in_force, mkt.qty) == (OrderSide.SELL, TimeInForce.IOC, 1.0)
    broker.trading.reject = True
    with pytest.raises(OrderRejected, match="insufficient"):
        broker.submit_limit("BTC/USD", "buy", 0.1, 49000.0, "cid-3")


def test_qty9_floors():
    assert qty9(0.30000000000000004) == 0.3 and qty9(0.1234567899) == 0.123456789
    assert qty9(1.0) == 1.0 and qty9(0.000000001) == 0.000000001


def test_order_status_quote_and_fees(broker):
    st = broker.get_order("ord-1")
    assert (st.status, st.filled_qty, st.filled_avg_price, st.is_open) == ("partially_filled", 0.1, None, True)
    q = broker.get_quote("BTC/USD")
    assert q.ts.tzinfo == timezone.utc and q.bid == 49000.5
    assert broker.get_fee_activities() == [{"id": "x1", "net_amount": "-0.02"}]


def _check_broker(broker, tradable=True, fail_eth=False, positions=True, orders=0):
    t = broker.trading

    def get_asset(sym):
        t.asset_calls.append(sym)
        if fail_eth and sym.startswith("ETH"):
            raise RuntimeError("boom")
        return NS(tradable=tradable, fractionable=True, min_order_size="0.0001",
                  min_trade_increment="0.000000001", price_increment="0.01")
    t.get_asset = get_asset
    t.get_orders = lambda: [object()] * orders
    if not positions:
        t.get_all_positions = lambda: []
    q = NS(bid_price=100.0, ask_price=100.1, timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc))
    broker.data = NS(get_crypto_latest_quote=lambda req: {req.symbol_or_symbols: q})
    return broker


def test_phase0_check_pass_and_slashless_symbols(broker):
    from scripts.check_alpaca import run_checks
    out = run_checks(_check_broker(broker, positions=False))
    assert out["verdict"] == "PASS" and out["problems"] == [] and out["warnings"] == []
    broker.trading.account.equity = "100000"                      # Alpaca's default paper balance
    broker.trading.asset_calls.clear()
    out = run_checks(_check_broker(broker, positions=False))
    assert out["verdict"] == "PASS" and any("Reset the paper account" in w for w in out["warnings"])
    broker.trading.account.equity = "1000.5"
    assert broker.trading.asset_calls[:3] == ["BTCUSD", "ETHUSD", "SOLUSD"]   # never "BTC/USD" in a URL


def test_phase0_check_reports_instead_of_crashing(broker):
    from scripts.check_alpaca import run_checks
    out = run_checks(_check_broker(broker, fail_eth=True, orders=2))
    assert out["verdict"] == "FAIL" and "ETH/USD" in out["problems"][0]
    assert "error" in out["assets"]["ETH/USD"] and "quote" in out["assets"]["SOL/USD"]   # kept going
    assert any("already holds" in w for w in out["warnings"]) and any("open order" in w for w in out["warnings"])
    assert any("non-crypto positions ['AAPL']" in w for w in out["warnings"])   # fake holds AAPL
    broker.trading.asset_calls.clear()
    out = run_checks(_check_broker(broker, tradable=False))
    assert out["verdict"] == "FAIL" and "BTC/USD is not tradable" in out["problems"]


def test_http_requests_have_a_timeout(monkeypatch):
    import requests
    seen = []

    def fake_send(self, prep, **kw):
        seen.append(kw.get("timeout"))
        r = requests.Response()
        r.status_code, r._content = 200, b"{}"
        return r
    monkeypatch.setattr(requests.Session, "send", fake_send)
    b = AlpacaBroker("key", "secret", paper=True)
    b.trading._session.request("GET", "https://paper-api.alpaca.markets/v2/account")
    b.data._session.request("GET", "https://data.alpaca.markets/v1beta3/crypto/us/latest/quotes")
    assert seen == [(10, 30), (10, 30)]


def test_fee_activities_page_through_and_resume(broker):
    from bot.state.store import Store
    allrows = [{"id": f"2026{i:06d}::x", "net_amount": "-0.01"} for i in range(250)]
    calls = []

    def get(path, params):
        calls.append(params.get("page_token"))
        start = 0 if not params.get("page_token") else [r["id"] for r in allrows].index(params["page_token"]) + 1
        return allrows[start:start + params["page_size"]]
    broker.trading.get = get
    rows = broker.get_fee_activities()
    assert len(rows) == 250 and calls == [None, allrows[99]["id"], allrows[199]["id"]]
    import tempfile
    st = Store(tempfile.mkdtemp() + "/b.sqlite")
    assert st.record_fee_activities(rows) == 250 and st.last_fee_activity_id() == allrows[-1]["id"]
    allrows.append({"id": "2026999999::y", "net_amount": "-0.02"})
    calls.clear()
    new = broker.get_fee_activities(st.last_fee_activity_id())
    assert new == [allrows[-1]] and calls == [allrows[249]["id"]]          # resumes, no re-fetch
