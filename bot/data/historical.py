"""Historical bar ingest, UTC aggregation and integrity checks.

Sources
-------
- Coinbase Exchange public candles (no key). Long history: BTC-USD from 2015-07-20.
- Alpaca crypto bars (no key needed for historical crypto data). From 2021-01-01; used to cross-check.

Everything is UTC. The base data is 1-hour candles. Daily and 4h bars are built here
(PREREGISTRATION.md §2), so a vendor's day boundary is never trusted.

The network fetchers do I/O. The transform functions (fill_hourly_gaps, aggregate,
integrity_report) are pure and unit-tested.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

HOUR = pd.Timedelta(hours=1)
COLS = ["open", "high", "low", "close", "volume"]

# Coinbase product id -> first date we request (the exchange returns nothing earlier).
COINBASE_START = {
    "BTC-USD": "2015-07-20",
    "ETH-USD": "2016-05-18",
    "SOL-USD": "2021-06-01",
}
# Our canonical symbols (Alpaca format) <-> Coinbase product ids.
TO_COINBASE = {"BTC/USD": "BTC-USD", "ETH/USD": "ETH-USD", "SOL/USD": "SOL-USD"}


# --------------------------------------------------------------------------- fetchers (I/O)

def _get(url: str, params: dict, tries: int = 5) -> requests.Response:
    """GET with simple exponential backoff on network errors / 429 / 5xx."""
    for i in range(tries):
        try:
            r = requests.get(url, params=params, timeout=30)
            if r.status_code == 200:
                return r
            if r.status_code not in (429, 500, 502, 503, 504):
                r.raise_for_status()
        except requests.RequestException:
            if i == tries - 1:
                raise
        time.sleep(2 ** i)
    raise RuntimeError(f"GET failed after {tries} tries: {url} {params}")


def fetch_coinbase_hourly(product: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Fetch 1h candles for [start, end) from Coinbase Exchange, 300 candles per request."""
    url = f"https://api.exchange.coinbase.com/products/{product}/candles"
    rows = []
    cur = start
    step = 300 * HOUR
    while cur < end:
        nxt = min(cur + step, end)
        # Coinbase's `end` is inclusive; subtract 1s so windows don't overlap.
        r = _get(url, {"granularity": 3600,
                       "start": cur.isoformat(),
                       "end": (nxt - pd.Timedelta(seconds=1)).isoformat()})
        rows.extend(r.json())  # [time, low, high, open, close, volume], newest first
        cur = nxt
        time.sleep(0.25)  # stay well under the public rate limit
    if not rows:
        return pd.DataFrame(columns=COLS, index=pd.DatetimeIndex([], tz="UTC", name="ts"))
    df = pd.DataFrame(rows, columns=["ts", "low", "high", "open", "close", "volume"])
    df["ts"] = pd.to_datetime(df["ts"], unit="s", utc=True)
    df = df.drop_duplicates("ts").set_index("ts").sort_index()
    return df[COLS].astype(float)


def fetch_alpaca_hourly(symbol: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Fetch 1h crypto bars from Alpaca's market-data API (v1beta3, US crypto feed)."""
    url = "https://data.alpaca.markets/v1beta3/crypto/us/bars"
    params = {"symbols": symbol, "timeframe": "1Hour", "limit": 10000,
              "start": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
              "end": end.strftime("%Y-%m-%dT%H:%M:%SZ")}
    rows = []
    while True:
        js = _get(url, params).json()
        rows.extend(js.get("bars", {}).get(symbol, []))
        tok = js.get("next_page_token")
        if not tok:
            break
        params["page_token"] = tok
        time.sleep(0.3)
    if not rows:
        return pd.DataFrame(columns=COLS, index=pd.DatetimeIndex([], tz="UTC", name="ts"))
    df = pd.DataFrame(rows)
    df["ts"] = pd.to_datetime(df["t"], utc=True)
    df = df.rename(columns={"o": "open", "h": "high", "l": "low", "c": "close", "v": "volume"})
    return df.drop_duplicates("ts").set_index("ts").sort_index()[COLS].astype(float)


# --------------------------------------------------------------------------- cache

def cache_path(data_dir: Path, source: str, symbol: str) -> Path:
    return Path(data_dir) / f"{source}_{symbol.replace('/', '-')}_1h.csv.gz"


def save_hourly(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write to a temp file and rename over the old one (atomic on POSIX), so a crash or power
    # cut mid-write leaves the previous complete cache instead of a truncated one.
    tmp = path.with_name(path.name + ".tmp")
    # mtime=0 so the gzip bytes (and hash) depend only on the content.
    with gzip.GzipFile(tmp, "wb", mtime=0) as fh:
        fh.write(df.to_csv(index_label="ts").encode())
    os.replace(tmp, path)


def load_hourly(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path)
    # An explicit format is ~2x faster than letting pandas infer it.
    df["ts"] = pd.to_datetime(df["ts"], format="%Y-%m-%d %H:%M:%S%z", utc=True)
    return df.set_index("ts")[COLS].astype(float)


def file_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


FETCH_CHUNK = pd.Timedelta(days=180)


def update_cache(data_dir: Path, source: str, symbol: str, now: pd.Timestamp | None = None) -> pd.DataFrame:
    """Download (or extend) the cached hourly series up to the last fully closed hour.
    Fetches in 180-day chunks and saves after each, so an interrupted first download (~11 years,
    ~20 min) resumes where it stopped instead of starting over."""
    now = (now or pd.Timestamp.now(tz="UTC")).floor("h")
    path = cache_path(data_dir, source, symbol)
    df = load_hourly(path) if path.exists() else None
    if source == "coinbase":
        product = TO_COINBASE[symbol]
        first = pd.Timestamp(COINBASE_START[product], tz="UTC")
        fetch = lambda a, b: fetch_coinbase_hourly(product, a, b)   # noqa: E731
    elif source == "alpaca":
        first = pd.Timestamp("2021-01-01", tz="UTC")
        fetch = lambda a, b: fetch_alpaca_hourly(symbol, a, b)      # noqa: E731
    else:
        raise ValueError(source)
    start = first if df is None else df.index[-1] + HOUR
    while True:
        end = min(start + FETCH_CHUNK, now)
        new = fetch(start, end)
        parts = [x for x in (df, new) if x is not None and not x.empty]
        if parts:
            merged = pd.concat(parts)[COLS].astype(float)   # an empty fetch must not turn prices into object dtype
            merged = merged[~merged.index.duplicated(keep="last")].sort_index()
            merged = merged[merged.index < now]               # only fully closed hours
            if df is None or len(merged) != len(df) or merged.index[-1] != df.index[-1]:
                save_hourly(merged, path)                     # nothing new (e.g. a bar retry): no rewrite
            df = merged
        if end >= now:
            break
        start = end
    if df is None or df.empty:
        raise RuntimeError(f"no data for {source} {symbol}")
    return df


def write_manifest(data_dir: Path, entries: dict) -> None:
    (Path(data_dir) / "MANIFEST.json").write_text(json.dumps(entries, indent=2, sort_keys=True))


# --------------------------------------------------------------------------- pure transforms

def fill_hourly_gaps(df: pd.DataFrame) -> pd.DataFrame:
    """Reindex to a continuous hourly grid. Hours with no trades are forward-filled
    with O=H=L=C=previous close and zero volume. Adds a boolean `filled` column."""
    if df.empty:
        out = df.copy()
        out["filled"] = pd.Series(dtype=bool)
        return out
    grid = pd.date_range(df.index[0], df.index[-1], freq="h", tz="UTC", name="ts")
    out = df.reindex(grid)
    out["filled"] = out["close"].isna()
    out["close"] = out["close"].ffill()
    for c in ("open", "high", "low"):
        out[c] = out[c].fillna(out["close"])
    out["volume"] = out["volume"].fillna(0.0)
    return out


def aggregate(hourly: pd.DataFrame, rule: str) -> pd.DataFrame:
    """Aggregate gap-filled hourly candles to UTC-aligned bars ('1D' or '4h').

    Bars are labelled by their START time and cover [start, start + rule).
    A bar is kept only if all of its hours are present in `hourly`, which drops the
    trailing partial bar. `real_hours` counts hours that had actual trades.
    """
    if "filled" not in hourly:
        hourly = fill_hourly_gaps(hourly)
    # Daily bins start at UTC midnight by default; 4h bins are anchored to the epoch
    # (a UTC midnight) so they fall on 00/04/.../20.
    kw = {} if rule.upper() == "1D" else {"origin": "epoch"}
    g = hourly.resample(rule, label="left", closed="left", **kw)
    bars = pd.DataFrame({
        "open": g["open"].first(),
        "high": g["high"].max(),
        "low": g["low"].min(),
        "close": g["close"].last(),
        "volume": g["volume"].sum(),
        "n_hours": g["close"].count(),
        "real_hours": (~hourly["filled"]).resample(rule, label="left", closed="left", **kw).sum(),
    })
    expected = int(pd.Timedelta(rule) / HOUR)
    bars = bars[bars["n_hours"] == expected].drop(columns="n_hours")
    bars["real_hours"] = bars["real_hours"].astype(int)
    return bars


def integrity_report(bars: pd.DataFrame, max_move: float = 0.25) -> dict:
    """Checks from CLAUDE.md §7. Returns a dict; `ok` is False on a hard failure.
    Large moves and empty bars are flags for manual review, not failures."""
    idx = bars.index
    rets = bars["close"].pct_change()
    step = pd.Series(idx[1:] - idx[:-1]) if len(idx) > 1 else pd.Series([], dtype="timedelta64[ns]")
    expected_step = step.mode().iloc[0] if len(step) else None
    rep = {
        "n_bars": int(len(bars)),
        "start": str(idx[0]) if len(idx) else None,
        "end": str(idx[-1]) if len(idx) else None,
        "monotonic": bool(idx.is_monotonic_increasing),
        "duplicates": int(idx.duplicated().sum()),
        "gaps": int((step != expected_step).sum()) if expected_step is not None else 0,
        "nonpositive_prices": int((bars[["open", "high", "low", "close"]] <= 0).any(axis=1).sum()),
        "nan_prices": int(bars[["open", "high", "low", "close"]].isna().any(axis=1).sum()),
        "large_moves": [(str(t), round(float(r), 4)) for t, r in rets[rets.abs() > max_move].items()],
        "bars_without_trades": int((bars["real_hours"] == 0).sum()) if "real_hours" in bars else None,
    }
    rep["ok"] = rep["monotonic"] and rep["duplicates"] == 0 and rep["gaps"] == 0 \
        and rep["nonpositive_prices"] == 0 and rep["nan_prices"] == 0
    return rep


def compare_sources(a: pd.DataFrame, b: pd.DataFrame) -> dict:
    """Close-price agreement between two bar series on their overlapping index."""
    j = a[["close"]].join(b[["close"]], how="inner", lsuffix="_a", rsuffix="_b")
    if j.empty:
        return {"overlap_bars": 0}
    d = (j["close_b"] / j["close_a"] - 1).abs()
    return {
        "overlap_bars": int(len(j)),
        "median_abs_diff_bps": round(float(d.median() * 1e4), 2),
        "p99_abs_diff_bps": round(float(d.quantile(0.99) * 1e4), 2),
        "max_abs_diff_bps": round(float(d.max() * 1e4), 2),
        "worst_bar": str(d.idxmax()),
        "ret_corr": round(float(np.corrcoef(j["close_a"].pct_change().iloc[1:],
                                            j["close_b"].pct_change().iloc[1:])[0, 1]), 5),
    }
