"""Persistent state in SQLite (CLAUDE.md §6). One DB per book (e.g. state/daily.sqlite).

Tables
  kv      : small JSON values (sub-model states, last processed bar, peak/start-of-day equity,
            ledger baseline = broker positions at the last sync + the last fill id included)
  orders  : every order intent, written BEFORE submission so a crash mid-cycle is recoverable
  fills   : append-only trade log (this is the track record)
  equity  : equity curve snapshots
  events  : info/warnings/halts
  cashflows : owner deposits (+) / withdrawals (-) in USD, recorded with `python -m bot.cashflow`
              so neither the kill switches nor the track record mistake them for P&L (D-022)
  submodel_events : append-only sub-model entries/exits (a "closed trade" in the prereg = one
                    sub-model round trip; this is the audit trail for the 20-trade evaluation)
Every write commits immediately, so state survives a crash at any point, except inside
`with store.transaction():`, where a group of writes commits together or not at all.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS orders (
  client_id TEXT PRIMARY KEY, broker_id TEXT, symbol TEXT, side TEXT, kind TEXT, qty REAL,
  limit_price REAL, status TEXT, created TEXT, updated TEXT, cycle TEXT);
CREATE TABLE IF NOT EXISTS fills (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, cycle TEXT, symbol TEXT, side TEXT,
  intended_price REAL, order_price REAL, fill_price REAL, qty REAL, notional REAL,
  fee_est REAL, fee_asset TEXT, liquidity TEXT, spread_bps REAL, requotes INTEGER,
  client_id TEXT, broker_id TEXT);
CREATE TABLE IF NOT EXISTS equity (ts TEXT, equity REAL, cash REAL, positions TEXT);
CREATE TABLE IF NOT EXISTS events (ts TEXT, level TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS fee_activities (id TEXT PRIMARY KEY, ts TEXT, raw TEXT);
CREATE TABLE IF NOT EXISTS cashflows (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, amount REAL, note TEXT);
CREATE TABLE IF NOT EXISTS submodel_events (
  ts TEXT, bar TEXT, symbol TEXT, lookback INTEGER, event TEXT, close REAL, stop REAL,
  UNIQUE (bar, symbol, lookback, event));
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(self.path, timeout=30)
        # WAL: readers (bot.status, reports, backups) never block the runner's writes and vice
        # versa; in the default rollback mode an open read made a fill-time write fail with
        # "database is locked". synchronous stays FULL: the trade log favours durability.
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA synchronous=FULL")
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA)
        self.con.commit()
        self._tx_depth = 0

    def _commit(self) -> None:
        if self._tx_depth == 0:
            self.con.commit()

    @contextmanager
    def transaction(self):
        """Group writes atomically: all commit at the end, or none if an exception escapes
        (or the process dies) inside the block."""
        self._tx_depth += 1
        try:
            yield self
        except BaseException:
            self._tx_depth -= 1
            if self._tx_depth == 0:
                self.con.rollback()
            raise
        self._tx_depth -= 1
        if self._tx_depth == 0:
            self.con.commit()

    # -- kv
    def get(self, key: str, default=None):
        r = self.con.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return json.loads(r["value"]) if r else default

    def set(self, key: str, value) -> None:
        self.con.execute("INSERT INTO kv(key,value,updated) VALUES(?,?,?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated=excluded.updated",
                         (key, json.dumps(value), now_iso()))
        self._commit()

    # -- orders
    def record_order_intent(self, client_id, symbol, side, kind, qty, limit_price, cycle) -> None:
        t = now_iso()
        self.con.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         (client_id, None, symbol, side, kind, qty, limit_price, "intent", t, t, cycle))
        self._commit()

    def update_order(self, client_id, **fields) -> None:
        fields["updated"] = now_iso()
        sets = ", ".join(f"{k}=?" for k in fields)
        self.con.execute(f"UPDATE orders SET {sets} WHERE client_id=?", (*fields.values(), client_id))
        self._commit()

    # -- expected positions = last synced broker positions + every fill logged since.
    #    Derived from the trade log, so it cannot drift from it: a cycle that dies anywhere after
    #    a fill was recorded still "knows" about that fill on the next attempt.
    @staticmethod
    def fill_net_coin(side: str, qty: float, fee_est: float | None, fee_asset: str | None) -> float:
        if side == "sell":
            return -qty
        return qty - (fee_est or 0.0) if fee_asset not in (None, "USD") else qty   # buy: fee in coin

    def expected_positions(self) -> dict | None:
        base = self.get("ledger")
        if base is None:
            return None
        out = dict(base)
        rows = self.con.execute("SELECT symbol, side, qty, fee_est, fee_asset FROM fills WHERE id > ?",
                                (self.get("ledger_fill_id", 0),))
        for r in rows:
            out[r["symbol"]] = out.get(r["symbol"], 0.0) + self.fill_net_coin(r["side"], r["qty"], r["fee_est"],
                                                                                r["fee_asset"])
        return out

    def set_ledger(self, positions: dict) -> None:
        """New baseline: these positions, covering every fill logged so far."""
        last = self.con.execute("SELECT COALESCE(MAX(id), 0) FROM fills").fetchone()[0]
        with self.transaction():
            self.set("ledger", dict(positions))
            self.set("ledger_fill_id", last)

    def order_count(self) -> int:
        return self.con.execute("SELECT COUNT(*) FROM orders").fetchone()[0]

    def unresolved_orders(self) -> list[dict]:
        rows = self.con.execute("SELECT * FROM orders WHERE status IN ('intent','submitted')").fetchall()
        return [dict(r) for r in rows]

    # -- fills / equity / events
    def record_fill(self, **f) -> None:
        f.setdefault("ts", now_iso())
        cols = ", ".join(f)
        self.con.execute(f"INSERT INTO fills ({cols}) VALUES ({', '.join('?' * len(f))})", tuple(f.values()))
        self._commit()

    def fills(self) -> list[dict]:
        return [dict(r) for r in self.con.execute("SELECT * FROM fills ORDER BY id")]

    def record_equity(self, equity: float, cash: float, positions: dict) -> None:
        self.con.execute("INSERT INTO equity VALUES (?,?,?,?)", (now_iso(), equity, cash, json.dumps(positions)))
        self._commit()

    def record_cashflow(self, amount: float, note: str = "", ts: str | None = None) -> int:
        cur = self.con.execute("INSERT INTO cashflows (ts, amount, note) VALUES (?,?,?)",
                               (ts or now_iso(), float(amount), note))
        self._commit()
        return int(cur.lastrowid)

    def cashflows_after(self, flow_id: int) -> list[dict]:
        return [dict(r) for r in self.con.execute(
            "SELECT * FROM cashflows WHERE id > ? ORDER BY id", (flow_id,))]

    def event(self, level: str, message: str) -> None:
        self.con.execute("INSERT INTO events VALUES (?,?,?)", (now_iso(), level, message))
        self._commit()

    def record_submodel_events(self, rows: list[tuple]) -> int:
        """rows: (bar, symbol, lookback, event, close, stop). Idempotent per (bar, symbol,
        lookback, event), so re-running a cycle after a crash never double-counts a trade."""
        ts = now_iso()
        cur = self.con.executemany(
            "INSERT OR IGNORE INTO submodel_events VALUES (?,?,?,?,?,?,?)", [(ts, *r) for r in rows])
        self._commit()
        return cur.rowcount

    def last_fee_activity_id(self) -> str | None:
        """Venue id of the newest stored fee record (rows arrive oldest first), to resume from."""
        r = self.con.execute("SELECT raw FROM fee_activities ORDER BY rowid DESC LIMIT 1").fetchone()
        return json.loads(r["raw"]).get("id") if r else None

    def record_fee_activities(self, rows: list[dict]) -> int:
        """Store venue fee records idempotently (keyed by the venue's id). Returns how many were new."""
        n = 0
        for r in rows:
            rid = str(r.get("id") or json.dumps(r, sort_keys=True))
            cur = self.con.execute("INSERT OR IGNORE INTO fee_activities VALUES (?,?,?)",
                                   (rid, str(r.get("transaction_time") or r.get("date") or now_iso()), json.dumps(r)))
            n += cur.rowcount
        self._commit()
        return n

    def close(self) -> None:
        self.con.close()
