# Pre-registration: candidate batch 2 (D1–D2), adjustments to v1.0

- **Written and committed:** 2026-12-10, **before** any code that evaluates them existed.
- **Variants:** #7–#8 in `research/variants_log.md`. Both count toward N, which becomes 8.
- Everything not stated here is **identical to v1.0** (rules, sizing, costs, rebalance, windows; holdout locked).
- Acceptance: the same B1–B4 as `candidates_batch1.md` (B4 = beat v1.0's walk-forward Sharpe at 2× by ≥ 0.20).

## D1: BTC regime filter on ETH
- BTC: exactly v1.0.
- ETH: each v1.0 ETH sub-model's long state is **ANDed** with "BTC regime on", where BTC regime on = at least one of BTC's 7 v1.0 sub-models is long at the same close. When the regime is off, ETH sub-models contribute 0 weight. ETH's own state machines (entries, stops) run unchanged underneath. The filter only gates their weight, so turning the regime back on reinstates whatever ETH sub-models are long.
- `changed` for ETH = any change in the gated ETH sub-model states.
- Rationale: ETH breakouts during BTC downtrends may be more often false.

## D2: weekly decision schedule
- Signals and v1.0 state machines run daily as normal, but **orders are only placed at the Sunday 00:00 UTC close** (the daily bar labelled Saturday). On other days no rebalance happens, whatever changed.
- On each decision day, `changed` = any sub-model state change since the previous decision day.
- Rationale: tests whether daily timing matters, and halves or better the number of rebalances.
