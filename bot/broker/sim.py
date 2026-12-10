"""Simulated broker: used for tests, dry runs, and shadow books (4h variant, SOL) that run on
live quotes without their own Alpaca account.

Conservative by default: limit orders never fill (fill_limits=False), so every order falls
back to a taker market fill at the ask (buy) / bid (sell). That matches the backtest's
worst-case taker assumption. Fees on buys are taken in the coin, as on Alpaca.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable

from bot.broker.base import Account, AssetRules, Broker, OrderRejected, OrderStatus, Quote


class SimBroker(Broker):
    name = "sim"

    def __init__(self, cash: float, quote_fn: Callable[[str], Quote], fill_limits: bool = False,
                 rules: AssetRules | None = None, reject_all: bool = False,
                 cancel_lag: int = 0, fill_during_cancel: bool = False):
        self.cash = cash
        self.positions: dict[str, float] = {}
        self.quote_fn = quote_fn
        self.fill_limits = fill_limits
        self.rules = rules or AssetRules(min_order_size=1e-6, min_trade_increment=1e-9, price_increment=0.01)
        self.reject_all = reject_all
        # Alpaca cancels are asynchronous: with cancel_lag > 0 a cancel leaves the order in
        # "pending_cancel" for that many get_order calls; fill_during_cancel makes it FILL then
        # (the race that can over-trade if the executor treats pending_cancel as final).
        self.cancel_lag = cancel_lag
        self.fill_during_cancel = fill_during_cancel
        self.orders: dict[str, dict] = {}
        self._next_id = 1

    def snapshot(self) -> dict:
        """JSON-safe state for restarts: account, the next order id, and every order that is not
        final yet (crash recovery may still query those; final ones are never asked about again)."""
        live = {k: v for k, v in self.orders.items()
                if not OrderStatus(k, v["status"], v["filled_qty"], v["filled_avg_price"]).is_terminal}
        return {"cash": self.cash, "positions": dict(self.positions), "orders": live,
                "next_id": self._next_id}

    def restore(self, saved: dict) -> None:
        self.cash, self.positions = saved["cash"], dict(saved["positions"])
        self.orders = dict(saved.get("orders", {}))
        self._next_id = int(saved.get("next_id", 1))

    def get_account(self) -> Account:
        eq = self.cash + sum(q * self.quote_fn(s).mid for s, q in self.positions.items())
        return Account(equity=eq, cash=self.cash, crypto_enabled=True)

    def get_positions(self) -> dict[str, float]:
        return {s: q for s, q in self.positions.items() if q > 0}

    def get_quote(self, symbol: str) -> Quote:
        return self.quote_fn(symbol)

    def get_asset_rules(self, symbol: str) -> AssetRules:
        return self.rules

    def _fill(self, oid: str, price: float, fee_rate: float) -> None:
        o = self.orders[oid]
        qty = o["qty"]
        if o["side"] == "buy":
            self.cash -= qty * price
            self.positions[o["symbol"]] = self.positions.get(o["symbol"], 0.0) + qty * (1 - fee_rate)  # fee in coin
        else:
            qty = min(qty, self.positions.get(o["symbol"], 0.0))
            self.positions[o["symbol"]] = self.positions.get(o["symbol"], 0.0) - qty
            self.cash += qty * price * (1 - fee_rate)                                          # fee in USD
        o.update(status="filled", filled_qty=qty, filled_avg_price=price)

    def _new(self, symbol, side, qty, kind, price, client_id) -> str:
        if self.reject_all:
            raise OrderRejected("sim: rejected")
        oid = f"sim-{self._next_id}"
        self._next_id += 1
        self.orders[oid] = dict(symbol=symbol, side=side, qty=qty, kind=kind, price=price, client_id=client_id,
                                status="new", filled_qty=0.0, filled_avg_price=None,
                                created=datetime.now(timezone.utc).isoformat())
        return oid

    def submit_limit(self, symbol, side, qty, price, client_id) -> str:
        oid = self._new(symbol, side, qty, "limit", price, client_id)
        if self.fill_limits:
            self._fill(oid, price, self.maker_fee)
        return oid

    def submit_market(self, symbol, side, qty, client_id) -> str:
        oid = self._new(symbol, side, qty, "market", None, client_id)
        q = self.quote_fn(symbol)
        self._fill(oid, q.ask if side == "buy" else q.bid, self.taker_fee)
        return oid

    def get_order(self, order_id: str) -> OrderStatus:
        o = self.orders[order_id]
        if o["status"] == "pending_cancel":
            o["lag"] -= 1
            if o["lag"] <= 0:
                if self.fill_during_cancel:
                    self._fill(order_id, o["price"], self.maker_fee)
                else:
                    o["status"] = "canceled"
        return OrderStatus(order_id, o["status"], o["filled_qty"], o["filled_avg_price"])

    def cancel(self, order_id: str) -> None:
        o = self.orders[order_id]
        if o["status"] == "new":
            if self.cancel_lag > 0:
                o.update(status="pending_cancel", lag=self.cancel_lag)
            else:
                o["status"] = "canceled"

    def find_order_by_client_id(self, client_id: str) -> OrderStatus | None:
        for oid, o in self.orders.items():
            if o["client_id"] == client_id:
                return self.get_order(oid)
        return None
