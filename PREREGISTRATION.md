# Pre-registration: Crypto Trend Bot, Strategy v1.0

- **Version:** v1.0
- **Date written:** 2026-12-09 (UTC)
- **Frozen at commit:** _(filled in by the commit after this file is first committed; see git log)_
- **Status:** written and committed **before** any price data was downloaded for evaluation.

Rules here are binding. Any change gets a new version (v1.1, ...) with a dated reason in the change log at the bottom. v1.0 is never edited silently. Only two things may change in v1.0 after this commit: the header's commit hash, and the provisional spread value in §5, which is replaced by the mechanical rule stated there.

---

## 1. Universe
- Live candidates: BTC/USD, ETH/USD.
- Shadow (reported only, never in the portfolio): SOL/USD.

## 2. Data
- Source for research: **Coinbase Exchange public 1-hour candles** (BTC-USD from 2015-07-20, ETH-USD from 2016-05-18, SOL-USD from 2021-06), aggregated by our own code.
- Cross-check source: Alpaca crypto 1-hour bars (from 2021-01-01). Overlap discrepancies get logged; they do not change rules.
- **Daily bar:** covers [00:00, 24:00) UTC. Its close is the close of the 23:00 UTC hourly candle (the last available hourly close in that day). Labelled by the day's start date. Decisions happen at that close.
- **4h bar:** covers [00,04), [04,08), ... [20,24) UTC. Its close is the last hourly close inside it.
- Missing hourly candles (Coinbase emits none for hours without trades) are forward-filled from the previous close with zero volume. A daily bar with zero hourly candles is flagged in the integrity report.
- Integrity checks: monotonic timestamps, no duplicates, no zero or negative prices, flag single-bar moves > 25%.

## 3. Strategy rules (both variants)

### 3.1 Trend sub-models
Lookbacks in days: **n ∈ {20, 30, 60, 90, 150, 250, 360}**. In the 4h variant, a lookback is n × 6 bars.

For each lookback, per asset, at each bar close t:
- `hi_t` / `lo_t` = highest / lowest close over the last N bars **including bar t**. `mid_t = (hi_t + lo_t) / 2`.
- If **flat** and `close_t >= hi_t` (i.e. close is the N-bar high): go long, set `stop_t = mid_t`.
- If **long**: `stop_t = max(stop_{t-1}, mid_t)`; then if `close_t <= stop_t`: go flat.
- A sub-model stays flat until N bars of history exist.

### 3.2 Sizing
- `sigma_90` = sample std of the last 90 **daily** close-to-close log returns × sqrt(365). The 4h variant uses the most recent **completed** daily bar's value, so no partial day is used.
- Sub-model weight when long: `w = min(0.25 / sigma_90, 1.0)`. Flat → 0. If sigma_90 is NaN, zero or non-finite → weight 0 (go flat) and log/alert.
- Asset target = mean of the 7 sub-model weights.
- Portfolio target per asset = 0.5 × asset target (50/50 split). Caps: per asset ≤ 60% of equity, total ≤ 100%. (With these rules the caps cannot bind; they are a safety net.)
- Standalone per-asset results (for reporting only) use 1.0 × asset target.

### 3.3 Rebalancing
At each bar close, per asset:
1. If any sub-model changed state at this bar → trade to target.
2. Else if target > 0 and `|target − current| / target > 0.20` → trade to target.
3. Else if target == 0 and current > 0 → trade to 0.
- `current` = position market value / total equity at the bar close.
- Orders below the venue minimum notional are skipped and logged.

### 3.4 Backtest execution model
- Fill price = bar close. Every fill is charged the full **per-side cost** (§5) on traded notional. **Taker assumed on every fill.**
- Cash earns 0%. No leverage, no shorting.
- The portfolio starts trading at the **evaluation start**: the first daily bar at which **every** live asset has 360 days of closes and 90 daily returns. Sub-model state machines run from the earliest data, so the starting positions reflect signals already in progress. Positions are bought at the evaluation-start close.

## 4. Windows
- **Calibration:** evaluation start (≈ mid-2017) to 2020-12-31. Nothing is fitted; this is a sanity window.
- **Walk-forward:** 2021-01-01 to 2024-12-31.
- **Holdout:** 2025-01-01 to the end of the available data. The code locks it. It is opened **once**, after the pre-holdout results are written, and opening it is recorded in `research/HOLDOUT_OPENED`.
- **Known contamination:** the lookbacks and the 25% vol target come from Zarattini, Pagani & Barbon (2025), whose sample ran to March 2025. Only about April 2025 onward is out of sample with respect to the parameter choice. The holdout is therefore weaker evidence than its name suggests, and reports will say so.

## 5. Cost model
- **Base per-side cost = 0.25% Alpaca taker fee + half-spread + 0.05% slippage buffer.**
- Half-spread: **provisional 0.10%** until the spread logger has ≥ 7 days of data. It is then replaced mechanically by the **median observed half-spread across all hours** for that asset, with no discretion. Every result reports which half-spread value it used.
- Provisional base: **0.40% per side (0.80% round trip)**.
- Cost grid: **1×, 2×, 3×** base, plus 0.10%, 0.25% and 0.50% per side for comparison with the source paper.
- Before results are produced, the fee schedule must be checked against Alpaca's fee page. If it differs, that is a v1.1 change with a logged reason.

## 6. Metrics reported
For each variant (daily, 4h) × {BTC standalone, ETH standalone, SOL shadow standalone, BTC/ETH portfolio} × cost level × window:
CAGR, Sharpe (daily returns, sqrt(365), rf = 0), Sortino, max drawdown, time in market, sub-model trades per year, win rate, average win / average loss, turnover, fee drag (% of gross P&L). Buy-and-hold is shown for comparison. Returns for the 4h variant are sampled at the daily close, so they can be compared directly with the daily variant.

## 7. Backtest acceptance criteria (Phase 2 → Phase 3)
The daily variant is **accepted for paper trading** only if all of these hold for the BTC/ETH portfolio:
- **A1.** Walk-forward (2021–2024) net Sharpe at **2× base cost ≥ 0.5**.
- **A2.** Deflated Sharpe Ratio ≥ **0.95** on evaluation start → 2024-12-31 at 1× base cost. N = the total variant count in `research/variants_log.md` at run time. DSR at N = 10 and N = 50 is also reported, as a sensitivity check for the source paper's own unreported search.
- **A3.** Calibration window net Sharpe at 1× base cost > 0.
- **A4.** Holdout net Sharpe at 1× base cost > 0 (checked once, after A1–A3 are recorded).

**Flags** are reported prominently but do not reject the strategy:
- Block-bootstrap 95th-percentile max drawdown (≥ 1,000 runs, 20-day blocks) is greater than the 25% kill switch.
- Historical count of days that would have tripped the 5% daily-loss kill switch.
- **Fragility:** a robustness configuration (lookbacks × 0.8 / 1.2; vol target 15–35%) whose pre-holdout Sharpe at 1× is below half the base configuration's.
- PBO (CSCV across the robustness grid) > 0.5.

**4h vs daily:** the 4h variant replaces daily only if its net Sharpe at 2× cost beats daily's by **≥ 0.20** in **both** walk-forward and holdout, **and** its DSR ≥ 0.95. Otherwise daily is the only live candidate.

## 8. Live failure criteria (Phase 4/5), unchanged from the build plan §4.8
Evaluate at 6 months or 20 closed trades, whichever is later. Stop if:
1. Realized net Sharpe < 0.
2. Max drawdown > 1.5× the backtest's worst drawdown over a window of equal length.
3. Average (fees + slippage + spread) per round trip > 2× the backtest cost assumption.

**Definition of a closed trade:** one **sub-model round trip** (one lookback on one asset going flat → long → flat). Asset-level round trips (asset position 0 → >0 → 0) are reported alongside. Reason: with a 360-day sub-model in the ensemble, an asset can stay partly long for a year or more, so asset-level round trips could take years to reach 20. That would make "whichever is later" open-ended.

## 9. Variant accounting
Each distinct rule set that is backtested gets a line in `research/variants_log.md` before it runs: daily v1.0, 4h v1.0, and later the local-low sleeve. Robustness perturbations are diagnostics, not selection candidates. They are logged as a group but do not count toward N, and the sensitivity DSRs at N = 10 and N = 50 cover that choice.

---

## Change log
- v1.0 (2026-12-09): initial registration.
