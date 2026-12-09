import numpy as np
import pandas as pd
import pytest


def make_hourly(days: int = 900, seed: int = 0, start="2020-01-01") -> pd.DataFrame:
    """Synthetic random-walk hourly candles with trends, UTC."""
    rng = np.random.default_rng(seed)
    n = days * 24
    drift = np.repeat(rng.normal(0, 0.0004, days // 30 + 1), 30 * 24)[:n]
    lr = drift + rng.normal(0, 0.008, n)
    close = 10000 * np.exp(np.cumsum(lr))
    idx = pd.date_range(start, periods=n, freq="h", tz="UTC", name="ts")
    return pd.DataFrame({"open": close, "high": close * 1.001, "low": close * 0.999,
                         "close": close, "volume": 1.0}, index=idx)


@pytest.fixture
def hourly():
    return make_hourly()
