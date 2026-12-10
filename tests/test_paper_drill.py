"""The paper drill exercises the real Executor path and must leave the account flat."""
from datetime import datetime, timezone

import pytest

from bot.broker.base import Quote
from bot.broker.sim import SimBroker
from scripts.paper_drill import drill
from tests.test_live import Clock


def _sim(clock, **kw):
    b = SimBroker(1000, lambda s: Quote(49990.0, 50010.0, clock()), **kw)
    return b


@pytest.mark.parametrize("fill_limits", [False, True])
def test_drill_round_trip_passes_and_ends_flat(tmp_path, fill_limits):
    clock = Clock(datetime(2026, 1, 1, tzinfo=timezone.utc))
    b = _sim(clock)
    b.fill_limits = fill_limits
    out = drill(b, tmp_path, usd=15.0, sleep=clock.sleep, clock=clock)
    assert out["verdict"] == "PASS", out["problems"]
    assert out["final_position"] == 0 and {f["side"] for f in out["fills"]} == {"buy", "sell"}
    assert (tmp_path / "drill.sqlite").exists()


def test_drill_refuses_non_flat_account(tmp_path):
    clock = Clock(datetime(2026, 1, 1, tzinfo=timezone.utc))
    b = _sim(clock)
    b.submit_market("BTC/USD", "buy", 0.001, "pre")
    with pytest.raises(SystemExit, match="flat account"):
        drill(b, tmp_path, sleep=clock.sleep, clock=clock)
