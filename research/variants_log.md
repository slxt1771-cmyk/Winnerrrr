# Variants log

Every rule set backtested, including discarded ones. The count of entries marked **[counts]** is N for the Deflated Sharpe Ratio.

| # | Date | Variant | Status | Counts toward N |
|---|---|---|---|---|
| 1 | 2026-12-09 | Trend ensemble v1.0, daily bars | pre-holdout: A1–A3 pass | [counts] |
| 2 | 2026-12-09 | Trend ensemble v1.0, 4h bars (same lookbacks in days) | pre-holdout: does not beat daily | [counts] |
| 3 | 2026-12-10 | Local-low mean-reversion sleeve v1.0 (research only; research/PREREG_SLEEVE_v1.md) | **rejected** (S1, S2 fail: WF Sharpe −0.73 at 2×; DSR 0.13) | [counts] |
| 4 | 2026-12-10 | C1 time-series momentum ensemble (research/prereg/candidates_batch1.md) | not eligible (B4: WF 2× 0.93 vs v1.0 0.95) | [counts] |
| 5 | 2026-12-10 | C2 price-above-SMA ensemble (research/prereg/candidates_batch1.md) | not eligible (B4: WF 2× 0.80) | [counts] |
| 6 | 2026-12-10 | C3 vol-targeted always-long benchmark (research/prereg/candidates_batch1.md) | benchmark reported | [counts] |
| 7 | 2026-12-10 | D1 v1.0 + BTC regime filter on ETH (research/prereg/candidates_batch2.md) | not eligible (WF 2× 0.93; corr 1.00 with v1.0) | [counts] |
| 8 | 2026-12-10 | D2 v1.0 with weekly (Sunday) decisions (research/prereg/candidates_batch2.md) | not eligible (WF 2× 0.85, worse) | [counts] |
| 9 | 2026-12-10 | E1 blend of Donchian/TSMOM/SMA definitions (research/prereg/candidates_batch3.md) | not eligible (B4: WF 2× 0.93 vs 0.95; corr 0.97, as predicted) | [counts] |
| — | 2026-12-09 | Robustness grid: lookbacks ×0.8/×1.2, vol target 15/20/30/35% | diagnostic | no (see prereg §9) |

## Diagnostic: landscape sweep (2026-12-10) — NOT a selection, does not change N=8

`research/sweep.py`: 756 configs = lookback set {all7, fast4, slow3} × lookback scale {0.5…2.0} × vol target {15,25,35%} × rebalance threshold {10–40%} × book {BTC, ETH, BTC+ETH}, 2× costs, pre-holdout only.
- 100% of configs have WF Sharpe > 0; 98.5% > 0.5. Portfolio-config WF Sharpe median 0.89 (5–95%: 0.74–0.99).
- v1.0 WF Sharpe 0.946 → 82nd percentile among portfolio configs. PBO 0.33.
- **Rule:** any config later proposed from this landscape must be pre-registered and evaluated with N ≥ 8 + 756 = 764.
