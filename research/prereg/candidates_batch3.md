# Pre-registration: candidate batch 3 (E1), blend of trend definitions

- **Written and committed:** 2026-12-10, **before** any code that evaluates it existed.
- **Variant:** #9 in `research/variants_log.md`. It counts toward N, which becomes 9.
- **Not drawn from the landscape sweep.** E1 uses no lookback, threshold or vol target that differs from v1.0, C1 or C2 as already registered. Its parts were all specified before the sweep ran.
- Everything not stated here is **identical to v1.0** (bars, sigma_90, sub-model weight `min(0.25/sigma_90, 1)`, 50/50 BTC/ETH, caps, 20% drift rule, taker cost grid, windows, evaluation start; holdout locked).
- Acceptance: the same B1–B4 as `candidates_batch1.md` (B4 = beat v1.0's walk-forward Sharpe at 2× by ≥ 0.20).

## E1: equal blend of three trend definitions
- Family targets per asset, each computed exactly as already registered:
  - **Donchian:** v1.0 (7 sub-models).
  - **TSMOM:** C1 (4 sub-models).
  - **SMA:** C2 (4 sub-models).
- Asset target = **mean of the three family targets** (each family = 1/3, regardless of its sub-model count).
- `changed` = any sub-model state change in any family at that close.
- Closed trades = the union of all 15 sub-models' round trips.
- Rationale: different trend definitions disagree on timing. Averaging them should cut the variance coming from any one definition's entry and exit timing (the "timing luck" argument). Expected outcome, stated in advance: correlation with v1.0 is high (> 0.9), and B4 probably fails. This is a cheap, honest test of whether diversifying the definition adds anything.
