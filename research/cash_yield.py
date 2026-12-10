"""Diagnostic: v1.0 with idle cash earning a T-bill-like yield (e.g. via a T-bill ETF in the same
brokerage account). Not a strategy change: excess return over cash is unchanged, so the DSR count
is unaffected. Rates are APPROXIMATE annual averages of the 3-month US T-bill secondary-market
rate, hard-coded because the FRED host is not reachable from the research container.
Usage: python -m research.cash_yield
"""
from __future__ import annotations

import json

import pandas as pd

from bot.strategy.signals import StrategyParams
from research import backtest as bt
from research import metrics

TBILL_APPROX = {2017: 0.0093, 2018: 0.0194, 2019: 0.0206, 2020: 0.0035,
                2021: 0.0005, 2022: 0.0202, 2023: 0.0507, 2024: 0.0497}


def main() -> None:
    bars = bt.load_bars(include_holdout=False)
    start = bt.evaluation_start(bars, bt.LIVE)
    sig = bt.build_signals(bars, bt.LIVE, StrategyParams())
    res = bt.run_book(bars, sig, bt.LIVE, {"BTC/USD": 0.5, "ETH/USD": 0.5}, "daily", start, bt.COSTS["1x"], 1.0, 1000.0)
    eq = metrics.daily_equity(res.equity)
    w = res.weights.loc[eq.index].sum(axis=1)
    r = eq.pct_change().dropna()
    cash_w = (1 - w.shift(1)).reindex(r.index).clip(lower=0)     # yesterday's cash share earns today
    rate = pd.Series([TBILL_APPROX.get(t.year, 0.0) for t in r.index], index=r.index)
    r_cash = r + cash_w * rate / 365
    out = {}
    for name, (s, e) in bt.WINDOWS.items():
        if name == "holdout":
            continue
        a = metrics.window(r, s, e)
        b = metrics.window(r_cash, s, e)
        eqa, eqb = (1 + a).cumprod(), (1 + b).cumprod()
        out[name] = {"cagr_no_yield": metrics.cagr(eqa), "cagr_with_yield": metrics.cagr(eqb),
                     "sharpe_rf0_no_yield": metrics.sharpe(a), "sharpe_rf0_with_yield": metrics.sharpe(b),
                     "max_dd_no_yield": metrics.max_drawdown(eqa), "max_dd_with_yield": metrics.max_drawdown(eqb),
                     "avg_cash_share": float(metrics.window(cash_w, s, e).mean())}
    (bt.OUT / "cash_yield.json").write_text(json.dumps(out, indent=2))
    for k, v in out.items():
        print(f"{k:13} CAGR {v['cagr_no_yield']:.1%} -> {v['cagr_with_yield']:.1%} | Sharpe(rf=0) "
              f"{v['sharpe_rf0_no_yield']:.2f} -> {v['sharpe_rf0_with_yield']:.2f} | DD {v['max_dd_no_yield']:.1%} -> "
              f"{v['max_dd_with_yield']:.1%} | cash {v['avg_cash_share']:.0%}")


if __name__ == "__main__":
    main()
