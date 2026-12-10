# Pre-registration: local-low mean-reversion sleeve, v1.0 (research only, not traded)

- **Written:** 2026-12-10, committed **before** the sleeve's first backtest run.
- **Source:** CLAUDE.md §4.7 (inspired by Padyšák & Vojtko 2022, not their exact specification).
- **Variant count:** this is variant #3 in `research/variants_log.md`.

## Rules (daily BTC/USD, Coinbase data, same bar construction as v1.0)
- **Filter:** close_t > SMA200_t (simple mean of the last 200 closes, including t).
- **Entry:** if flat, the filter holds, and close_t == lowest close of the last 10 days (including t) → go long at close_t. Record entry price E and ATR_E = ATR(14) at entry. ATR uses the simple 14-day mean of true range, with TR = max(high−low, |high−prev close|, |low−prev close|).
- **Exit,** whichever happens first, checked at each close while long:
  1. close_t > 10-day Donchian midline_t, i.e. (highest + lowest close of the last 10 days including t) / 2; or
  2. the position has been held 10 days (exit at the 10th close after entry); or
  3. close_t ≤ E − 2 × ATR_E.
  The entry day itself is not checked for exits.
- **Sizing:** when long, weight = min(0.25 / sigma_90, 0.50) of equity (same sigma_90 as v1.0). Flat → 0.
- **Rebalancing and execution:** identical to v1.0. Trade on any state change, otherwise only on > 20% relative drift. Fills at the close, taker cost on every fill.
- **Costs:** the same grid as v1.0 (base 0.40% per side).
- **Windows:** the same as v1.0. Evaluation starts 2017-05-12; the holdout stays locked.

## Acceptance (all must hold to be worth adding to a later version)
- **S1.** Walk-forward (2021–2024) net Sharpe at 2× base cost ≥ 0.5.
- **S2.** DSR ≥ 0.95, evaluation start → 2024-12-31, at 1×, with N = total variants (3).
- **S3.** Correlation of daily net returns with the v1.0 daily portfolio, pre-holdout at 1× cost, < 0.7.

Passing does **not** add it to v1.0. It would only be eligible for a v1.1 proposal, which would go through paper trading first.
