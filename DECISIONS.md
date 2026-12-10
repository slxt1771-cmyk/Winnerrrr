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
- Alpaca fees 0.15% / 0.25%: not yet verified against Alpaca's fee page (docs host is not reachable from this container; re-tried 2026-12-10, still unresolvable). Used as stated in the research. First-hand check: `scripts/paper_drill.py` saves Alpaca's own fee records (CFEE) for its round trip in `research/output/paper_drill.json`.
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

## D-010 (2026-12-10): Live signals use the same Coinbase hourly data as the backtest
Execution is on Alpaca, but signals are computed from Coinbase hourly candles, refreshed incrementally and aggregated by the same code as the backtest. Reasons: backtest/live parity by construction; 360+ days of history are needed at startup; and Alpaca's own bars have empty hours (SOL especially, D-009). BTC/ETH prices agree to ~2 bps median, so the signal is the same. Alpaca quotes are used for order pricing and the stale-quote kill switch.

## D-011 (2026-12-10): No post-only flag for Alpaca crypto
alpaca-py 0.45 exposes no post-only option, and crypto orders accept only GTC/IOC time-in-force. "Maker-first" is therefore a passive GTC limit at the best bid (buy) or best ask (sell), rounded away from the spread. The market fallback uses IOC. A limit order can still execute as taker if the market moves through it before it rests. Real maker/taker status will come from Alpaca's fee activities (CFEE) when reports are built.

## D-012 (2026-12-10): Live state = full recompute + persisted audit copy
Each cycle recomputes the sub-model states from the full bar history with the backtest's own functions, so live always equals backtest. The resulting states and stops are persisted per cycle (with the previous cycle's copy alongside), which makes restarts and audits possible. Orders are written to the DB before submission; on restart, unresolved orders are looked up at the broker, open ones are canceled, and fills are logged before reconciliation runs.

## D-013 (2026-12-10): 4h variant and SOL run as simulated books
One Alpaca paper account can only hold one strategy's positions. The daily variant trades the Alpaca paper account; the 4h variant and the SOL shadow run on a simulated broker fed by live Alpaca quotes. They assume taker fills at the ask/bid, which is the same worst case as the backtest. If the owner creates a second paper account, the 4h book can switch to it.

## D-014 (2026-12-10): Missing bar = 10 one-minute retries, then halt
A daily candle can arrive a few seconds late. The runner retries for 10 minutes before the "missing expected bar" kill switch fires.

## D-015 (2026-12-10): Actual fees synced from Alpaca's CFEE activities, stored raw
Fill logs carry an *estimated* fee (rate × quantity). Each cycle also stores Alpaca's own crypto fee records (`/v2/account/activities/CFEE`) raw in `fee_activities`. Failure criterion #3 (cost per round trip ≤ 2× the assumption) should use these. Their field mapping is unverified until real paper data exists, so the weekly report does not parse them yet.

## D-016 (2026-12-10): Orders are only booked once their status is final
Alpaca cancels are asynchronous: right after `cancel()` an order can read `pending_cancel` and still fill. The executor used to treat that as finished and re-quote / market-order the "remainder" on top of it. In a simulated race this produced 16 orders for one rebalance. Now:
- After a cancel or market order the executor polls (≤30 s) for a terminal status (`filled`, `canceled`, `expired`, `rejected`, `done_for_day`, `replaced`).
- If none arrives it places nothing more that cycle, leaves the order `submitted` in the store and raises an error event.
- Crash recovery refuses to book a non-final order (it raises; the runner backs off and retries), so a fill is never counted twice or missed.
- Related: `find_order_by_client_id` returns "not found" only on HTTP 404; other errors propagate. Conservative choice: a stuck cancel costs one missed rebalance, never an over-trade.

## D-017 (2026-12-10): OPEN, for the owner: criterion 1 has a ~20–32% false-stop rate at 6 months
Bootstrap of v1.0's own returns (validation report, false-stop addendum): if the backtest is right, "net Sharpe < 0" at the 6-month evaluation still stops the strategy 20–32% of the time. The drawdown criterion's false-stop rate is ~0.3%.
- **Not changed.** PREREGISTRATION v1.0 §4.8 stands as written.
- Options for the owner, to decide **before** any live data exists:
  - (a) Keep it as is, accepting roughly a 1-in-4 chance of stopping a working strategy.
  - (b) Amend in v1.1: criterion 1 becomes "net Sharpe < 0 at 12 months / 40 closed trades, whichever is later"; 6 months stays a checkpoint, judged by criteria 2 and 3 only. Measured false-stop rate at 365 days: 10–11% on the full-sample return process, 20–22% on the walk-forward one (vs 20–21% / 30–32% at 6 months). Better, but still not small: no affordable horizon makes a Sharpe-only stop reliable, which is why the drawdown and cost criteria carry most of the weight.
- My recommendation: (b). The reason is statistical power, not results; no live result exists yet. Choosing it after live trading starts would be tuning, so it is only legitimate now.

## D-018 (2026-12-10): How "median half-spread across all hours" is computed (fixed before the data exists)
PREREGISTRATION §5 replaces the provisional 0.10% half-spread "mechanically" once ≥ 7 days of logs exist. Two details it leaves open are fixed here, **before** a full week of data exists, so they can't be picked after seeing the numbers:
- **Eligibility:** span ≥ 7 days **and** all 168 UTC hour × weekday cells have data for the asset.
- **Statistic:** median `spread_bps` over all snapshots ÷ 2.
- **Portfolio cost:** the engine uses one per-side cost, so it takes the **larger** of BTC/USD and ETH/USD (conservative).
- Implemented in `research/measured_cost.py` (refuses to write anything until eligible); tested in `tests/test_measured_cost.py`.

## D-019 (2026-12-10): Halt on clock skew > 30 s (new kill switch, conservative)
Not in CLAUDE.md §5, added because three existing safeguards silently depend on the local clock: "only fully closed hours" when caching candles, the 5-minute stale-quote check, and the UTC day boundary of the daily-loss switch. A clock running ahead would cache a still-forming candle as final (never corrected later) and compute signals on a partial bar.
- At startup (before any bar is fetched) and every 10 minutes, the runner compares local time with Coinbase's public `/time` (latency-corrected). If |skew| > 30 s, **every book halts** (`MAX_CLOCK_SKEW_S`, hard-coded in `risk/manager.py`).
- If the time server can't be reached, that's only a warning: network trouble is already caught by the missing-bar and stale-quote checks.
- Measured skew in this container: 0.2 s. Runbook: check `timedatectl` / NTP, then clear the halt as usual.

## D-020 (2026-12-10): Atomic recovery; reconciliation deferred while an order is in flight
Two interaction bugs between crash recovery (D-016) and reconciliation, both found on review and reproduced by tests that fail on the old code:
1. **Recovery is now one SQLite transaction** (`Store.transaction()`): recovered fills, their order statuses and the updated ledger commit together. Before, a cycle that recovered a fill and then failed (say Coinbase down after a crash) lost the fill from the ledger: a false mismatch halt. A crash between `record_fill` and the status update could also log a fill twice in the trade log.
2. **A symbol with an order still in flight is not reconciled or synced at the end of the cycle.** Before, the ledger was overwritten with the broker position, which can already include part of that order's fill; recovery then booked the whole fill again next cycle, causing a false mismatch halt. Its reconciliation now happens next cycle, right after recovery settles the order.
Neither change relaxes a check: every position is still reconciled, at the first point where its quantity is final.

## D-021 (2026-12-10): Expected positions come from the trade log; chaos test added
- **Ledger redesign.** The bot's expected position used to be an in-memory sum saved only at the end of a cycle. An ordinary API error between a recorded fill and that save (a quote request failing mid-rebalance, `get_positions` failing at the end) left the trade log and the ledger disagreeing, and the retry halted on a false state mismatch. Now expected position = the broker position at the last successful sync + every fill logged since (`Store.expected_positions`). It cannot drift from the trade log by construction. Each fill and its order's final status are written in one transaction.
- **Recovery polls ~30 s for a pending cancel to settle** (as the executor does) instead of failing the cycle at the first non-final status.
- **`tests/test_chaos.py`:** a 70-day run against a broker that throws random API errors, loses order acknowledgements, partially fills, and settles cancels slowly or never within the wait, plus data outages and random process restarts. It asserts that the books balance exactly afterwards (ledger = broker, every broker fill logged exactly once, nothing unresolved, no halt). Run against the code from earlier today, it catches false-mismatch halts both before and after the D-020 fixes; the current code passes. A one-off run of 43 seeds: every balance invariant held. Four seeds tripped only the test's own "enough activity" guard (a quiet synthetic market), not a correctness check.
- No check was relaxed. Reconciliation runs as before, against a more reliable expectation.

## D-022 (2026-12-10): Owner deposits and withdrawals are recorded, not inferred
- **Problem.** Nothing distinguished a transfer from P&L. A withdrawal of more than 5% (in a day) or 25% (from peak) would halt the bot as a "loss". Worse for the track record, a deposit counted as a *return* in the report's Sharpe, drawdown and since-inception figures.
- **Rule.** The owner records each transfer with `python -m bot.cashflow --book <book> --amount <±USD>` after it shows in the account. The next cycle rescales peak and start-of-day equity by `equity / (equity − flows)`, so the drawdown % is unchanged by the transfer. Reports use a time-weighted, flow-neutral index for Sharpe, drawdown and returns, and show net owner flows separately.
- **Conservative choices.** An unrecorded withdrawal still halts (fail-safe; record it, then clear the halt). A deposit recorded before it lands (equity ≤ the flow) halts and stays unapplied until the money arrives. Flows are append-only; mistakes are corrected with an offsetting row. Detecting transfers automatically from Alpaca's account activities (CSD/CSW) was not done: the adapter has never run against a real account, and a wrong auto-detector would silently loosen a kill switch.
- **Also fixed:** the weekly report crashed once any equity row was written at microsecond 0 (`isoformat()` then omits the fraction and pandas parsed the column naive). The report now parses ISO8601/UTC explicitly. Its Sharpe line used raw per-cycle snapshots with √365, which was wrong for 4h books; it now uses daily last values like the §4.8 section.

## D-023 (2026-12-10): Halt alerts are throttled, halting is not
- While a halt condition persists (drawdown, clock skew), the 10-minute watchdog re-fired `halt()` and each call sent an urgent push: 72 per book per 12 hours. That trains the owner to mute the channel the kill switches depend on.
- Now: the first halt alerts at once. The same kind of condition re-alerts as "STILL HALTED (since …)" at most every 6 hours. A different kind of reason while halted (e.g. a state mismatch on top of a drawdown) alerts at once. The halt flag, its first reason and every check are unchanged; only repeat messages are dropped. The throttle is in memory, so a restart sends one fresh alert (conservative).

## D-024 (2026-12-10): Start-of-day equity survives an outage across midnight
- The daily-loss baseline was the first equity reading after 00:00 UTC. If the bot was down across midnight (restart, network) a drop in that gap was baked into the baseline and never seen. Now the baseline is the last equity observed in the hour before midnight, when there is one; otherwise the first reading of the day, as before. A move between that last reading and midnight is counted against the new day: stricter, by design. Readings older than an hour are not used, so a long outage cannot compare against a stale level. Cash flows rescale this reading too (D-022).

## D-025 (2026-12-10): Every halt and clearance is in the track record; "4 clean weeks" means in a row
- Most halts (mismatch, drawdown, daily loss, clock skew, rejections, stale data) were recorded only in the HALT flag file and the phone alert. Clearing a halt means deleting that file, so the book's database kept no trace of it. Now every risk-manager alert (halts and the D-023 reminders) is also written to the book's `events` table as `critical`. When the bot starts and finds a recorded halt whose flag file is gone, it logs "halt cleared by operator".
- Preflight's Phase 3 check counted *all* error/critical events ever: one early error blocked PASS forever, which nobody would respect for long. It now needs 28 consecutive days since the last error, critical event or halt, which is what "≥ 4 weeks clean operation" means.

## D-026 (2026-12-10): A >25% bar must be confirmed by the execution venue before it is traded
- CLAUDE.md §7 flags single-bar moves > 25% for manual review, but the live path never looked: a bad print in the Coinbase hourly data would have become an order. Refusing every such bar outright would block real days (BTC −37% on 2020-03-12; in the Coinbase history: BTC 2 daily bars of 4,161, ETH 10 of 3,858 (mostly 2016–17), SOL 4 of 2,018; 4h bars: 1 each).
- Rule: a new bar with a NaN or non-positive close halts. A new bar more than 25% from the previous close is traded on only if Alpaca's live mid is within 3% of that close. Otherwise the bot halts **before** computing signals, exits included, since bad data makes exit signals bad too. If the quote fetch itself fails, the cycle fails and is retried; nothing is skipped. A confirmed large move is logged as a warning.
- Backtest parity is unaffected: genuine moves are confirmed and trade identically. Only an unconfirmed (bad) bar diverges, and that is the point.

## D-027 (2026-12-10): Each new BTC/ETH bar is cross-checked against Alpaca's own bar
- D-026 only catches bad prints above 25%. A smaller fake print (say +15%) would still trade, and it would sit in the Donchian channels for up to 360 days, blocking entries and moving stops. A quote taken minutes after the close is too timing-sensitive for a tight check, but Alpaca's own 1h bars are not: D-009 measured BTC/ETH daily closes at a median 1.4–1.8 bps apart, p99 < 14 bps, worst day 1.7%.
- Rule: before signals, the close of the new bar's final hour must be within **3%** of Alpaca's 1h bar for the same hour (keyless data API), else halt. Measured on the cached history (Coinbase vs Alpaca hourly, 2021+): at daily closes it never fires (max 1.70% BTC, 1.74% ETH). At 4h closes it would have fired once in ~13,000 BTC bars (3.7%, 2023-02-06 07:00), i.e. about one false halt per 6 years in the shadow 4h book. That is accepted: a halt is fail-safe and the alternative (5%) would let larger bad prints through. If Alpaca has no bar for that hour, or its data API fails, the check is skipped with a warning (D-026 still applies), so a second-source outage cannot stop the bot. SOL is excluded: its Alpaca bars are unreliable (D-009).

## D-028 (2026-12-10): Paper trading started before Phase 1/2 formally close; temporary cloud host
Owner chose to start Phase 3 paper trading now, in parallel with the 7-day spread log and before the
holdout (A4) is opened. Conservative reading: the **4-week Phase 3 clock does not start until Phase 2
passes**; days before that are a shakedown, not part of the clean-weeks count. Paper only, no money at risk.
Host for the first night is the ephemeral cloud container: `scripts/cloud_watchdog.sh` runs hourly
(restarts the runner/logger, gzipped SQLite snapshots pushed to git, so ≤ ~1 h of data at risk). If the
container is rebuilt, `.env` is lost (never committed) and the Alpaca book stops until keys are re-entered;
the sim books continue. Moves to a VPS with `deploy/install.sh` next; the watchdog is then deleted.
Verified on 2026-12-10 (resolves parts of D-006): crypto enabled for the account; minimum order ≈ $1
for BTC/ETH/SOL (not the $10 floor assumed in research/min_order.py's worst case); paper drill round
trip PASS, both legs maker, fee estimate 0.15% of notional in the received asset. Venue fee (CFEE)
records had not posted at drill time, so the fee rate is still not venue-confirmed.
