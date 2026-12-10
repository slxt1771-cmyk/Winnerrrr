"""Form 8949 export: FIFO lots with Alpaca's fee-in-coin on buys and USD fee on sells."""
import pytest

from reports.tax_export import realized_lots


def F(i, ts, side, qty, px, fee, asset):
    return {"id": i, "ts": ts, "symbol": "BTC/USD", "side": side, "qty": qty, "fill_price": px,
            "fee_est": fee, "fee_asset": asset}


def test_fee_in_coin_round_trip():
    fills = [F(1, "2026-01-05T00:02:00+00:00", "buy", 1.0, 100.0, 0.0025, "BTC"),       # receive 0.9975
             F(2, "2026-03-01T00:02:00+00:00", "sell", 0.9975, 120.0, 0.9975 * 120 * 0.0025, "USD")]
    (r,) = realized_lots(fills)
    assert r["cost_basis_usd"] == 100.0                     # full USD paid
    assert r["proceeds_usd"] == pytest.approx(round(0.9975 * 120 * 0.9975, 2))
    assert r["term"] == "short" and r["description"] == "0.99750000 BTC"


def test_fifo_split_and_long_term():
    fills = [F(1, "2025-01-01T00:00:00+00:00", "buy", 1.0, 100.0, 0.0, "BTC"),
             F(2, "2025-06-01T00:00:00+00:00", "buy", 1.0, 200.0, 0.0, "BTC"),
             F(3, "2026-03-01T00:00:00+00:00", "sell", 1.5, 300.0, 0.0, "USD")]
    a, b = realized_lots(fills)
    assert (a["buy_fill_id"], a["cost_basis_usd"], a["proceeds_usd"], a["term"]) == (1, 100.0, 300.0, "long")
    assert (b["buy_fill_id"], b["cost_basis_usd"], b["proceeds_usd"], b["term"]) == (2, 100.0, 150.0, "short")
    # remaining 0.5 of lot 2 carries basis 100 into the next sale
    (c,) = realized_lots(fills + [F(4, "2026-04-01T00:00:00+00:00", "sell", 0.5, 300.0, 0.0, "USD")])[2:]
    assert c["cost_basis_usd"] == 100.0


def test_exactly_one_year_is_short_term_and_unmatched_flagged():
    fills = [F(1, "2025-03-01T00:00:00+00:00", "buy", 1.0, 100.0, 0.0, "BTC"),
             F(2, "2026-03-01T00:00:00+00:00", "sell", 1.2, 100.0, 0.0, "USD")]
    a, b = realized_lots(fills)
    assert a["term"] == "short"                              # must be MORE than one year
    assert b["date_acquired"] == "UNMATCHED" and b["cost_basis_usd"] == ""
