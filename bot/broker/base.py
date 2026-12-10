"""Abstract broker interface, so the venue can be swapped (CLAUDE.md §6)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Account:
    equity: float
    cash: float
    crypto_enabled: bool


@dataclass(frozen=True)
class Quote:
    bid: float
    ask: float
    ts: datetime  # UTC

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2

    @property
    def spread_bps(self) -> float:
        return (self.ask - self.bid) / self.mid * 1e4


@dataclass(frozen=True)
class AssetRules:
    min_order_size: float       # in units of the coin
    min_trade_increment: float  # quantity step
    price_increment: float


@dataclass(frozen=True)
class OrderStatus:
    order_id: str
    status: str                 # "new", "partially_filled", "filled", "canceled", "rejected", ...
    filled_qty: float
    filled_avg_price: float | None

    @property
    def is_open(self) -> bool:
        return self.status in ("new", "accepted", "pending_new", "partially_filled")

    @property
    def is_terminal(self) -> bool:
        """No further fills can happen. Anything else (incl. Alpaca's asynchronous
        "pending_cancel") may still fill, so its quantity is not final."""
        return self.status in TERMINAL_STATUSES


TERMINAL_STATUSES = frozenset({"filled", "canceled", "expired", "rejected", "done_for_day", "replaced"})


class OrderRejected(Exception):
    """The venue refused an order (counts toward the rejection-loop kill switch)."""


class Broker(ABC):
    name: str = "base"
    taker_fee: float = 0.0025
    maker_fee: float = 0.0015

    @abstractmethod
    def get_account(self) -> Account: ...

    @abstractmethod
    def get_positions(self) -> dict[str, float]:
        """{symbol: quantity held}, e.g. {"BTC/USD": 0.0123}. Source of truth for reconciliation."""

    @abstractmethod
    def get_quote(self, symbol: str) -> Quote: ...

    @abstractmethod
    def get_asset_rules(self, symbol: str) -> AssetRules: ...

    @abstractmethod
    def submit_limit(self, symbol: str, side: str, qty: float, price: float, client_id: str) -> str: ...

    @abstractmethod
    def submit_market(self, symbol: str, side: str, qty: float, client_id: str) -> str: ...

    @abstractmethod
    def get_order(self, order_id: str) -> OrderStatus: ...

    @abstractmethod
    def cancel(self, order_id: str) -> None: ...

    def get_fee_activities(self, page_token: str | None = None) -> list[dict]:
        """Actual fees charged by the venue (raw records), oldest first, starting after the
        record id `page_token` (None = from the beginning). Default: none available."""
        return []

    @abstractmethod
    def find_order_by_client_id(self, client_id: str) -> OrderStatus | None:
        """Look up an order by our own id (crash recovery). None if the venue never saw it."""
