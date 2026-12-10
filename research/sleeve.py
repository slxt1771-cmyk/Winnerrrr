"""Local-low mean-reversion sleeve backtest (research/PREREG_SLEEVE_v1.md). Research only.
Usage: python -m research.sleeve
"""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd

from bot.strategy import sizing
from bot.strategy.signals import BAR_LEN
from research import backtest as bt
from research import dsr as dsrmod
from research import engine, metrics

SMA_N, LOW_N, MAX_HOLD, ATR_N, ATR_MULT, CAP = 200, 10, 10, 14, 2.0, 0.50


def atr(daily: pd.DataFrame, n: int = ATR_N) -> pd.Series:
    prev = daily["close"].shift(1)
    tr = pd.concat([daily["high"] - daily["low"], (daily["high"] - prev).abs(), (daily["low"] - prev).abs()], axis=1).max(axis=1)
    return tr.rolling(n, min_periods=n).mean()


def sleeve_states(daily: pd.DataFrame) -> pd.DataFrame:
    """Pure state machine. Per day: long (bool), changed (bool). Uses data <= t only."""
    c = daily["close"]
    sma = c.rolling(SMA_N, min_periods=SMA_N).mean().to_numpy()
    lo = c.rolling(LOW_N, min_periods=LOW_N).min().to_numpy()
    hi = c.rolling(LOW_N, min_periods=LOW_N).max().to_numpy()
    a = atr(daily).to_numpy()
    cv = c.to_numpy()
    long_, changed = np.zeros(len(c), bool), np.zeros(len(c), bool)
    in_pos, entry, atr_e, held = False, math.nan, math.nan, 0
    for i in range(len(c)):
        if in_pos:
            held += 1
            mid = (hi[i] + lo[i]) / 2
            if cv[i] > mid or held >= MAX_HOLD or cv[i] <= entry - ATR_MULT * atr_e:
                in_pos = False
                changed[i] = True
        elif not (math.isnan(sma[i]) or math.isnan(lo[i]) or math.isnan(a[i])) and cv[i] > sma[i] and cv[i] <= lo[i]:
            in_pos, entry, atr_e, held = True, cv[i], a[i], 0
            changed[i] = True
        long_[i] = in_pos
    return pd.DataFrame({"long": long_, "changed": changed}, index=c.index)


def main() -> None:
    bars = bt.load_bars(include_holdout=False)
    start = bt.evaluation_start(bars, bt.LIVE)
    d = bars["BTC/USD"]["daily"]
    st = sleeve_states(d)
    sig = sizing.realized_vol(d["close"])
    target = pd.Series(np.where(st["long"], sizing.submodel_weight_array(sig.to_numpy(), cap=CAP), 0.0), index=d.index)
    closes, targets, changed = d[["close"]].rename(columns={"close": "BTC/USD"}), target.to_frame("BTC/USD"), st[["changed"]].rename(columns={"changed": "BTC/USD"})
    n_trials = bt.count_variants()

    # trend portfolio returns for correlation (daily, 1x)
    tsig = bt.build_signals(bars, bt.LIVE, bt.StrategyParams(variant="daily"))
    tres = bt.run_book(bars, tsig, bt.LIVE, {"BTC/USD": 0.5, "ETH/USD": 0.5}, "daily", start, bt.COSTS["1x"], 1.0, 1000.0)
    tr = metrics.daily_equity(tres.equity).pct_change().dropna()

    trades = []
    l = st["long"].to_numpy()
    for i in range(1, len(l)):
        if l[i] and not l[i - 1]:
            e = i
        if not l[i] and l[i - 1]:
            trades.append((d.index[e] + BAR_LEN["daily"], d.index[i] + BAR_LEN["daily"], d["close"].iloc[i] / d["close"].iloc[e] - 1))
    trades = pd.DataFrame(trades, columns=["entry_close", "exit_close", "ret"])
    trades["exit_time"] = trades["exit_close"]
    trades = trades.rename(columns={"exit_close": "exit_close_t"}).assign(exit_close=lambda x: x["exit_close_t"])

    out = {"n_trials": n_trials, "results": {}}
    for clabel in ("1x", "2x", "3x"):
        res = engine.simulate(closes, targets, changed, {"BTC/USD": 1.0}, bt.COSTS[clabel], BAR_LEN["daily"],
                              start=start, equity0=1000.0, apply_caps=False)
        out["results"][clabel] = bt.summarize_windows(res, trades, bt.WINDOWS)
        if clabel == "1x":
            eq = metrics.daily_equity(res.equity)
            r = metrics.window(eq, None, "2025-01-01").pct_change().dropna()
            out["dsr_1x"] = dsrmod.deflated_sharpe(r.to_numpy(), n_trials)
            j = pd.concat([r, tr], axis=1, join="inner").dropna()
            out["corr_with_trend_1x"] = float(j.corr().iloc[0, 1])
            out["time_in_market"] = float((res.weights["BTC/USD"] > 0).mean())
    wf2 = out["results"]["2x"]["walk_forward"]["sharpe"]
    out["acceptance"] = {
        "S1_wf_sharpe_2x>=0.5": {"value": wf2, "pass": bool(wf2 >= 0.5)},
        "S2_dsr>=0.95": {"value": out["dsr_1x"]["dsr"], "pass": bool(out["dsr_1x"]["dsr"] >= 0.95)},
        "S3_corr<0.7": {"value": out["corr_with_trend_1x"], "pass": bool(out["corr_with_trend_1x"] < 0.7)},
    }
    (bt.OUT / "sleeve_results.json").write_text(json.dumps(out, indent=2, default=bt._json_default))
    for c, w in out["results"].items():
        for name, m in w.items():
            print(c, name, {k: round(m[k], 3) if isinstance(m.get(k), float) else m.get(k)
                            for k in ("cagr", "sharpe", "max_dd", "submodel_trades", "win_rate", "time_in_market", "fee_drag_pct_of_gross")})
    print(json.dumps(out["acceptance"], indent=1, default=bt._json_default))


if __name__ == "__main__":
    main()
