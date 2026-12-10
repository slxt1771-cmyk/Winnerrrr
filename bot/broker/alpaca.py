"""Alpaca implementation of the Broker interface (alpaca-py).

Notes (see DECISIONS.md):
- Crypto orders accept only GTC / IOC. alpaca-py exposes no post-only flag for crypto, so
  "maker-first" means a passive limit at the best bid (buy) / best ask (sell).
- Alpaca charges crypto fees in the RECEIVED asset: after a buy you hold slightly less coin
  than you ordered. Reconciliation always trusts get_positions().
- Positions come back as "BTCUSD"; we normalize to "BTC/USD".
"""
from __future__ import annotations

import logging
import math
import os
from datetime import timezone

from bot.broker.base import Account, AssetRules, Broker, OrderRejected, OrderStatus, Quote

log = logging.getLogger(__name__)


def is_not_found(e: Exception) -> bool:
    """True only for an HTTP 404 from Alpaca (alpaca-py APIError exposes status_code)."""
    return getattr(e, "status_code", None) == 404


def qty9(qty: float) -> float:
    """Alpaca crypto quantities take at most 9 decimals. Floor (never round up), so float noise
    such as 0.30000000000000004 can't push a full-exit sell above the coins actually held."""
    return math.floor(qty * 1e9 + 1e-6) / 1e9


def _norm(symbol: str) -> str:
    return symbol if "/" in symbol else f"{symbol[:-3]}/{symbol[-3:]}"


HTTP_TIMEOUT = (10, 30)   # (connect, read) seconds


def _default_timeout(session, timeout=HTTP_TIMEOUT) -> None:
    """alpaca-py 0.45 sends every request with no timeout, so one half-open connection (router
    reboot, Wi-Fi change) would block the runner forever: systemd only restarts processes that
    exit. A timeout turns that into an ordinary error; an order whose submit timed out is found
    again by client id (intent is recorded before submission)."""
    orig = session.request

    def request(method, url, **kw):
        kw.setdefault("timeout", timeout)
        return orig(method, url, **kw)
    session.request = request


class AlpacaBroker(Broker):
    name = "alpaca"

    def __init__(self, api_key: str | None = None, secret_key: str | None = None, paper: bool | None = None):
        from alpaca.data.historical import CryptoHistoricalDataClient
        from alpaca.trading.client import TradingClient

        api_key = api_key or os.environ["ALPACA_API_KEY"]
        secret_key = secret_key or os.environ["ALPACA_SECRET_KEY"]
        if paper is None:
            paper = os.environ.get("ALPACA_PAPER", "true").lower() != "false"
        self.paper = paper
        self.trading = TradingClient(api_key, secret_key, paper=paper)
        self.data = CryptoHistoricalDataClient(api_key, secret_key)
        for client in (self.trading, self.data):
            _default_timeout(client._session)

    # -- account / positions
    def get_account(self) -> Account:
        a = self.trading.get_account()
        st = getattr(a, "crypto_status", None)
        status = str(getattr(st, "value", st) or "").upper()
        # exact match: AccountStatus also has INACTIVE, which a suffix test would accept
        return Account(equity=float(a.equity), cash=float(a.cash), crypto_enabled=status == "ACTIVE")

    def get_positions(self) -> dict[str, float]:
        out = {}
        for p in self.trading.get_all_positions():
            if str(p.asset_class).lower().endswith("crypto"):
                out[_norm(p.symbol)] = float(p.qty)
        return out

    # -- market data
    def get_quote(self, symbol: str) -> Quote:
        from alpaca.data.requests import CryptoLatestQuoteRequest
        q = self.data.get_crypto_latest_quote(CryptoLatestQuoteRequest(symbol_or_symbols=symbol))[symbol]
        ts = q.timestamp if q.timestamp.tzinfo else q.timestamp.replace(tzinfo=timezone.utc)
        return Quote(bid=float(q.bid_price), ask=float(q.ask_price), ts=ts)

    def get_asset(self, symbol: str):
        """Raw alpaca-py Asset. alpaca-py puts the symbol straight into the URL path, so
        "BTC/USD" would become /assets/BTC/USD. Use the slashless form; fall back to an
        encoded slash on a 404."""
        try:
            return self.trading.get_asset(symbol.replace("/", ""))
        except Exception as e:
            if not is_not_found(e):
                raise
            from urllib.parse import quote
            return self.trading.get_asset(quote(symbol, safe=""))

    def get_asset_rules(self, symbol: str) -> AssetRules:
        a = self.get_asset(symbol)
        return AssetRules(min_order_size=float(a.min_order_size or 0),
                          min_trade_increment=float(a.min_trade_increment or 0),
                          price_increment=float(a.price_increment or 0))

    # -- orders
    def _submit(self, req) -> str:
        from alpaca.common.exceptions import APIError
        try:
            return str(self.trading.submit_order(req).id)
        except APIError as e:
            raise OrderRejected(str(e)) from e

    def submit_limit(self, symbol, side, qty, price, client_id) -> str:
        from alpaca.trading.enums import OrderSide, TimeInForce
        from alpaca.trading.requests import LimitOrderRequest
        return self._submit(LimitOrderRequest(symbol=symbol, qty=qty9(qty), limit_price=price,
                                              side=OrderSide(side), time_in_force=TimeInForce.GTC,
                                              client_order_id=client_id))

    def submit_market(self, symbol, side, qty, client_id) -> str:
        from alpaca.trading.enums import OrderSide, TimeInForce
        from alpaca.trading.requests import MarketOrderRequest
        return self._submit(MarketOrderRequest(symbol=symbol, qty=qty9(qty), side=OrderSide(side),
                                               time_in_force=TimeInForce.IOC, client_order_id=client_id))

    def get_order(self, order_id: str) -> OrderStatus:
        o = self.trading.get_order_by_id(order_id)
        st = str(o.status.value if hasattr(o.status, "value") else o.status).lower()
        return OrderStatus(order_id=str(o.id), status=st, filled_qty=float(o.filled_qty or 0),
                           filled_avg_price=float(o.filled_avg_price) if o.filled_avg_price else None)

    def cancel(self, order_id: str) -> None:
        try:
            self.trading.cancel_order_by_id(order_id)
        except Exception as e:
            # Usually "already filled/canceled". The caller always re-reads status afterwards.
            log.info("cancel %s: %s", order_id, e)

    def find_order_by_client_id(self, client_id: str) -> OrderStatus | None:
        # Only a definite "not found" means the order never reached Alpaca. Any other error
        # (timeout, 5xx, auth) must propagate: crash recovery would otherwise mark a live,
        # possibly filling order as never_submitted and lose track of it.
        try:
            o = self.trading.get_order_by_client_id(client_id)
        except Exception as e:
            if is_not_found(e):
                return None
            raise
        return self.get_order(str(o.id))

    FEE_PAGE = 100

    def get_fee_activities(self, page_token: str | None = None, max_pages: int = 50) -> list[dict]:
        """Crypto fee records (activity type CFEE) from GET /v2/account/activities/CFEE, oldest
        first, after record id `page_token`. Pages through results: one request returns at most
        100, and without paging the sync froze at the first 100 records forever.
        alpaca-py 0.45 has no wrapper, so this uses the client's raw REST call. The schema is
        stored as-is; the field mapping is verified once real paper data exists (DECISIONS D-015)."""
        out: list[dict] = []
        token = page_token
        for _ in range(max_pages):
            params = {"direction": "asc", "page_size": self.FEE_PAGE}
            if token:
                params["page_token"] = token
            try:
                rows = self.trading.get("/account/activities/CFEE", params)
            except Exception as e:
                # Bookkeeping only and idempotent: keep what we have, the next cycle resumes.
                log.warning("CFEE fetch failed: %s", e)
                break
            rows = list(rows) if isinstance(rows, list) else []
            out += rows
            if len(rows) < self.FEE_PAGE or not rows[-1].get("id"):
                break
            token = rows[-1]["id"]
        return out
