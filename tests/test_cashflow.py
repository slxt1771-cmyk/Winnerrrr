"""Owner deposits/withdrawals (D-022): neither the kill switches nor the track record may treat
them as P&L."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd

from bot.risk.manager import RiskManager
from bot.runner import equity_checks
from bot.state.store import Store
from reports.make_report import build, twr_index

NOW = datetime(2026, 3, 1, 12, tzinfo=timezone.utc)


def book(tmp_path):
    return SimpleNamespace(store=Store(tmp_path / "b.sqlite"), risk=RiskManager(tmp_path / "b.HALT"))


def test_unrecorded_withdrawal_halts_recorded_one_does_not(tmp_path):
    a = book(tmp_path / "a")
    equity_checks(a, 1000.0, NOW)
    equity_checks(a, 700.0, NOW)              # 30% withdrawn, never recorded -> looks like a loss
    assert a.risk.halted                      # fail-safe

    b = book(tmp_path / "b")
    equity_checks(b, 1000.0, NOW)
    b.store.record_cashflow(-300.0, "withdrawal")
    equity_checks(b, 700.0, NOW)
    assert not b.risk.halted
    assert b.store.get("peak_equity") == 700.0 and b.store.get("sod_equity") == 700.0
    equity_checks(b, 700.0 * 0.80, NOW)       # a real 20% loss afterwards still trips daily-loss
    assert b.risk.halted


def test_flow_preserves_drawdown_percent(tmp_path):
    b = book(tmp_path)
    equity_checks(b, 1000.0, NOW)
    equity_checks(b, 960.0, NOW)              # -4% from peak (and day)
    b.store.record_cashflow(960.0, "deposit")
    equity_checks(b, 1920.0, NOW)
    assert b.store.get("peak_equity") == 2000.0   # still -4%: the deposit is not a recovery
    assert not b.risk.halted
    equity_checks(b, 1920.0, NOW)                 # applied once only
    assert b.store.get("peak_equity") == 2000.0


def test_deposit_recorded_before_it_lands_halts_and_applies_later(tmp_path):
    b = book(tmp_path)
    equity_checks(b, 500.0, NOW)
    b.store.record_cashflow(600.0, "too early")
    equity_checks(b, 500.0, NOW)
    assert b.risk.halted and b.store.get("cashflow_applied_id", 0) == 0
    b.risk.halt_file.unlink()                     # human clears the halt after the money lands
    equity_checks(b, 1100.0, NOW)
    assert not b.risk.halted and b.store.get("peak_equity") == 1100.0


def test_twr_index_ignores_flows():
    ts = pd.date_range("2026-01-01", periods=4, freq="1D", tz="UTC")
    eq = pd.DataFrame({"ts": ts, "equity": [1000.0, 1100.0, 2100.0, 2310.0]})
    flows = pd.DataFrame({"ts": [ts[2].isoformat()], "amount": [1000.0]})
    idx = twr_index(eq, flows)
    assert list(idx.round(6)) == [1000.0, 1100.0, 1100.0, 1210.0]   # +10%, 0%, +10%
    assert twr_index(eq).iloc[-1] == 2310.0                          # no flows -> raw


def test_report_uses_flow_neutral_equity(tmp_path):
    st = Store(tmp_path / "daily.sqlite")
    for i, (e, flow) in enumerate([(1000.0, 0), (1100.0, 0), (2100.0, 1000.0), (2310.0, 0)]):
        ts = f"2026-01-0{i + 1}T00:05:00+00:00"
        if flow:
            st.record_cashflow(flow, "deposit", ts=f"2026-01-0{i + 1}T00:01:00+00:00")
        st.con.execute("INSERT INTO equity VALUES (?,?,?,?)", (ts, e, e, "{}"))
    st.con.commit()
    txt = build(tmp_path / "daily.sqlite", days=30, now=datetime(2026, 1, 5, tzinfo=timezone.utc))
    assert "Since inception: +21.00% time-weighted" in txt and "net owner cash flows +1,000.00" in txt
    assert "Net P&L since inception: +310.00 USD" in txt          # 2310 - 1000 - 1000 deposited


def test_report_survives_mixed_iso_timestamps(tmp_path):
    """isoformat() drops microseconds when they are 0; one such row used to crash the report."""
    st = Store(tmp_path / "daily.sqlite")
    for ts, e in [("2026-01-01T00:05:00.123456+00:00", 1000.0), ("2026-01-02T00:05:00+00:00", 1010.0)]:
        st.con.execute("INSERT INTO equity VALUES (?,?,?,?)", (ts, e, e, "{}"))
    st.con.commit()
    txt = build(tmp_path / "daily.sqlite", days=30, now=datetime(2026, 1, 5, tzinfo=timezone.utc))
    assert "Since inception: +1.00%" in txt


def test_daily_loss_seen_across_an_outage_spanning_midnight(tmp_path):
    b = book(tmp_path)
    equity_checks(b, 1000.0, datetime(2026, 3, 1, 23, 50, tzinfo=timezone.utc))
    equity_checks(b, 940.0, datetime(2026, 3, 2, 2, 0, tzinfo=timezone.utc))     # down 23:50-02:00
    assert b.risk.halted and b.store.get("sod_equity") == 1000.0


def test_long_outage_does_not_use_a_stale_start_of_day(tmp_path):
    b = book(tmp_path)
    equity_checks(b, 1000.0, datetime(2026, 3, 1, 18, 0, tzinfo=timezone.utc))   # > 1 h before midnight
    equity_checks(b, 940.0, datetime(2026, 3, 2, 9, 0, tzinfo=timezone.utc))
    assert not b.risk.halted and b.store.get("sod_equity") == 940.0


def test_withdrawal_just_before_midnight_is_not_a_daily_loss(tmp_path):
    b = book(tmp_path)
    equity_checks(b, 1000.0, datetime(2026, 3, 1, 23, 50, tzinfo=timezone.utc))
    b.store.record_cashflow(-300.0, "withdrawal")
    equity_checks(b, 700.0, datetime(2026, 3, 2, 0, 5, tzinfo=timezone.utc))
    assert not b.risk.halted and b.store.get("sod_equity") == 700.0
