# Pre-registration: candidate batch 1 (C1–C3)

- **Written and committed:** 2026-12-10, **before** any code that evaluates them existed.
- **Purpose:** test whether simpler, well-documented trend rules match or beat v1.0, and measure how much of v1.0's result comes from vol-targeting alone (C3).
- **Variants:** #4–#6 in `research/variants_log.md`. All count toward N.

## Common to all
- Data, bars, sigma_90, sub-model weight `min(0.25 / sigma_90, 1)`, the 50/50 BTC/ETH split, caps, rebalance rule (trade on any sub-model state change, else > 20% relative drift), taker cost grid (base 0.40% per side), windows and evaluation start (2017-05-12): **identical to v1.0**. The holdout stays locked.
- Asset target = mean of the sub-model weights (flat = 0), as in v1.0.

## C1: time-series momentum ensemble
- Lookbacks L ∈ {30, 90, 180, 365} days.
- Sub-model L is long at close t if `close_t / close_{t−L} − 1 > 0`, otherwise flat.

## C2: price-above-moving-average ensemble
- n ∈ {20, 50, 100, 200} days.
- Sub-model n is long at close t if `close_t > SMA_n(t)` (simple mean of the last n closes, including t), otherwise flat.

## C3: vol-targeted always-long (benchmark, never a trading candidate)
- Always long. Asset target = `min(0.25 / sigma_90, 1)`. Rebalances only through the 20% drift rule.

## Acceptance (C1, C2), to be eligible for a v1.1 *proposal* only
All of:
- **B1.** Walk-forward (2021–2024) net Sharpe at 2× ≥ 0.5.
- **B2.** DSR ≥ 0.95 (evaluation start → 2024-12-31, 1×, N = current variant count).
- **B3.** Calibration Sharpe at 1× > 0.
- **B4.** Beats v1.0's walk-forward Sharpe at 2× by ≥ 0.20. Without a clear margin there is no reason to switch.

C3 is reported only: it answers "what does trend timing add on top of vol-targeting?"
