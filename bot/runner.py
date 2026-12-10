"""Live/paper runner (CLAUDE.md §6). Wakes at each bar close + 2 minutes and runs the pipeline:

  1. settle any orders left over from a crash
  2. refresh bars and verify the expected bar exists (retries, then halts)
  3. reconcile internal ledger vs broker positions (halts on mismatch)
  4. equity kill switches (drawdown from peak, daily loss)
  5. signals -> target weights (the same pure functions as the backtest)
  6. rebalance rule -> executor -> risk manager -> broker
  7. persist state, equity, heartbeat, alerts

A "book" is one strategy instance on one account: e.g. the daily variant on Alpaca paper, the
4h variant and the SOL shadow on simulated brokers fed by live quotes.

Usage:
    python -m bot.runner              # run forever
    python -m bot.runner --once       # run any due cycle now, then exit
"""
from __future__ import annotations

import argparse
import logging
import math
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import pandas as pd
import yaml

from bot.broker.base import Broker
from bot.execution.executor import Executor, recover_unresolved_orders
from bot.monitor.alerts import Alerter
from bot.risk.manager import RiskManager
from bot.state.store import Store
from bot.strategy.rebalance import needs_trade, portfolio_weights
from bot.strategy.signals import BAR_LEN, BARS_PER_DAY, StrategyParams, compute_asset_signals

log = logging.getLogger("runner")
SETTLE = timedelta(minutes=2)
BAR_RETRIES = 10                    # x 60s before a missing bar halts the book


@dataclass
class Book:
    name: str
    variant: str
    assets: list[str]
    alloc: dict[str, float]
    broker: Broker
    store: Store
    risk: RiskManager
    alert: Callable[[str, str], None]
    # (symbol, hour_start) -> second-source close of that hour or None; None disables (tests)
    ref_close_fn: Callable[[str, pd.Timestamp], float | None] | None = None
    executor: Executor = field(init=False)

    def __post_init__(self):
        from bot.broker.sim import SimBroker
        # A simulated broker that never fills limits assumes taker fills (the backtest's worst
        # case), so waiting 30 minutes for a maker fill would only waste time.
        passive = timedelta(0) if isinstance(self.broker, SimBroker) and not self.broker.fill_limits else None
        kw = {"max_passive": passive} if passive is not None else {}
        if hasattr(self.alert, "beat_if_due"):   # keep the heartbeat alive during re-quote waits
            kw["sleep"] = pulsing_sleep(self.alert)
        self.executor = Executor(self.broker, self.risk, self.store, **kw)


def pulsing_sleep(alerter, sleep: Callable[[float], None] = time.sleep) -> Callable[[float], None]:
    """time.sleep that first sends a (throttled) heartbeat. A cycle can block the main loop for
    an hour or more (30-minute passive window per asset, bar retries); without this the
    external dead-man check (HEARTBEAT_URL, 15-minute grace) fired on ordinary trade days."""
    def _sleep(seconds: float) -> None:
        alerter.beat_if_due()
        sleep(seconds)
    return _sleep


# --------------------------------------------------------------------------- pure helpers

def expected_bar(variant: str, now: datetime) -> pd.Timestamp:
    """Label (start time) of the most recent bar that has fully closed by `now`."""
    t = pd.Timestamp(now).tz_convert("UTC")
    length = BAR_LEN[variant]
    return t.floor("D" if variant == "daily" else "4h") - length


def _entry_trigger(closes: pd.Series, n_bars: int) -> float | None:
    """The next close that would equal the highest close of the last n_bars (incl. itself)."""
    return float(closes.iloc[-(n_bars - 1):].max()) if len(closes) >= n_bars else None


def compute_targets(bars: dict, assets: list[str], alloc: dict[str, float], variant: str,
                    upto: pd.Timestamp) -> dict:
    """Live signal step: asset targets, change flags and sub-model states at bar `upto`, using
    only bars <= upto. Calls exactly the functions the backtest uses."""
    key = "daily" if variant == "daily" else "4h"
    params = StrategyParams(variant=variant)
    asset_t, changed, subs, sigma, last_close = {}, {}, {}, {}, {}
    for a in assets:
        b = bars[a][key]["close"]
        b = b[b.index <= upto]
        d = bars[a]["daily"]["close"]
        d = d[d.index + pd.Timedelta(days=1) <= upto + BAR_LEN[variant]]  # only completed days
        sig = compute_asset_signals(b, d, params)
        t = sig["targets"]
        asset_t[a] = float(t["target"].iloc[-1])
        changed[a] = t["changed"]                     # full series; caller looks at missed bars too
        sigma[a] = float(t["sigma"].iloc[-1])
        subs[a] = {str(n): {"long": bool(sm["long"].iloc[-1]),
                            "stop": None if pd.isna(sm["stop"].iloc[-1]) else float(sm["stop"].iloc[-1]),
                            # informational only (bot.status): a next close >= this is a new n-high
                            # (n is in DAYS; the 4h variant's window is n * 6 bars)
                            "entry_trigger": _entry_trigger(b, n * BARS_PER_DAY[variant])}
                   for n, sm in sig["submodels"].items()}
        last_close[a] = float(b.iloc[-1])
    return {"asset_targets": asset_t, "weights": portfolio_weights(asset_t, alloc),
            "changed": changed, "submodels": subs, "sigma": sigma, "close": last_close}


def submodel_transitions(prev: dict | None, new: dict, closes: dict, bar) -> list[tuple]:
    """Rows for Store.record_submodel_events. With no previous state (first cycle), sub-models
    that are already long are logged as 'initial_long' so a later exit pairs with something."""
    rows = []
    for a, subs in new.items():
        for n, v in subs.items():
            was = None if prev is None else prev.get(a, {}).get(n, {}).get("long")
            if was is None:
                if v["long"]:
                    rows.append((str(bar), a, int(n), "initial_long", closes.get(a), v["stop"]))
            elif v["long"] != was:
                rows.append((str(bar), a, int(n), "entry" if v["long"] else "exit", closes.get(a), v["stop"]))
    return rows


# --------------------------------------------------------------------------- the cycle

def run_cycle(book: Book, now: datetime, data_fn: Callable[[list[str]], dict],
              sleep: Callable[[float], None] = time.sleep) -> str:
    """Process the latest closed bar for `book` if not yet processed. Returns a status string."""
    st, risk = book.store, book.risk
    exp = expected_bar(book.variant, now)
    last = st.get("last_bar")
    if last is not None and pd.Timestamp(last) >= exp:
        return "up-to-date"
    cycle = f"{book.name}-{exp.strftime('%Y%m%dT%H%M')}"

    # 1. crash recovery. Atomic: a recovered fill and its order status commit together, so a
    #    crash can never log a fill twice or lose it. Expected positions are derived from the
    #    trade log (Store.expected_positions), so nothing else needs updating.
    with st.transaction():
        recover_unresolved_orders(book.broker, st, sleep=sleep)   # recovered fills land in the trade log

    # 2. bars
    bars = None
    for _ in range(BAR_RETRIES):
        bars = data_fn(book.assets)
        key = "daily" if book.variant == "daily" else "4h"
        latest = min(bars[a][key].index[-1] for a in book.assets)
        if latest >= exp:
            break
        sleep(60)
    if risk.check_bar_present(exp, latest):
        st.event("critical", f"{cycle}: missing bar; halted")
        return "halted: missing bar"   # no signal can be computed without the bar
    bad = new_bar_problem(book, bars, key, exp)
    if bad:                            # bad data must not become an order, exits included
        risk.halt(bad)
        return "halted: unconfirmed bar"

    # 3. reconcile
    positions = book.broker.get_positions()
    ledger = st.expected_positions()
    if ledger is None:                      # first ever run: adopt the broker's view
        st.set_ledger(positions)
        ledger = dict(positions)
        st.event("info", f"{cycle}: ledger initialized from broker {positions}")
    rules = {a: book.broker.get_asset_rules(a) for a in book.assets}
    risk.check_reconciliation(ledger, positions, {a: 2 * r.min_trade_increment for a, r in rules.items()})

    # 4. equity kill switches
    acct = book.broker.get_account()
    equity_checks(book, acct.equity, now)

    # 5. signals
    sig = compute_targets(bars, book.assets, book.alloc, book.variant, exp)
    prev_subs = st.get("submodels")
    st.record_submodel_events(submodel_transitions(prev_subs, sig["submodels"], sig["close"], exp))
    if last is not None and exp - pd.Timestamp(last) > BAR_LEN[book.variant]:
        missed = int((exp - pd.Timestamp(last)) / BAR_LEN[book.variant]) - 1
        st.event("warning", f"{cycle}: {missed} bar(s) since {last} were not processed live; sub-model "
                            "transitions inside that gap are not in submodel_events (recompute from bars)")
    st.set("submodels", sig["submodels"])
    st.set("signals_at", {"bar": str(exp), "asset_targets": sig["asset_targets"], "weights": sig["weights"],
                          "sigma": sig["sigma"], "close": sig["close"],
                          "prev_submodels": prev_subs})

    # 6. rebalance
    pending = st.get("pending", {})
    quotes = {a: book.broker.get_quote(a) for a in book.assets}
    equity = acct.equity
    cur_w = {a: positions.get(a, 0.0) * quotes[a].mid / equity if equity > 0 else 0.0 for a in book.assets}
    trades = []
    for a in book.assets:
        ch = sig["changed"][a]
        since = pd.Timestamp(last) if last is not None else exp - BAR_LEN[book.variant]
        changed = bool(ch[(ch.index > since) & (ch.index <= exp)].any()) or bool(pending.get(a))
        tgt = sig["weights"][a]
        if not needs_trade(tgt, cur_w[a], changed):
            continue
        mid = quotes[a].mid
        held = positions.get(a, 0.0)
        delta_qty = -held if tgt == 0 else (tgt * equity - held * mid) / mid
        post = dict(cur_w)
        post[a] = tgt
        intended_price = float(bars[a]["daily" if book.variant == "daily" else "4h"]["close"].loc[exp])
        res = book.executor.rebalance(a, delta_qty, intended_price, cycle, post, held_qty=held)
        pending[a] = res.status in ("partial", "blocked", "rejected")
        if res.filled_qty > 0:
            trades.append(f"{res.side} {res.filled_qty:.8f} {a} (~${res.notional:,.2f}) -> target {tgt:.1%}")
        if res.status not in ("done", "skipped"):
            book.alert("warning", f"{a}: execution {res.status}: {res.note}")
    st.set("pending", pending)

    # 7. persist: re-read the broker (source of truth), reconcile our expectation, then sync.
    #    A symbol with an order still in flight (left for recovery, D-016) is not reconciled or
    #    synced now: the broker may already hold part of that fill, and recovery will book the
    #    whole fill next cycle; syncing now would count it twice.
    positions = book.broker.get_positions()
    expected = st.expected_positions()
    inflight = {o["symbol"] for o in st.unresolved_orders()}
    settled = [a for a in set(expected) | set(positions) if a not in inflight]
    risk.check_reconciliation({a: expected.get(a, 0.0) for a in settled}, {a: positions.get(a, 0.0) for a in settled},
                              {a: 2 * r.min_trade_increment for a, r in rules.items()})
    new_ledger = {a: q for a, q in positions.items() if a not in inflight}
    new_ledger.update({a: expected.get(a, 0.0) for a in inflight})
    if inflight:
        st.event("warning", f"{cycle}: order(s) in flight for {sorted(inflight)}; reconciliation deferred to recovery")
    st.set_ledger(new_ledger)
    acct = book.broker.get_account()
    st.record_equity(acct.equity, acct.cash, positions)
    try:  # actual fees charged (for failure criterion #3); never let this break a cycle
        st.record_fee_activities(book.broker.get_fee_activities(st.last_fee_activity_id()))
    except Exception as e:
        st.event("warning", f"fee activity sync failed: {e!r}")
    st.set("last_bar", str(exp))
    for t in trades:
        book.alert("trade", t)
    status = f"processed {exp} trades={len(trades)} halted={risk.halted}"
    st.event("info", f"{cycle}: {status}")
    return status


def equity_checks(book: Book, equity: float, now: datetime) -> bool:
    """Drawdown-from-peak and daily-loss kill switches. Peak and start-of-UTC-day equity are
    persisted in the store, so a restart cannot reset (and thereby loosen) either baseline."""
    apply_cashflows(book, equity)
    peak = max(book.store.get("peak_equity", equity), equity)
    book.store.set("peak_equity", peak)
    day = now.strftime("%Y-%m-%d")
    if book.store.get("sod_date") != day:
        # Start-of-day equity = the last equity seen in the hour before 00:00 UTC, if any. Taking
        # the first reading AFTER midnight would let a drop during a restart/outage across
        # midnight go unseen by the daily-loss switch.
        sod = equity
        last = book.store.get("last_equity")
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if last is not None and midnight - timedelta(hours=1) <= datetime.fromisoformat(last[0]) < midnight:
            sod = last[1]
        book.store.set("sod_date", day)
        book.store.set("sod_equity", sod)
    book.store.set("last_equity", [now.isoformat(), equity])
    return book.risk.check_equity(equity, peak, book.store.get("sod_equity", equity))


LARGE_MOVE = 0.25        # CLAUDE.md §7: single-bar moves beyond this are flagged for review
VENUE_CONFIRM = 0.03     # ...and accepted live only if the venue's mid is within 3% of the close
CROSS_SOURCE_TOL = 0.03  # D-027: new close vs Alpaca's own bar (history: p99 < 14 bps, worst 1.7%)
CROSS_SOURCE_ASSETS = ("BTC/USD", "ETH/USD")   # SOL's Alpaca bars are unreliable (D-009)


def new_bar_problem(book: Book, bars: dict, key: str, exp: pd.Timestamp) -> str | None:
    """Sanity of the bar about to be traded on. A non-positive/NaN close is always a problem. A
    move > 25% is real on some days (BTC -37% on 2020-03-12), so it is not refused outright:
    it is accepted when Alpaca's live mid confirms the new close, otherwise it is a problem
    (a bad print in the bar source would otherwise become an order). Returns the reason."""
    for a in book.assets:
        c = bars[a][key]["close"].loc[:exp]
        close = float(c.iloc[-1])
        if not math.isfinite(close) or close <= 0:
            return f"bad close {close} for {a} bar {exp}"
        if book.ref_close_fn is not None and a in CROSS_SOURCE_ASSETS:
            last_hour = exp + BAR_LEN[book.variant] - pd.Timedelta(hours=1)   # the bar's final hour
            try:
                ref = book.ref_close_fn(a, last_hour)
            except Exception as e:      # second source down: note it, D-026 still applies
                ref = None
                book.store.event("warning", f"cross-source check skipped for {a} {exp}: {e!r}")
            if ref is not None and abs(close / ref - 1) > CROSS_SOURCE_TOL:
                return (f"bar source disagrees on {a}: bar {exp} close {close:,.2f} vs Alpaca's own "
                        f"{last_hour:%Y-%m-%d %H:00} bar {ref:,.2f} ({close / ref - 1:+.1%}); check the bar source")
        if len(c) < 2:
            continue
        move = close / float(c.iloc[-2]) - 1
        if abs(move) <= LARGE_MOVE:
            continue
        mid = book.broker.get_quote(a).mid      # an error here fails the cycle; it is retried
        if abs(mid / close - 1) > VENUE_CONFIRM:
            return (f"unconfirmed large move on {a}: bar {exp} close {close:,.2f} ({move:+.1%}) "
                    f"vs venue mid {mid:,.2f}; check the bar source before clearing")
        book.store.event("warning", f"large move on {a}: {move:+.1%} at {exp}, confirmed by venue mid {mid:,.2f}")
    return None


def apply_cashflows(book: Book, equity: float) -> None:
    """Rescale the kill-switch baselines for owner deposits/withdrawals recorded since the last
    check (D-022), so a transfer moves neither drawdown-from-peak nor the daily-loss figure.
    Pre-flow equity is taken as (current equity - flows): exact if no price move since the
    transfer, otherwise off by (move x flow share), which is second order. A flow recorded
    before it reached the account is mis-scaled: a deposit can then trip a (fail-safe) halt."""
    st = book.store
    flows = st.cashflows_after(st.get("cashflow_applied_id", 0))
    if not flows:
        return
    total = sum(f["amount"] for f in flows)
    pre = equity - total
    if pre <= 0:   # left unapplied: it is applied correctly once the money actually lands
        book.risk.halt(f"cash flow of {total:+.2f} recorded but equity is only {equity:.2f}: "
                       "record deposits only after they show in the account")
        return
    k = equity / pre
    with st.transaction():
        for key in ("peak_equity", "sod_equity"):
            if st.get(key) is not None:
                st.set(key, st.get(key) * k)
        if st.get("last_equity") is not None:      # may become the next start-of-day baseline
            ts, e = st.get("last_equity")
            st.set("last_equity", [ts, e * k])
        st.set("cashflow_applied_id", flows[-1]["id"])
        st.event("info", f"applied cash flow(s) {total:+.2f} to kill-switch baselines")


def clock_check(books: list[Book], skew_fn: Callable[[], float]) -> float | None:
    """Halt every book if the local clock is off (D-019). An unreachable time server only warns:
    network trouble is caught by the missing-bar and stale-quote checks instead."""
    try:
        skew = skew_fn()
    except Exception as e:
        log.warning("clock check skipped: %r", e)
        return None
    for b in books:
        b.risk.check_clock_skew(skew)
    return skew


def watchdog(book: Book, now: datetime) -> None:
    """Between cycles: intraday equity kill switches."""
    equity_checks(book, book.broker.get_account().equity, now)


# --------------------------------------------------------------------------- wiring

def validate_config(cfg: dict) -> list[str]:
    """Problems in config/settings.yaml that would otherwise surface as a failing-cycle loop at
    00:02 UTC (or worse, two books trading one account). Empty list = OK."""
    import re

    from bot.data.historical import TO_COINBASE
    probs: list[str] = []
    live = set(cfg.get("universe", {}).get("live", []))
    books = cfg.get("books") or []
    if not books:
        return ["no books configured"]
    names = [b.get("name") for b in books]
    if len(set(names)) != len(names):
        probs.append(f"duplicate book names {names}")
    if sum(1 for b in books if b.get("broker") == "alpaca_paper") > 1:
        probs.append("more than one alpaca_paper book: they would trade the same account's positions")
    for b in books:
        n = b.get("name") or "?"
        if not re.fullmatch(r"[a-z0-9_]+", str(n)):
            probs.append(f"{n}: name must be lowercase letters, digits, _ (used in file names)")
        if b.get("variant") not in BAR_LEN:
            probs.append(f"{n}: variant {b.get('variant')!r} not in {sorted(BAR_LEN)}")
        if b.get("broker") not in ("alpaca_paper", "sim"):
            probs.append(f"{n}: broker {b.get('broker')!r} not supported (live trading is not enabled in v1.0)")
        assets, alloc = b.get("assets") or [], b.get("alloc") or {}
        if not assets:
            probs.append(f"{n}: no assets")
        unknown = [a for a in assets if a not in TO_COINBASE]
        if unknown:
            probs.append(f"{n}: unknown symbols {unknown} (known: {sorted(TO_COINBASE)})")
        if set(alloc) != set(assets):
            probs.append(f"{n}: alloc keys {sorted(alloc)} must match assets {sorted(assets)}")
        if any(not isinstance(v, (int, float)) or v <= 0 for v in alloc.values()) or sum(alloc.values()) > 1 + 1e-9:
            probs.append(f"{n}: alloc values must be > 0 and sum to <= 1 (got {alloc})")
        if b.get("broker") == "alpaca_paper" and not set(assets) <= live:
            probs.append(f"{n}: alpaca_paper book trades {sorted(set(assets) - live)} outside universe.live")
    return probs


def build_books(cfg: dict, state_dir: Path, dry_run: bool = False) -> list[Book]:
    """dry_run: every book uses a SimBroker on keyless live Alpaca quotes (no account needed)."""
    probs = validate_config(cfg)
    if probs:
        raise SystemExit("config/settings.yaml problems:\n  " + "\n  ".join(probs))
    from bot.broker.sim import SimBroker
    from bot.data.live import keyless_quote
    books, quote_src = [], None
    for bc in cfg["books"]:
        alert = Alerter(bc["name"], heartbeat_file=state_dir / "heartbeat")
        if dry_run:
            broker = SimBroker(cash=float(bc.get("sim_cash", 1000)), quote_fn=keyless_quote)
        elif bc["broker"] == "alpaca_paper":
            from bot.broker.alpaca import AlpacaBroker
            broker = AlpacaBroker(paper=True)
            quote_src = quote_src or broker
        elif bc["broker"] == "sim":
            quote_fn = quote_src.get_quote if quote_src else keyless_quote
            broker = SimBroker(cash=float(bc.get("sim_cash", 1000)), quote_fn=quote_fn)
        else:
            raise ValueError(f"unsupported broker {bc['broker']} (live trading is not enabled in v1.0)")
        store = Store(state_dir / f"{bc['name']}.sqlite")
        if isinstance(broker, SimBroker):   # sim books persist their simulated account in the store
            saved = store.get("sim_account")
            if saved:
                broker.restore(saved)
        risk = RiskManager(state_dir / f"{bc['name']}.HALT", alert=_halt_logger(store, alert))
        record_halt_clearance(store, risk)
        from bot.data.live import alpaca_hour_close
        books.append(Book(bc["name"], bc["variant"], bc["assets"], bc["alloc"], broker, store, risk, alert,
                          ref_close_fn=alpaca_hour_close))
    return books


def _halt_logger(store: Store, alert: Callable[[str, str], None]) -> Callable[[str, str], None]:
    """Risk-manager alerts (halts and reminders) also go into the book's events table. The halt
    file is deleted when a human clears it, so without this the track record would lose every
    halt that was ever cleared."""
    def log_and_alert(level: str, message: str) -> None:
        try:
            store.event(level, message)
            if message.startswith("HALT:"):
                store.set("halt_open", message)
        finally:
            alert(level, message)        # the phone alert goes out even if the DB write fails
    return log_and_alert


def record_halt_clearance(store: Store, risk: RiskManager) -> None:
    """At startup: a halt recorded in the store whose flag file is gone was cleared by a human."""
    open_halt = store.get("halt_open")
    if open_halt and not risk.halted:
        store.event("info", f"halt cleared by operator (flag file removed) before this start: {open_halt}")
        store.set("halt_open", None)


def acquire_lock(state_dir: Path):
    """Exactly one runner per state directory. Two runners (say the systemd service plus a manual
    `--once`) would both act on the same signal and double the orders. The OS releases the lock
    when the process dies, so a crash never leaves a stale lock behind."""
    import fcntl
    state_dir.mkdir(parents=True, exist_ok=True)
    fh = open(state_dir / "runner.lock", "w")  # noqa: SIM115 - must stay open for the process lifetime
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        raise SystemExit(f"another runner already holds {state_dir / 'runner.lock'}; refusing to start") from None
    fh.write(str(os.getpid()))
    fh.flush()
    return fh


@dataclass
class LoopState:
    last_watch: datetime = datetime.min.replace(tzinfo=timezone.utc)
    retry_after: dict = field(default_factory=dict)   # per-book backoff after a failed cycle
    fails: dict = field(default_factory=dict)


def tick(books: list[Book], now: datetime, loop: LoopState, data_fn: Callable, skew_fn: Callable[[], float],
         sleep: Callable[[float], None] = time.sleep) -> None:
    """One pass of the main loop (every ~30 s): due cycles, backoff, sim persistence, watchdog."""
    from bot.broker.sim import SimBroker
    # Simulated books first: they finish in seconds, while a real book's passive window can take
    # 30+ minutes per asset. Otherwise the shadow 4h book's 00:00 bar would be filled up to an
    # hour late, biasing the slippage the 4h-vs-daily comparison looks at.
    for b in sorted(books, key=lambda x: not isinstance(x.broker, SimBroker)):
        if now < loop.retry_after.get(b.name, now):
            continue
        # wait for bar close + 2 minutes before processing (CLAUDE.md §6)
        if now - (expected_bar(b.variant, now) + BAR_LEN[b.variant]) < SETTLE:
            continue
        try:
            status = run_cycle(b, now, data_fn, sleep=sleep)
            loop.fails[b.name] = 0
            if status != "up-to-date":
                log.info("%s: %s", b.name, status)
        except Exception as e:  # never die silently; back off 1, 2, 4 ... 30 minutes
            loop.fails[b.name] = loop.fails.get(b.name, 0) + 1
            wait = min(2 ** (loop.fails[b.name] - 1), 30)
            loop.retry_after[b.name] = now + timedelta(minutes=wait)
            log.exception("%s cycle failed (attempt %d, retry in %d min)", b.name, loop.fails[b.name], wait)
            b.alert("error", f"cycle failed: {e!r}")
            b.store.event("error", repr(e))
        if isinstance(b.broker, SimBroker):
            b.store.set("sim_account", b.broker.snapshot())
    if now - loop.last_watch >= timedelta(minutes=10):
        clock_check(books, skew_fn)
        for b in books:
            try:
                watchdog(b, now)
            except Exception as e:
                b.alert("error", f"watchdog failed: {e!r}")
        books[0].alert.heartbeat()
        loop.last_watch = now


def main() -> None:
    from bot.data.live import clock_skew_seconds, refresh_bars
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config/settings.yaml")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--dry-run", action="store_true",
                    help="simulated brokers on live keyless quotes; state goes to state/dryrun/")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    from bot.envfile import load_env
    load_env()   # manual runs; under systemd EnvironmentFile= already set these
    cfg = yaml.safe_load(Path(args.config).read_text())
    state_dir = Path(cfg["paths"]["state_dir"]) / ("dryrun" if args.dry_run else "")
    _lock = acquire_lock(state_dir)  # noqa: F841 - held until the process exits
    books = build_books(cfg, state_dir, dry_run=args.dry_run)
    clock_check(books, clock_skew_seconds)   # before any bar is fetched or cached
    loop = LoopState()
    while True:
        tick(books, datetime.now(timezone.utc), loop, refresh_bars, clock_skew_seconds,
             sleep=pulsing_sleep(books[0].alert))
        if args.once:
            break
        time.sleep(30)


if __name__ == "__main__":
    main()
