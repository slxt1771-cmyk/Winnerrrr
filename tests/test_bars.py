"""Mandatory test 2: bar boundaries + gap filling + integrity."""
import pandas as pd

from bot.data.historical import aggregate, fill_hourly_gaps, integrity_report


def test_daily_bars_cover_utc_midnight_to_midnight(hourly):
    d = aggregate(hourly, "1D")
    assert (d.index == d.index.floor("D")).all()
    day = d.index[5]
    hrs = hourly[(hourly.index >= day) & (hourly.index < day + pd.Timedelta(days=1))]
    assert len(hrs) == 24
    assert d.loc[day, "close"] == hrs["close"].iloc[-1]          # close of the 23:00 candle
    assert d.loc[day, "open"] == hrs["open"].iloc[0]
    assert d.loc[day, "high"] == hrs["high"].max()


def test_4h_bars_align_to_utc_grid(hourly):
    b = aggregate(hourly, "4h")
    assert set(b.index.hour) == {0, 4, 8, 12, 16, 20}
    t = b.index[7]
    hrs = hourly[(hourly.index >= t) & (hourly.index < t + pd.Timedelta(hours=4))]
    assert b.loc[t, "close"] == hrs["close"].iloc[-1]


def test_partial_trailing_bar_dropped(hourly):
    cut = hourly.iloc[: 24 * 10 + 5]  # 10 full days + 5 hours
    assert len(aggregate(cut, "1D")) == 10


def test_partial_leading_bar_dropped(hourly):
    assert aggregate(hourly.iloc[3:], "1D").index[0] == hourly.index[0] + pd.Timedelta(days=1)


def test_gap_fill_forward_fills_close():
    h = pd.DataFrame({"open": [1, 2, 4.0], "high": [1, 2, 4.0], "low": [1, 2, 4.0], "close": [1, 2, 4.0], "volume": [1, 1, 1.0]},
                     index=pd.DatetimeIndex(["2020-01-01 00:00", "2020-01-01 01:00", "2020-01-01 04:00"], tz="UTC"))
    f = fill_hourly_gaps(h)
    assert len(f) == 5
    assert f["filled"].sum() == 2
    assert (f.loc["2020-01-01 02:00":"2020-01-01 03:00", "close"] == 2).all()
    assert (f.loc["2020-01-01 02:00":"2020-01-01 03:00", "volume"] == 0).all()


def test_integrity_flags(hourly):
    d = aggregate(hourly, "1D")
    assert integrity_report(d)["ok"]
    bad = d.drop(d.index[10])
    assert integrity_report(bad)["gaps"] == 1 and not integrity_report(bad)["ok"]
    jump = d.copy(); jump.iloc[20, jump.columns.get_loc("close")] *= 2
    assert len(integrity_report(jump)["large_moves"]) >= 1


def test_update_cache_with_empty_fetch_keeps_float(tmp_path, monkeypatch, hourly):
    from bot.data import historical as h
    h.save_hourly(hourly, h.cache_path(tmp_path, "coinbase", "BTC/USD"))
    monkeypatch.setattr(h, "fetch_coinbase_hourly",
                        lambda *a, **k: pd.DataFrame(columns=h.COLS, index=pd.DatetimeIndex([], tz="UTC", name="ts")))
    df = h.update_cache(tmp_path, "coinbase", "BTC/USD", now=hourly.index[-1] + pd.Timedelta(hours=1))
    assert all(df[c].dtype == float for c in h.COLS)


def test_update_cache_skips_rewrite_when_nothing_new(tmp_path, monkeypatch, hourly):
    from bot.data import historical as h
    h.save_hourly(hourly, h.cache_path(tmp_path, "coinbase", "BTC/USD"))
    empty = pd.DataFrame(columns=h.COLS, index=pd.DatetimeIndex([], tz="UTC", name="ts"))
    monkeypatch.setattr(h, "fetch_coinbase_hourly", lambda *a, **k: empty)
    writes = []
    monkeypatch.setattr(h, "save_hourly", lambda df, p: writes.append(len(df)))
    df = h.update_cache(tmp_path, "coinbase", "BTC/USD", now=hourly.index[-1] + pd.Timedelta(hours=1))
    assert writes == [] and len(df) == len(hourly)
    nxt = hourly.iloc[[-1]].copy()
    nxt.index = nxt.index + pd.Timedelta(hours=1)
    monkeypatch.setattr(h, "fetch_coinbase_hourly", lambda *a, **k: nxt)
    h.update_cache(tmp_path, "coinbase", "BTC/USD", now=nxt.index[-1] + pd.Timedelta(hours=1))
    assert writes == [len(hourly) + 1]


def test_save_hourly_crash_mid_write_keeps_old_cache(tmp_path, monkeypatch, hourly):
    import gzip

    import pytest

    from bot.data import historical as h
    path = h.cache_path(tmp_path, "coinbase", "BTC/USD")
    h.save_hourly(hourly, path)
    real = gzip.GzipFile

    class Dying(real):
        def write(self, data):
            super().write(data[: len(data) // 2])
            raise OSError("power cut")
    monkeypatch.setattr(h.gzip, "GzipFile", Dying)
    with pytest.raises(OSError):
        h.save_hourly(hourly.iloc[:10], path)
    monkeypatch.setattr(h.gzip, "GzipFile", real)
    assert len(h.load_hourly(path)) == len(hourly)


def test_first_download_resumes_after_interruption(tmp_path, monkeypatch):
    import pytest

    from bot.data import historical as h
    from tests.conftest import make_hourly
    src = make_hourly(500, seed=7)                         # ~500 days of hourly candles
    monkeypatch.setitem(h.COINBASE_START, "BTC-USD", str(src.index[0].date()))
    now = src.index[-1] + pd.Timedelta(hours=1)
    calls, fail_at = [], [3]

    def fetch(product, a, b):
        calls.append(a)
        if len(calls) == fail_at[0]:
            raise ConnectionError("network died")
        return src[(src.index >= a) & (src.index <= b)]
    monkeypatch.setattr(h, "fetch_coinbase_hourly", fetch)
    with pytest.raises(ConnectionError):
        h.update_cache(tmp_path, "coinbase", "BTC/USD", now=now)
    saved = h.load_hourly(h.cache_path(tmp_path, "coinbase", "BTC/USD"))
    assert saved.index[-1] >= src.index[0] + 2 * h.FETCH_CHUNK - pd.Timedelta(hours=1)   # 2 chunks kept
    calls.clear()
    fail_at[0] = 0
    df = h.update_cache(tmp_path, "coinbase", "BTC/USD", now=now)
    assert calls[0] == saved.index[-1] + pd.Timedelta(hours=1)                           # resumed
    import numpy as np
    assert len(df) == len(src) and np.allclose(df["close"].to_numpy(), src["close"].to_numpy(), rtol=1e-12)
