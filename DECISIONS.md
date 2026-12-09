# Decisions log

Judgment calls and deviations from CLAUDE.md (the build plan). Newest last.

## D-001 (2026-12-09): Kill-switch halt blocks risk-adding orders but still allows exits
CLAUDE.md §5 says a halt stops all trading. A halt is most likely during a crash, which is exactly when trend stops want to sell, so a full freeze leaves the account holding what the stops were meant to exit. Proposed behaviour: while halted, only orders that reduce exposure (stop exits, moves to flat) are allowed. The halt still latches until a human removes `state/HALT`. **Status: proposed to owner, not yet confirmed.** Affects Phase 3 code only, not the backtest.

## D-002 (2026-12-09): "Closed trade" = sub-model round trip
Pre-registered in PREREGISTRATION.md §8, with the reason given there. Asset-level round trips are reported alongside. This reverses my first suggestion to the owner (asset-level): an asset can stay partly long for a year or more under the 360-day sub-model, which could make the evaluation trigger unreachable.

## D-003 (2026-12-09): Long history comes from Coinbase public candles, not Alpaca
Alpaca's crypto bars start 2021-01-01, too short for the 2015+ windows. Coinbase Exchange public 1h candles go back to 2015-07-20 (BTC) and need no key. Alpaca data is used to cross-check the overlap.

## D-004 (2026-12-09): Custom backtest engine instead of vectorbt
The backtester calls the same pure strategy functions (`bot/strategy/*`) the live runner will use, which satisfies the backtest/live parity requirement by construction. It is a plain Python loop over bars, fast enough here (~4k daily and ~25k 4h bars). vectorbt's open-source version is in maintenance mode and makes it easy to introduce lookahead when slicing arrays (RESEARCH.md). No functionality from the plan is lost.

## D-005 (2026-12-09): Backtest acceptance criteria were not defined in the plan
The plan defines live failure criteria (§4.8) but no Phase 2 pass/fail bar. I pre-registered A1–A4 in PREREGISTRATION.md §7, using the conservative reading.

## D-006 (2026-12-09): Unverified facts used as placeholders
- Alpaca fees 0.15% / 0.25%: not yet verified against Alpaca's fee page (docs host is not reachable from this container). Used as stated in the research.
- Alpaca minimum order notional: placeholder $1 in `config/settings.yaml`. Verify via the `/v2/assets` endpoint once paper keys are available.
- Half-spread: provisional 0.10% per side until ≥ 7 days of spread logs exist.

## D-007 (2026-12-09): Alpaca's own crypto venue looks thin
Alpaca BTC/USD 1h bars for 2026-12-01 show 14–42 trades and < 0.2 BTC of volume per hour. Spreads and maker-fill rates on Alpaca may be worse than the research assumed. The spread logger (Phase 1) has to measure this before any live money goes in.

## D-008 (2026-12-09): Volume-aware fill model (owner request), reported next to the pre-registered model
- **Price impact:** walk Alpaca's own order book. The spread logger records the cost of $100–$50k market orders every minute. The backtest uses the p75 per asset and side, and a 2× stress version.
- **Participation cap:** at most 1% of **Coinbase** USD volume in the hour after each bar close; the remainder carries to the next bar. Alpaca's own prints are not used for the cap. Its market makers hedge elsewhere, so its prints (about 0.2 BTC/hour) hugely understate the liquidity behind its quotes (about $167k within 10 bps of mid on BTC in a live snapshot).
- This is a cost-model diagnostic, not a strategy change: no new variant and no DSR impact. The pre-registered flat cost model stays the acceptance basis.
- **Limitation:** today's book is applied to all history (2017's books were thinner). The participation cap does use each period's historical volume.

## D-009 (2026-12-09): Coinbase vs Alpaca cross-check
- BTC and ETH daily closes agree closely: median difference 1.4–1.8 bps, 99th percentile < 14 bps, daily-return correlation 0.9998. The worst day for both was 2023-05-07 (~1.7%). The Coinbase history is a valid stand-in for Alpaca on BTC/ETH.
- **SOL on Alpaca is unreliable:** 418 of 2,167 days had no trades at all, and closes were up to 90% away from Coinbase (around 2024-03-31). Return correlation is only 0.25. SOL stays paper-only. If the shadow is ever evaluated on Alpaca, its paper results need their own sanity checks on prices.
