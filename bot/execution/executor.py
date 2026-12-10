"""Order execution (PREREGISTRATION / CLAUDE.md §4.6).

Passive limit at best bid (buy) / best ask (sell), re-quoted every 2 minutes for up to 30
minutes, then a market (taker) order for whatever is left. Every order is approved by the risk
manager and written to the store BEFORE it is sent, so a crash at any point is recoverable.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from bot.broker.base import Broker, OrderRejected, OrderStatus
from bot.risk.manager import RiskManager
from bot.state.store import Store

REQUOTE_EVERY = timedelta(minutes=2)
MAX_PASSIVE = timedelta(minutes=30)
POLL = timedelta(seconds=10)
SETTLE_POLLS = 30   # after a cancel / market order: up to 30 x 1s waiting for a final status


@dataclass
class ExecResult:
    side: str
    requested_qty: float
    filled_qty: float = 0.0       # gross coin quantity traded
    net_coin_change: float = 0.0  # what the position should change by (buys: net of coin fee)
    notional: float = 0.0
    status: str = "skipped"       # skipped | done | partial | blocked | rejected
    note: str = ""


def round_down(x: float, step: float) -> float:
    return math.floor(x / step + 1e-9) * step if step > 0 else x


def round_price(p: float, step: float, side: str) -> float:
    if step <= 0:
        return p
    f = math.floor if side == "buy" else math.ceil  # stay passive: never cross the spread
    return round(f(p / step + (1e-9 if side == "buy" else -1e-9)) * step, 10)


class Executor:
    def __init__(self, broker: Broker, risk: RiskManager, store: Store,
                 clock: Callable[[], datetime] | None = None, sleep: Callable[[float], None] | None = None,
                 requote_every: timedelta = REQUOTE_EVERY, max_passive: timedelta = MAX_PASSIVE,
                 poll: timedelta = POLL, min_notional: float = 1.0):
        self.b, self.risk, self.store = broker, risk, store
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.sleep = sleep or time.sleep
        self.requote_every, self.max_passive, self.poll = requote_every, max_passive, poll
        self.min_notional = min_notional
        # Client order ids must stay unique across restarts (Alpaca rejects a reused id, and the
        # store's primary key would too), so the sequence continues from the orders on record.
        self._seq = store.order_count()

    def _cid(self, cycle: str, symbol: str) -> str:
        self._seq += 1
        return f"{cycle}-{symbol.replace('/', '')}-{self._seq}"

    def _record(self, res: ExecResult, symbol, side, st: OrderStatus, cycle, intended_price, order_price,
                liquidity, spread_bps, requotes, client_id, delta_qty) -> None:
        """Log the fill INCREMENT `delta_qty` of order `st`."""
        if delta_qty <= 0:
            return
        px = st.filled_avg_price or order_price or intended_price
        rate = self.b.maker_fee if liquidity == "maker" else self.b.taker_fee
        if side == "buy":   # Alpaca takes the fee in the coin received
            fee, fee_asset, net = delta_qty * rate, symbol.split("/")[0], delta_qty * (1 - rate)
        else:               # ... and in USD on sells
            fee, fee_asset, net = delta_qty * px * rate, "USD", -delta_qty
        res.filled_qty += delta_qty
        res.net_coin_change += net
        res.notional += delta_qty * px
        self.store.record_fill(cycle=cycle, symbol=symbol, side=side, intended_price=intended_price,
                               order_price=order_price, fill_price=px, qty=delta_qty, notional=delta_qty * px,
                               fee_est=fee, fee_asset=fee_asset, liquidity=liquidity, spread_bps=spread_bps,
                               requotes=requotes, client_id=client_id, broker_id=st.order_id)

    def _settle(self, oid: str) -> OrderStatus:
        """Poll until the order can no longer fill (Alpaca cancels are asynchronous)."""
        st = self.b.get_order(oid)
        for _ in range(SETTLE_POLLS):
            if st.is_terminal:
                break
            self.sleep(1)
            st = self.b.get_order(oid)
        return st

    def _unsettled(self, res: ExecResult, symbol: str, cycle: str, cid: str, st: OrderStatus) -> ExecResult:
        """An order whose final quantity is unknown: place NOTHING more this cycle. The order stays
        'submitted' in the store, so recovery at the start of the next cycle settles and books it."""
        res.status, res.note = "blocked", f"order {st.order_id} not final ({st.status}); left for recovery"
        self.store.event("error", f"{cycle} {symbol} {res.note} [{cid}]")
        return res

    def rebalance(self, symbol: str, delta_qty: float, intended_price: float, cycle: str,
                  post_trade_weights: dict[str, float], held_qty: float = 0.0) -> ExecResult:
        """Trade `delta_qty` coins (+ buy / - sell). Sells never exceed `held_qty`."""
        side = "buy" if delta_qty > 0 else "sell"
        rules = self.b.get_asset_rules(symbol)
        qty = abs(delta_qty)
        if side == "sell":
            qty = min(qty, held_qty)
        qty = round_down(qty, rules.min_trade_increment)
        res = ExecResult(side=side, requested_qty=qty)
        if qty < rules.min_order_size or qty * intended_price < self.min_notional:
            res.note = f"below minimum (qty {qty}, min {rules.min_order_size}, ~${qty * intended_price:.2f})"
            self.store.event("info", f"{cycle} {symbol} skip: {res.note}")
            return res

        intended, remaining, requotes = qty, qty, 0

        def left(rem: float) -> bool:  # anything still worth (and allowed) to trade?
            return rem > 1e-12 and rem >= rules.min_order_size

        start = self.clock()
        while left(remaining) and self.clock() - start < self.max_passive:
            q = self.b.get_quote(symbol)
            if self.risk.check_quote_fresh(q.ts):  # can't price safely on stale data, either side
                res.status, res.note = "blocked", "stale quote"
                return res
            price = round_price(q.bid if side == "buy" else q.ask, rules.price_increment, side)
            chk = self.risk.approve_order(side, remaining, intended, price, q.mid, post_trade_weights)
            if not chk.ok:
                res.status, res.note = "blocked", chk.reason
                self.store.event("warning", f"{cycle} {symbol} order blocked: {chk.reason}")
                return res
            cid = self._cid(cycle, symbol)
            self.store.record_order_intent(cid, symbol, side, "limit", remaining, price, cycle)
            try:
                oid = self.b.submit_limit(symbol, side, remaining, price, cid)
            except OrderRejected as e:
                self.store.update_order(cid, status="rejected")
                self.store.event("warning", f"{cycle} {symbol} limit rejected: {e}")
                if self.risk.record_rejection(str(e)):
                    res.status, res.note = "rejected", "rejection loop"
                    return res
                self.sleep(self.poll.total_seconds())
                continue
            self.store.update_order(cid, broker_id=oid, status="submitted")
            placed = self.clock()
            st = self.b.get_order(oid)
            while st.is_open and self.clock() - placed < self.requote_every:
                self.sleep(self.poll.total_seconds())
                st = self.b.get_order(oid)
            if st.is_open:
                self.b.cancel(oid)
                requotes += 1
            st = self._settle(oid)
            if not st.is_terminal:
                return self._unsettled(res, symbol, cycle, cid, st)
            with self.store.transaction():   # fill + final status: both or neither
                self.store.update_order(cid, status=st.status)
                self._record(res, symbol, side, st, cycle, intended_price, price, "maker", q.spread_bps,
                             requotes, cid, st.filled_qty)
            remaining = round_down(intended - res.filled_qty, rules.min_trade_increment)

        if left(remaining):  # passive window over: take liquidity
            q = self.b.get_quote(symbol)
            if self.risk.check_quote_fresh(q.ts):  # the price sanity check needs a live mid
                res.status, res.note = "blocked", "stale quote"
                return res
            chk = self.risk.approve_order(side, remaining, intended, None, q.mid, post_trade_weights)
            if not chk.ok:
                res.status, res.note = "blocked", chk.reason
                return res
            cid = self._cid(cycle, symbol)
            self.store.record_order_intent(cid, symbol, side, "market", remaining, None, cycle)
            try:
                oid = self.b.submit_market(symbol, side, remaining, cid)
            except OrderRejected as e:
                self.store.update_order(cid, status="rejected")
                self.risk.record_rejection(str(e))
                res.status, res.note = "rejected", str(e)
                return res
            self.store.update_order(cid, broker_id=oid, status="submitted")
            st = self._settle(oid)
            if not st.is_terminal:
                return self._unsettled(res, symbol, cycle, cid, st)
            with self.store.transaction():   # fill + final status: both or neither
                self.store.update_order(cid, status=st.status)
                self._record(res, symbol, side, st, cycle, intended_price, None, "taker", q.spread_bps,
                             requotes, cid, st.filled_qty)
            remaining = round_down(intended - res.filled_qty, rules.min_trade_increment)
        res.status = "partial" if left(remaining) else "done"
        return res


def recover_unresolved_orders(broker: Broker, store: Store,
                              sleep: Callable[[float], None] = time.sleep) -> dict[str, float]:
    """After a crash: settle every order written as 'intent'/'submitted'. Open orders are
    canceled; any filled quantity is logged. Returns {symbol: net coin change} for the ledger."""
    changes: dict[str, float] = {}
    for o in store.unresolved_orders():
        st = broker.get_order(o["broker_id"]) if o["broker_id"] else broker.find_order_by_client_id(o["client_id"])
        if st is None:
            store.update_order(o["client_id"], status="never_submitted")
            continue
        if st.is_open:
            broker.cancel(st.order_id)
        for _ in range(SETTLE_POLLS):   # cancels are asynchronous: give them ~30 s to settle
            if st.is_terminal:
                break
            sleep(1)
            st = broker.get_order(st.order_id)
        if not st.is_terminal:
            # Still able to fill (e.g. pending_cancel): booking it now could count a fill twice
            # or miss one. Raise; the runner backs off and recovery retries next attempt.
            raise RuntimeError(f"recovery: order {o['client_id']} not final yet ({st.status})")
        if st.filled_qty > 0:
            liq = "maker" if o["kind"] == "limit" else "taker"
            rate = broker.maker_fee if liq == "maker" else broker.taker_fee
            px = st.filled_avg_price or o["limit_price"] or 0.0
            net = st.filled_qty * (1 - rate) if o["side"] == "buy" else -st.filled_qty
            changes[o["symbol"]] = changes.get(o["symbol"], 0.0) + net
            store.record_fill(cycle=o["cycle"], symbol=o["symbol"], side=o["side"], intended_price=None,
                              order_price=o["limit_price"], fill_price=px, qty=st.filled_qty,
                              notional=st.filled_qty * px,
                              fee_est=st.filled_qty * rate * (1 if o["side"] == "buy" else px),
                              fee_asset=o["symbol"].split("/")[0] if o["side"] == "buy" else "USD",
                              liquidity=liq + "(recovered)", spread_bps=None, requotes=None,
                              client_id=o["client_id"], broker_id=st.order_id)
        store.update_order(o["client_id"], broker_id=st.order_id, status=st.status)
        store.event("warning", f"recovered order {o['client_id']}: {st.status}, filled {st.filled_qty}")
    return changes
