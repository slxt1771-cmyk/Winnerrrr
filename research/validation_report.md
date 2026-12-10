# Validation report: Strategy v1.0 (pre-holdout)

## Executive summary (updated 2026-12-10)
| Question | Answer |
|---|---|
| Does v1.0 pass its pre-registered backtest criteria? | **Yes:** A1–A3 pass. A4 (holdout) is pending and locked. |
| Honest planning Sharpe (2021–24, 2× costs, vs T-bills) | **0.73** (rf = 0 gives 0.95; with idle cash in T-bills 0.89) |
| Full-sample Sharpe and its uncertainty | 1.54 (rf = 0), 95% CI [0.71, 2.31] |
| Drawdown | −16% worst (buy-and-hold −88%). 2018: +2% vs −76%; 2022: −5% vs −67% |
| Return vs buy-and-hold | Much lower (23% vs 66% CAGR). It captures ~10–35% of bull years |
| Robust to costs, ±20% parameters, 1h fill delay, real order-book costs? | Yes: Sharpe moves by ≤ 0.1 in every test |
| Did any of the 8 alternatives beat it? | No (C1, C2, D1, D2, E1, 4h, the sleeve; the C3 benchmark ties it on recent Sharpe but with 2.5× the drawdown). A 756-config landscape sweep puts v1.0 at the 82nd percentile, and every config there is profitable. |
| DSR at N = 9 variants | 0.997 |
| Capacity | ~$1M before market volume limits fills |
| What live looks like when it's normal | Flat 23% of the time; up to 14 losing trades in a row; once spent 937 days below a previous high (see "what normal looks like") |
| Open owner decisions | **D-017:** the 6-month "Sharpe < 0" stop fires by chance 20–32% of the time even if the edge is real. Decide before going live. **D-001:** halt still allows exits. |
| Starting capital | The median order is 2.6% of equity ($13 at $500). If Alpaca's minimum turns out to be ≥ $10 (Phase 0 prints it), start at $1,000: at $500 over a third of orders would be skipped |
| Biggest open risks | Unmeasured live costs (spread logger + paper fills), the min order size, the short effective sample (~3–4 crypto cycles), the contaminated holdout |

Details follow, in the order they were produced.

---

- **Run date:** 2026-12-09
- **Rules:** PREREGISTRATION.md v1.0 (frozen at commit `0545189`)
- **Data:** Coinbase Exchange 1h candles, aggregated by our code. Data cut at 2024-12-31: **the holdout has not been opened.**
- **Evaluation start:** 2017-05-12 (first day both BTC and ETH have 360 days of history)
- **Raw outputs:** `research/output/results_pre_holdout.json`, `robustness_daily.json`, `robustness_4h.json`
- **Status:** A1–A3 **pass**. A4 (holdout) is **pending**.

## Provisional inputs (results will be re-run when these are measured)
- **Half-spread** is assumed to be 0.10% per side. *Update 2026-12-10:* about 4 hours of Alpaca book logging (2026-12-09 22:25 → 12-10 02:06 UTC, evening hours only) show median spreads of 2.7 bps for BTC/USD, 2.8 bps for ETH/USD and 8.5 bps for SOL/USD. That is a half-spread of ~1.4 bps for BTC/ETH, so the 10 bps assumption looks conservative. It stays until ≥ 7 days cover every hour and weekday (prereg §5).
- **Alpaca fees** (0.25% taker) are as stated in RESEARCH.md. They have not been verified against Alpaca's fee page.
- **Base cost:** 0.40% per side, taker assumed on every fill.

## Headline: BTC/ETH 50/50 portfolio, daily variant, net of costs

| Window | Cost | CAGR | Sharpe | Max DD | Sub-model trades/yr | Fee drag (% of gross) | Avg exposure |
|---|---|---|---|---|---|---|---|
| Calibration 2017-05 → 2020 | 1× (0.40%) | 33% | 2.16 | −9% | 36 | 2% | 12% |
| Walk-forward 2021–2024 | 1× | 15% | 1.02 | −16% | 44 | 7% | 19% |
| Walk-forward 2021–2024 | **2× (0.80%)** | **14%** | **0.95** | −18% | 44 | 14% | 19% |
| Full pre-holdout | 1× | 23% | 1.54 | −16% | 40 | 5% | 15% |
| Full pre-holdout | 3× (1.20%) | 21% | 1.43 | −20% | 40 | 14% | 15% |
| Buy-and-hold 50/50 | none | 66% | 1.04 | **−88%** | — | — | 100% |

## Acceptance criteria (prereg §7)

| Criterion | Value | Result |
|---|---|---|
| A1: walk-forward Sharpe at 2× ≥ 0.5 | 0.95 | **pass** |
| A2: DSR ≥ 0.95 (N = 2) | 0.9999 | **pass** |
| ↳ sensitivity, N = 10 / N = 50 | 0.997 / 0.978 | still > 0.95 |
| A3: calibration Sharpe at 1× > 0 | 2.16 | **pass** |
| A4: holdout Sharpe at 1× > 0 | — | **pending** (holdout locked) |
| 4h replaces daily | WF gap at 2× = +0.01 (needs ≥ 0.20) | **no**: daily stays the only live candidate |

## Flags

| Flag | Daily | 4h |
|---|---|---|
| Bootstrap 95th-pct max DD (full length) | −24.3% (inside the 25% kill switch, but close) | −24.0% |
| P(DD > 25%) over the full ~7.6-year path | 4.3% | — |
| Bootstrap 95th-pct max DD (6 months) | −11.8% | — |
| Days with a ≥ 5% daily loss (kill-switch trips) | 1 in 7.6 yrs | 0 |
| Fragile robustness config | none: Sharpe 1.47–1.55 across all 15 configs | none |
| PBO | 0.44 | **0.50 (flag)** |

## Reading the results (skeptical)

1. **The edge is mostly drawdown control, not return.** The strategy made 23% a year against 66% for buy-and-hold, with average exposure of only 15%. Its value is a 16% max drawdown instead of 88%. If you judge it by "did it beat holding BTC", it loses badly in this sample. That framing matters for how you present it later.
2. **Performance decays over time.** Sharpe was 2.16 in 2017–2020 and 1.02 in 2021–2024. The early window includes the 2017 parabolic run, which is ideal for trend-following. The walk-forward number is the honest planning figure, and the live expectation should be lower still: RESEARCH.md cites a median 73% Sharpe drop from backtest to live.
3. **Costs barely matter at this turnover.** Tripling costs from 0.40% to 1.20% per side only takes Sharpe from 1.54 to 1.43. Turnover is about 2.2× equity per year. That is the point of slow trend-following, and it is the opposite of what a high-turnover sweep would find.
4. **PBO near 0.5 is uninformative here, not alarming.** All 15 robustness configurations have Sharpe between 1.47 and 1.55. When configurations are near-identical, which one is "best" in-sample is a coin flip, so PBO sits at ~0.5. That is evidence of *insensitivity* to parameters, which is good. PBO becomes meaningful on a grid with real dispersion, such as the proposed large sweep.
5. **The 25% kill switch sits right at the bootstrap 95th-percentile drawdown.** Over a 7–8-year life there is roughly a 1-in-25 chance it trips in normal operation. Over 6 months the 95th-percentile drawdown is about 12%, so the kill switch is very unlikely to trip during the live test.
6. **The 5% daily-loss switch is not a nuisance after all.** It tripped once in 7.6 years. My earlier worry (DECISIONS.md D-001) assumed full exposure. Actual average exposure is about 15%, so a crash day costs much less.
7. **Not yet modelled:** the minimum order size (placeholder $1) and the real spread. At $500–$2,000 of equity with 15% average exposure, the average BTC position is about $40–$150. Small rebalance orders could sit near Alpaca's minimum (quantified in the order-size addendum below).

## Next steps
1. Spread logger for ≥ 7 days, then re-run with the measured half-spread (mechanical, prereg §5).
2. Verify Alpaca fees and the minimum order size; log the results in DECISIONS.md.
3. Open the holdout **once** (`python -m research.backtest --open-holdout`), ideally after steps 1–2, so the one look uses final costs.

## Addendum: volume-aware fills and capacity (DECISIONS.md D-008)
Preliminary: the book curve is based on about 2 hours of logger data (122 snapshots per asset). Daily variant, BTC/ETH portfolio. Taker fee 0.25% plus Alpaca book-walk slippage at p75, with fills capped at 1% of Coinbase volume in the hour after each close.

| Account size | Walk-forward Sharpe | Pre-holdout Sharpe | Avg cost per fill | Median fill | Fills capped by volume |
|---|---|---|---|---|---|
| Pre-registered flat model, $1k | 1.02 | 1.54 | 40.0 bps | — | — |
| $1k | 1.04 | 1.56 | 27.2 bps | $72 | 0 / 521 |
| $10k | 1.03 | 1.56 | 29.8 bps | $715 | 0 / 523 |
| $100k | 1.03 | 1.55 | 31.0 bps | $6,953 | 6 / 528 |
| $1M | 1.00 | 1.48 | 32.6 bps | ~$30k | 317 / 785 |
| $10M | 0.95 | 1.23 | 34.3 bps | ~$43k | 2,019 / 2,260 |

- At $500–$2,000, liquidity is not a constraint. The largest fill was 0.02% of the hour's market volume, and real costs (about 27 bps per fill) are below the pre-registered 40 bps assumption.
- The strategy's capacity is roughly $1M before volume caps start delaying fills, mostly in 2017–2018 when markets were thinner.
- **SOL is different:** a $10k market order on Alpaca's SOL book costs about 1% and a $50k order exhausts the book. That is another reason to keep SOL shadow-only.
- **Median fill is $72 at $1k equity.** Alpaca's minimum order size is still unverified and could bind here.

## Addendum: execution delay (`research/fill_delay.py`)
Fills happen N hours after the bar close instead of at it; order size is still decided at the close. Daily variant, BTC/ETH portfolio, pre-holdout.

| Fill delay | Walk-forward Sharpe (1× / 2× cost) | Pre-holdout Sharpe (1×) | Pre-holdout CAGR (1×) | Avg price drift against us per fill |
|---|---|---|---|---|
| 0h (original) | 1.02 / 0.95 | 1.54 | 23.1% | 0 bps |
| **1h (≈ live execution window)** | **1.01 / 0.94** | **1.53** | **22.9%** | **+4.8 bps** |
| 2h | 1.00 / 0.93 | 1.52 | 22.7% | +10.6 bps |
| 4h | 1.02 / 0.95 | 1.53 | 22.9% | +3.7 bps |

- Executing an hour late costs about 5 bps per fill and about 0.01 Sharpe. The result does not depend on getting the exact closing price.
- The drift is consistently against us: after a breakout signal, price tends to keep moving in the signal's direction. That fits a real trend effect rather than a backtest artifact. It is also a small argument against a long maker-order wait. In the worst case, a 30-minute limit-order wait costs about as much (≈5 bps) as the taker-vs-maker fee difference saves (10 bps).
- The 4h variant behaves the same (+3 to +7 bps per fill, Sharpe unchanged).
- (Numbers updated after fixing an engine bug in delayed-fill mode: a full exit could leave a residual position. The pre-registered results were unaffected, because they use no delay.)

## Addendum: local-low mean-reversion sleeve (variant #3, `research/PREREG_SLEEVE_v1.md`)
**Rejected** under its pre-registered criteria. BTC daily, pre-holdout.

| Cost | Calibration Sharpe | Walk-forward Sharpe | Pre-holdout CAGR | Max DD | Win rate | Fee drag |
|---|---|---|---|---|---|---|
| 1× | 0.17 | −0.34 | −1.3% | −19% | 65% | > 100% of gross |
| 2× | −0.11 | **−0.73** | −4.4% | −33% | 65% | > 100% of gross |

- S1 fails (walk-forward −0.73 vs ≥ 0.5), S2 fails (DSR 0.13), S3 passes (correlation with trend 0.36).
- It wins often but makes too little per trade to pay 0.80% per round trip. This is the fee-math warning from RESEARCH.md in action. It is not added to v1.1.
- With N = 3, the trend v1.0 DSR is re-computed at 0.9997: A2 still passes.

## Addendum: candidate batch 1 (`research/prereg/candidates_batch1.md`, variants #4–#6, N = 6)
BTC/ETH 50/50, same sizing, costs and rebalance rules as v1.0. Sharpe at 1× (WF also shown at 2×), max DD.

| Strategy | Calibration | Walk-forward 1× / 2× | Pre-holdout | Max DD | Corr. with v1.0 | Result |
|---|---|---|---|---|---|---|
| **v1.0 Donchian ensemble** | **2.16** | 1.02 / 0.95 | **1.54** | **−16%** | — | baseline |
| C1 TSMOM {30, 90, 180, 365} | 1.65 | 1.06 / 0.93 | 1.34 | −20% | 0.92 | not eligible (B4) |
| C2 price > SMA {20, 50, 100, 200} | 1.96 | 0.99 / 0.80 | 1.44 | −22% | 0.95 | not eligible (B4) |
| C3 vol-targeted always-long | 1.32 | 0.98 / 0.97 | 1.14 | **−40%** | 0.76 | benchmark |

**What this says:**
- **None of the simpler trend rules beats v1.0.** All three are highly correlated with it (0.92–0.95), which is what you would expect if they capture the same underlying trend effect. v1.0 stays.
- **The important finding is C3.** In 2021–2024, plain vol-targeted buy-and-hold had about the same Sharpe as v1.0 (0.97 vs 0.95 at 2×). The trend timing's value in that period was **drawdown control** (−16% vs −36%), not a better risk-adjusted return. Over the full pre-holdout sample, timing did add Sharpe (1.54 vs 1.14), mostly from 2017–2020. Be honest about this when presenting results: "same Sharpe, less than half the drawdown" is the recent-period claim.
- With N = 6, v1.0's DSR is still ≥ 0.99, but every extra variant raises the bar.

## Reference: live failure criterion #2 levels (`research/dd_windows.py`)
Worst drawdown in any rolling window of the backtest (v1.0, 1× cost, pre-holdout), and the live stop level at 1.5× that.

| Live window | Backtest worst DD | **Stop the strategy if live DD is beyond** |
|---|---|---|
| 30 days | −9.0% | −13.5% |
| 91 days | −9.9% | −14.8% |
| **182 days (6-month evaluation)** | −12.5% | **−18.7%** |
| 365 days | −13.0% | −19.5% |
| 730 days | −15.6% | −23.3% |

Note: at 6 months this criterion (−18.7%) is tighter than the 25% kill switch, so the evaluation rule would stop the strategy before the kill switch fires.

## Addendum: candidate batch 2 (`research/prereg/candidates_batch2.md`, variants #7–#8, N = 8)

| Strategy | Calibration 1× | Walk-forward 1× / 2× | Max DD | Corr. with v1.0 | Result |
|---|---|---|---|---|---|
| v1.0 | 2.16 | 1.02 / 0.95 | −16% | — | baseline |
| D1 + BTC regime filter on ETH | 2.20 | 1.00 / 0.93 | −17% | 1.00 | not eligible |
| D2 weekly decisions only | 1.90 | 0.91 / 0.85 | −21% | 0.97 | not eligible (worse) |

- D1 changes almost nothing. ETH's own trend states already line up with BTC's most of the time.
- D2 is worse on every measure. Acting on the daily close matters, which supports v1.0's daily schedule.
- v1.0's DSR at N = 8 is still 0.998. **Six alternatives tried, none better.** They are highly correlated with v1.0, so this shows the trend effect is robust across implementations and v1.0 is not a fragile pick. It does not prove v1.0 is uniquely good.

## Addendum: risk-free rate and idle cash (`research/cash_yield.py`)
Every Sharpe above uses rf = 0, as pre-registered. v1.0 holds cash ~85% of the time, and T-bills paid ~5% in 2023–24, so rf = 0 flatters it. Using approximate annual-average 3-month T-bill rates:

| Window (cost) | Sharpe, rf = 0 (as registered) | **Excess Sharpe, idle cash** | Excess Sharpe, idle cash in T-bills | CAGR without → with T-bill yield |
|---|---|---|---|---|
| Calibration (1×) | 2.16 | 2.06 | 2.15 | 32.6% → 34.3% |
| Walk-forward (1×) | 1.01 | **0.80** | 0.96 | 14.7% → 17.4% |
| Walk-forward (2×) | 0.94 | **0.73** | 0.89 | — |
| Pre-holdout (1×) | 1.54 | 1.39 | 1.51 | 22.9% → 25.1% |

- **The acceptance result stands as registered** (A1 used rf = 0). Even the strict excess-return walk-forward Sharpe at 2× (0.73) clears the 0.5 bar. But **0.73 is the honest planning number**, not 0.95.
- **Product idea (a v1.1 operational proposal, not a strategy change):** park idle cash in a T-bill ETF in the same Alpaca account. It adds ~2–3% a year and recovers most of the gap. It also adds equity orders and a second asset class to the risk manager, so it is out of scope for v1.0.

## Addendum: year by year (`research/yearly.py`, v1.0 daily portfolio, 1× cost)

| Year | v1.0 | Buy-and-hold 50/50 | v1.0 Sharpe | v1.0 max DD | B&H max DD | Avg exposure |
|---|---|---|---|---|---|---|
| 2017 (from May) | +56.2% | +695.8% | 4.03 | −8.7% | −52.6% | 17% |
| 2018 | **+2.2%** | **−75.6%** | 0.38 | −7.7% | −88.4% | 3% |
| 2019 | +18.0% | +49.1% | 1.31 | −9.1% | −53.9% | 10% |
| 2020 | +50.6% | +346.5% | 2.65 | −8.2% | −56.1% | 19% |
| 2021 | +25.3% | +175.7% | 1.34 | −10.3% | −53.3% | 16% |
| 2022 | **−5.3%** | **−66.5%** | −1.63 | −5.4% | −69.4% | 3% |
| 2023 | +17.5% | +116.8% | 1.15 | −9.1% | −22.7% | 30% |
| 2024 | +23.7% | +81.7% | 1.34 | −13.0% | −35.8% | 25% |

- **The pattern:** it captured roughly 10–35% of each bull year's gain and avoided almost all of each crash. 2018 and 2022 were flat or a small loss while holding lost 66–76%. That is the honest pitch: a defensive crypto exposure, not a way to beat buy-and-hold in bull markets.
- **The Sharpe estimate is uncertain:** pre-holdout Sharpe 1.54, with a 95% block-bootstrap interval of **[0.71, 2.31]**. The lower end is still clearly positive. The strict excess-return Sharpe (see the risk-free addendum) would be lower again.

---

## Addendum: landscape sweep (2026-12-10)

756 neighbouring trend configs at 2× costs, pre-holdout (`research/output/sweep_summary.json`). Every one has positive walk-forward Sharpe and 98.5% clear 0.5. v1.0 (0.946) ranks at the 82nd percentile among BTC+ETH configs: good but not the best, which is what you'd expect from a rule that was fixed in advance and not tuned. Medians move very little with vol target (0.83 throughout), threshold (0.81→0.85) or lookback scale (0.76 at 0.5×, otherwise 0.84–0.85). The edge is a broad plateau, not a fitted peak. The BTC+ETH book (0.89) beats either asset alone (BTC 0.85, ETH 0.75). Nothing changes in v1.0. A higher threshold looks slightly better, but the gap is within noise and acting on it would cost N ≥ 764.

---

## Addendum: candidate E1, blend of trend definitions (2026-12-10, N = 9)

Pre-registered in `research/prereg/candidates_batch3.md` before any code existed. E1 averages the v1.0 Donchian, C1 TSMOM and C2 SMA family targets equally.

| | Calibration Sharpe 1× | WF Sharpe 1× | WF Sharpe 2× | Pre-holdout CAGR | Max DD | DSR (N=9) | Corr. with v1.0 |
|---|---|---|---|---|---|---|---|
| E1 | 1.93 | 1.06 | 0.93 | 24.5% | −18.0% | 0.995 | 0.97 |
| v1.0 | — | — | 0.95 | 23% | −16% | 0.997 (N=9) | 1 |

B1–B3 pass; **B4 fails** (−0.02 vs the required +0.20). The prediction stated in advance held: high correlation and no gain. Blending in other trend definitions adds turnover (169 sub-model trades/yr) without improving risk-adjusted return. **v1.0 unchanged.** That makes six pre-registered alternatives tested (C1, C2, D1, D2, E1, plus the sleeve), and none beats v1.0 by a meaningful margin. The variations that look sensible have now been checked; further candidates would mostly add N.

---

## Addendum: what "normal" looks like live (2026-12-10)

Descriptive, from the v1.0 daily BTC/ETH book, 1× cost, 2017-05 → 2024-12 (`research/expectations.py`, `research/output/expectations.json`). Use it to judge live behaviour **before** reacting to it.

| Behaviour | Backtest |
|---|---|
| Time fully flat (no position at all) | 23% of days; flat spells median 25 days, longest 60 |
| Time below a previous equity peak | median spell 2 days, 90th percentile 56 days, **longest 937 days** (May 2021 → Dec 2023, at most −16%) |
| Sub-model trades per year | ~40 (both assets, 7 lookbacks each) |
| Win rate | 54%; average win +127% price move vs average loss −9% (unweighted sub-model trades) |
| Losing streaks (sub-model trades in a row) | 90th percentile 6.5, **longest 14** |
| Months | 48% negative; worst −5.3%, best +18.5%; longest run of negative months 5 |
| Time to the 20 closed trades the evaluation needs | ~6 months at the average rate, so the "6 months or 20 trades, whichever is later" rule usually lands around month 6 |

None of these is a stop signal by itself. The stop criteria are only the three in PREREGISTRATION §4.8, which the weekly report tracks. A run of 10 losing trades, two quiet months, or a year without a new equity high are all inside what the backtest already produced.

---

## Addendum: false-stop risk of the live criteria (2026-12-10)

`research/false_stop.py`: a 20-day block bootstrap of v1.0's own daily net returns, 10,000 paths of 182 days each. The question: **if the backtest is exactly right, how often do the §4.8 rules stop v1.0 at the 6-month evaluation anyway?**

| Return source | Sharpe of source | P(net Sharpe < 0) | P(DD beyond −18.7%) | P(any stop) |
|---|---|---|---|---|
| Pre-holdout, 1× | 1.54 | **19.7%** | 0.2% | 19.7% |
| Walk-forward, 1× | 1.02 | **29.7%** | 0.3% | 29.7% |
| Pre-holdout, 2× | 1.48 | **20.8%** | 0.2% | 20.8% |
| Walk-forward, 2× | 0.95 | **31.6%** | 0.4% | 31.6% |

- **Criterion 2 (drawdown) is well calibrated:** a real edge almost never trips it by chance.
- **Criterion 1 (Sharpe < 0 at 6 months) is not:** a strategy that is exactly as good as the walk-forward says gets stopped about **1 time in 3** through noise alone. Conversely, a strategy with zero edge passes it about half the time. Six months is too short for a Sharpe test to separate the two.
- **Nothing is changed.** The pre-registered criteria stand unless the owner amends them. Any amendment must happen **before live trading starts** (while no live data exists, so it can't be tuned to results), as a versioned change with the reason logged. See DECISIONS D-017.

---

## Addendum: where the return comes from (2026-12-10)

Gross P&L attribution by asset × lookback (`research/attribution.py`), evaluation start → 2024, before costs and caps. Descriptive only.

| Lookback | 20d | 30d | 60d | 90d | 150d | 250d | 360d |
|---|---|---|---|---|---|---|---|
| Share of gross P&L | 16% | 17% | 15% | 15% | 12% | 12% | 13% |

- **No single lookback carries the strategy.** All 14 asset × lookback slices are profitable on their own (slice Sharpe 0.80–1.56). The ensemble isn't hiding one lucky parameter behind six passengers.
- BTC contributes 56% and ETH 44%. ETH's long lookbacks are the weakest slices (Sharpe 0.8–1.0) but still positive.
- Live use: if live results ever diverge from the backtest, compare this attribution on live fills first. A divergence concentrated in one lookback points to an implementation problem, not a market regime change.

## Addendum: order sizes vs exchange minimums (2026-12-10, `research/min_order.py`)
Descriptive; no rule change, not counted in N. Each pre-holdout v1.0 fill (523 orders) is measured as a fraction of equity at the time and scaled to a live account. The median order is **2.6% of equity** (p10 1.1%, p90 5.8%).

| Account | Median order | Orders < $5 | Orders < $10 | Orders < $25 | Notional < $10 |
|---|---|---|---|---|---|
| $500 | $13 | 9% | 36% | 85% | 15% |
| $1,000 | $26 | 3% | 9% | 48% | 2% |
| $2,000 | $52 | 2% | 3% | 12% | 0.2% |

Most orders are small drift and partial (one-of-seven sub-model) rebalances, so the share of *notional* affected is far lower than the share of orders. What it means depends on Alpaca's real minimum, which the Phase 0 check prints (`min_order_usd_at_mid`). Near $1, it is irrelevant at any of these sizes. Near $10, a $500 account would skip over a third of its orders and track the backtest loosely. In that case start at $1,000 rather than move any rule. Skipped orders are logged, and drift catches up at the next bar that crosses the threshold.
