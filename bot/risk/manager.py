"""Risk manager (CLAUDE.md §5). Every order passes through approve_order().

Limits are hard-coded constants, deliberately NOT read from config, so they cannot be loosened
at runtime.

Halt behaviour (DECISIONS.md D-001, pending owner confirmation): a halt latches in a flag file
(state/<book>.HALT) that only a human removes. While halted, only orders that REDUCE exposure
(sells) are approved, so trend stops can still get the account out of a falling market.
Nothing auto-resumes.
"""
from __future__ import annotations

import os
import re

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

MAX_TOTAL_EXPOSURE = 1.00
MAX_ASSET_EXPOSURE = 0.60
MAX_DRAWDOWN = 0.25
MAX_DAILY_LOSS = 0.05
REJECTIONS_LIMIT = 3
REJECTIONS_WINDOW = timedelta(minutes=10)
STALE_QUOTE = timedelta(minutes=5)
MAX_SIZE_RATIO = 1.10
MAX_PRICE_DEVIATION = 0.01
RECON_REL_TOL = 0.003        # covers Alpaca's fee-in-coin (<= 0.25%) + rounding
HALT_ALLOWS_EXITS = True     # D-001
MAX_CLOCK_SKEW_S = 30.0      # D-019: local clock vs exchange server time
HALT_REMIND_EVERY = timedelta(hours=6)   # repeat alert for a persisting halt condition


@dataclass(frozen=True)
class OrderCheck:
    ok: bool
    reason: str = ""


class RiskManager:
    def __init__(self, halt_file: Path | str, alert: Callable[[str, str], None] | None = None,
                 clock: Callable[[], datetime] | None = None):
        self.halt_file = Path(halt_file)
        self.alert = alert or (lambda level, msg: None)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        # The rejection window is persisted next to the halt flag: a crash/restart in the middle
        # of a rejection storm must not reset the count (systemd restarts the bot automatically).
        self._rej_file = self.halt_file.with_name(self.halt_file.name + ".rejections")
        self._rejections: deque[datetime] = deque(self._load_rejections())
        self._halt_alerted: dict[str, datetime] = {}   # reason kind -> last alert time

    # -- halt flag
    @property
    def halted(self) -> bool:
        return self.halt_file.exists()

    def halt(self, reason: str) -> None:
        """Write the halt flag (first reason wins) and alert. While already halted, the same kind
        of condition re-fires every watchdog pass (10 min); it is re-alerted only every
        HALT_REMIND_EVERY so the owner is not trained to mute urgent pushes. A different kind of
        reason (e.g. a mismatch on top of a drawdown) is new information and alerts at once."""
        now = self.clock()
        kind = re.sub(r"[-+]?[\d.,:%]+", "#", reason)    # drop the numbers that change every pass
        if not self.halted:
            self.halt_file.parent.mkdir(parents=True, exist_ok=True)
            self.halt_file.write_text(f"{now.isoformat()} {reason}\n"
                                      "Remove this file and restart the bot to resume.\n")
            self._halt_alerted = {kind: now}
            self.alert("critical", f"HALT: {reason}")
            return
        last = self._halt_alerted.get(kind)
        if last is not None and now - last < HALT_REMIND_EVERY:
            return
        self._halt_alerted[kind] = now
        since = self.halt_file.read_text().split(" ", 1)[0] if self.halt_file.exists() else "?"
        self.alert("critical", f"STILL HALTED (since {since}): {reason}")

    # -- kill-switch checks (each returns True if it halted)
    def check_equity(self, equity: float, peak: float, start_of_day: float) -> bool:
        if peak > 0 and equity < peak * (1 - MAX_DRAWDOWN):
            self.halt(f"drawdown {equity / peak - 1:.1%} from peak {peak:.2f} exceeds {MAX_DRAWDOWN:.0%}")
            return True
        if start_of_day > 0 and equity < start_of_day * (1 - MAX_DAILY_LOSS):
            self.halt(f"daily loss {equity / start_of_day - 1:.1%} exceeds {MAX_DAILY_LOSS:.0%}")
            return True
        return False

    def _load_rejections(self) -> list[datetime]:
        try:
            text = self._rej_file.read_text()
        except OSError:
            return []
        out = []
        for x in text.split():   # skip a damaged entry instead of forgetting the whole window
            try:
                out.append(datetime.fromisoformat(x))
            except ValueError:
                continue
        return out

    def record_rejection(self, detail: str) -> bool:
        now = self.clock()
        self._rejections.append(now)
        while self._rejections and now - self._rejections[0] > REJECTIONS_WINDOW:
            self._rejections.popleft()
        self._rej_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._rej_file.with_name(self._rej_file.name + ".tmp")
        tmp.write_text("\n".join(t.isoformat() for t in self._rejections))
        os.replace(tmp, self._rej_file)   # atomic: never a half-written window
        if len(self._rejections) >= REJECTIONS_LIMIT:
            self.halt(f"{len(self._rejections)} order rejections within 10 minutes (last: {detail})")
            return True
        return False

    def check_clock_skew(self, skew_s: float) -> bool:
        """Bar completeness, quote freshness and the daily-loss day boundary all trust the local
        clock. If it is off, none of them can be trusted, so halt (D-019)."""
        if abs(skew_s) > MAX_CLOCK_SKEW_S:
            self.halt(f"clock skew {skew_s:+.0f}s vs exchange server time (limit {MAX_CLOCK_SKEW_S:.0f}s)")
            return True
        return False

    def check_quote_fresh(self, quote_ts: datetime) -> bool:
        if self.clock() - quote_ts > STALE_QUOTE:
            self.halt(f"stale data: last quote at {quote_ts.isoformat()}")
            return True
        return False

    def check_bar_present(self, expected_label, latest_label) -> bool:
        if latest_label is None or latest_label < expected_label:
            self.halt(f"missing expected bar {expected_label} (latest available: {latest_label})")
            return True
        return False

    def check_reconciliation(self, internal: dict[str, float], broker: dict[str, float],
                             abs_tol: dict[str, float] | None = None) -> bool:
        abs_tol = abs_tol or {}
        for sym in set(internal) | set(broker):
            a, b = internal.get(sym, 0.0), broker.get(sym, 0.0)
            tol = RECON_REL_TOL * max(abs(a), abs(b)) + abs_tol.get(sym, 1e-9)
            if abs(a - b) > tol:
                self.halt(f"state mismatch on {sym}: internal {a:.10f} vs broker {b:.10f}")
                return True
        return False

    # -- per-order approval
    def approve_order(self, side: str, qty: float, intended_qty: float, price: float | None, mid: float,
                      post_trade_weights: dict[str, float]) -> OrderCheck:
        if self.halted and not (HALT_ALLOWS_EXITS and side == "sell"):
            return OrderCheck(False, "halted: only exposure-reducing orders allowed")
        if qty <= 0:
            return OrderCheck(False, "non-positive quantity")
        if qty > intended_qty * MAX_SIZE_RATIO + 1e-12:
            return OrderCheck(False, f"size {qty} > 1.1x intended {intended_qty}")
        if price is not None and abs(price / mid - 1) > MAX_PRICE_DEVIATION:
            return OrderCheck(False, f"price {price} more than 1% from mid {mid}")
        if side == "buy":
            if any(w > MAX_ASSET_EXPOSURE + 1e-9 for w in post_trade_weights.values()):
                return OrderCheck(False, "per-asset exposure cap (60%) would be exceeded")
            if sum(post_trade_weights.values()) > MAX_TOTAL_EXPOSURE + 1e-9:
                return OrderCheck(False, "total exposure cap (100%) would be exceeded")
        return OrderCheck(True)
