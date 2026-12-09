# Crypto Trend Bot — Build Plan (Proof of Concept)

> Intended to be used as the project's CLAUDE.md: rename this file to `CLAUDE.md` in the repo root.
> Read this file fully before writing code. The research behind every decision here is in `RESEARCH.md` in this folder. If something in this plan contradicts current API docs or fee schedules, **stop and flag it** rather than silently working around it.

---

## 1. What we are building

A small-capital, long-only, automated crypto trading bot on **Alpaca**, trading **BTC/USD and ETH/USD spot**. It runs a **volatility-targeted Donchian trend-following ensemble** on **daily bars**, with a **4-hour variant** run side by side on paper as a candidate upgrade.

### Goals
1. Produce an **honest, pre-registered, auditable track record**. It should be good enough that, if the edge holds, it can later become a product (a dashboard, signals or a tool).
2. Measure real costs on Alpaca: fees, spreads by hour and weekday, maker vs taker fill rates.
3. Learn whether the edge exists live. A clean "no" counts as a successful outcome.

### Non-goals (do not build these)
- No leverage, no shorting, no perps, no margin.
- No intraday or high-turnover strategies with real money. Fees kill them at this account size (see RESEARCH.md, fee math).
- No ML, no "adaptive" parameter fitting, no optimizing lookbacks on the full dataset.
- No tax-loss-harvesting logic.
- No offshore venues.

### Owner context
- Solo developer, Python, builds with Claude Code. The owner wants to understand the code, so keep it readable and commented where the logic is non-obvious.
- Live capital at first: **$500–$2,000**.

---

## 2. Pre-registration (do this before any backtest runs)

Create `PREREGISTRATION.md` containing the exact rules in Section 4, cost assumptions, data splits and failure criteria. **Commit it to git before touching price data for evaluation.** Record the commit hash in the file's header after committing. Any later rule change gets a new version number (v1.1, v1.2) and a new commit, and must be logged with a reason. Never silently edit v1.0.

Keep a running count of **every strategy variant tested**, including discarded ones, in `research/variants_log.md`. This number feeds the Deflated Sharpe Ratio.

---

## 3. Phases

Each phase has an exit check. Do not start the next phase until the current one passes.

| Phase | What | Exit check |
|---|---|---|
| **0. Setup** | Repo, env, Alpaca paper keys, config, logging, tests scaffold | `pytest` runs; Alpaca paper account connects; crypto trading is confirmed enabled for the account (Colorado) |
| **1. Data + spread logger** | Historical bars ingest; live quote/spread logger running continuously | ≥ 7 days of spread logs; bar data passes integrity checks |
| **2. Backtest + validation** | vectorbt research on daily + 4h variants with realistic costs, walk-forward, robustness, DSR | Validation report written (`research/validation_report.md`); strategy passes or is rejected per pre-registered criteria |
| **3. Paper trading** | Live engine on Alpaca paper, daily + 4h variants in parallel, full logging, kill switches | ≥ 4 weeks clean operation: no state mismatches, no unhandled errors, alerts working |
| **4. Small live** | Daily variant live with real money (start $500). The 4h variant stays on paper unless it beat daily after real costs | Runs per failure criteria in §4.8 |
| **5. Evaluation** | After 6 months **or** 20 closed trades (whichever is later): evaluate vs pre-registered criteria | Written evaluation report; decide continue / stop / move up to v1.1 |

---

## 4. Strategy spec — v1.0 (pre-register exactly this)

### 4.1 Universe
- Live: `BTC/USD`, `ETH/USD` (Alpaca symbols; verify exact format in alpaca-py).
- Paper-only shadow: `SOL/USD`.

### 4.2 Bars
- **Daily variant:** bar closes at **00:00 UTC**. Build daily bars by aggregating 1h bars to UTC midnight yourself; do not trust a vendor's day boundary without checking.
- **4h variant:** bars close at 00, 04, 08, 12, 16, 20 UTC.
- Signals are computed **only on fully closed bars**. Orders are placed **after** the close. A signal at bar t may only use data ≤ t.

### 4.3 Trend ensemble (the core)
Lookbacks in days: **n ∈ {20, 30, 60, 90, 150, 250, 360}**. (The research paper's 5- and 10-day models are dropped deliberately for fee reasons.)

For the **4h variant**, use the *same lookbacks in days*, converted to bars (n × 6), evaluated on every 4h close. Do **not** introduce new lookback values: that would be a new parameter search.

For each lookback n, per asset, a sub-model is either long or flat:
- **Entry:** if flat and `close == highest close of the last n periods` (including the current bar) → go long.
- **Trailing stop:** while long, `stop = max(previous_stop, donchian_mid)` where `donchian_mid = (highest_close_n + lowest_close_n) / 2`. The stop never moves down. Initialize the stop at entry as the current `donchian_mid`.
- **Exit:** if long and `close <= stop` → go flat.

### 4.4 Sizing (volatility targeting)
- `sigma_90` = 90-day annualized realized volatility of daily close-to-close log returns (use `sqrt(365)` for crypto annualization). For the 4h variant, still use daily-return vol, to keep sizing identical.
- Per sub-model weight when long: `w = min(0.25 / sigma_90, 1.0)` (25% vol target, capped at 100%, no leverage).
- Asset target weight = **average of the 7 sub-model weights** (flat sub-models contribute 0).
- Portfolio: **50/50 risk split** between BTC and ETH → each asset's final target = 0.5 × its asset target weight, as a fraction of total equity.
- Hard caps (risk manager enforces): total crypto exposure ≤ 100% of equity; any single asset ≤ 60% of equity.

### 4.5 Rebalancing
- When any sub-model **changes state** (entry/exit), rebalance that asset to its new target immediately.
- Volatility-driven drift: rebalance only when `|target − current| / target > 0.20` (20% relative threshold). Check once per bar close.
- Skip any order below Alpaca's minimum order size/notional (verify current minimum); log the skip.

### 4.6 Execution
- Default: **limit order at the best bid (buys) / best ask (sells)** to try for maker fills. Re-quote every 2 minutes for up to **30 minutes**, then fall back to a **market (taker) order**.
- If Alpaca supports a post-only flag for crypto, use it. If not, note that in `DECISIONS.md` and use a passive limit price.
- Log for every fill: timestamp, intended price (bar close), order price, fill price, quantity, fee (amount + asset), maker/taker, spread at order time, re-quote count.
- **Alpaca charges crypto fees in the received asset.** Position quantity will be slightly less than ordered on buys. Reconciliation must use Alpaca's reported positions as the source of truth.

### 4.7 Second sleeve (Phase 2 research only — do not trade it in v1.0)
Local-low mean reversion, to backtest *after* the trend ensemble is validated. Log it in variants_log:
- Daily BTC; filter: close > 200-day SMA.
- Entry: close = lowest close of last 10 days.
- Exit: first close above 10-day Donchian midline, OR 10 days held, OR close ≤ entry − 2×ATR(14).
- Sizing: 0.25 / sigma_90, capped at 50% of equity.
- Only worth adding if live/backtest correlation with the trend sleeve < 0.7.

### 4.8 Pre-registered failure criteria (live)
Evaluate at **6 months or 20 closed trades, whichever is later**. **Stop the strategy** if any of:
1. Realized **net** Sharpe < 0.
2. Max drawdown > **1.5×** the backtest's worst drawdown over a window of equal length.
3. Average (fees + slippage + spread) per round trip > **2×** the backtest cost assumption.

Expected behavior, so you don't panic or over-tune: win rate around 40–60%, large winners, long flat periods, many small losses.

---

## 5. Risk controls (hard-coded, not configurable at runtime)

Implement in `risk/manager.py`. Every order passes through it.

- Max total exposure: 100% of equity. Max per asset: 60%.
- **Kill switch, halt all trading and alert** if any of:
  - Equity drawdown from peak > **25%**.
  - Daily loss > **5%** of start-of-day equity.
  - Order-rejection loop: ≥ 3 rejections within 10 minutes.
  - Stale data: no new quote for > 5 minutes, or a missing expected bar.
  - **State mismatch:** bot's internal position differs from Alpaca's reported position by more than fee-rounding tolerance.
- Order sanity: reject any order > 1.1× intended size, or priced > 1% away from mid.
- A halted bot **stays halted** until a human clears a flag file (e.g. `state/HALT` removed) and restarts it. Never auto-resume.
- API keys: from environment / `.env` only, never committed. `.env` must be in `.gitignore`.

---

## 6. Architecture

```
crypto-trend-bot/
├── CLAUDE.md                 # this file
├── RESEARCH.md
├── PREREGISTRATION.md
├── DECISIONS.md              # log of judgment calls + anything that deviated from this plan
├── .env.example              # ALPACA_API_KEY, ALPACA_SECRET_KEY, ALPACA_PAPER=true, ALERT_*
├── pyproject.toml
├── config/
│   └── settings.yaml         # universe, variant, capital, paths (NOT the strategy rules — those live in code + prereg)
├── bot/
│   ├── data/
│   │   ├── historical.py     # bar ingest (Alpaca + long-history source), UTC aggregation, integrity checks
│   │   └── spread_logger.py  # polls best bid/ask every 60s → SQLite
│   ├── strategy/
│   │   ├── donchian.py       # pure functions: sub-model state machine per lookback
│   │   ├── sizing.py         # sigma_90, vol-target weights, ensemble averaging
│   │   └── signals.py        # combines → target weights per asset
│   ├── broker/
│   │   ├── base.py           # abstract Broker interface (so venues can be swapped later)
│   │   └── alpaca.py         # alpaca-py implementation
│   ├── execution/
│   │   └── executor.py       # limit → re-quote → market fallback; fill logging
│   ├── risk/
│   │   └── manager.py        # caps, kill switches, sanity checks, halt flag
│   ├── state/
│   │   └── store.py          # SQLite: positions, sub-model states, stops, equity curve, trade log
│   ├── monitor/
│   │   └── alerts.py         # heartbeat + phone alerts (e.g. ntfy.sh or Telegram bot)
│   └── runner.py             # scheduler: wakes at bar close + buffer, runs pipeline
├── research/
│   ├── backtest.py           # vectorbt: both variants, cost grid, walk-forward
│   ├── robustness.py         # ±20% lookback perturbation, vol target 15–35%, block bootstrap MC
│   ├── dsr.py                # Deflated Sharpe Ratio + PBO
│   ├── variants_log.md
│   └── validation_report.md
├── reports/
│   └── make_report.py        # weekly performance report from the trade log (net of all costs)
└── tests/
```

**Design rules**
- Strategy code = **pure functions** (data in → targets out). There should be no I/O in `strategy/`. Backtest and live share the same strategy functions.
- State is persisted after every step so a crash/restart resumes correctly (sub-model states and trailing stops must survive restarts).
- Live runner wakes at bar close **+ 2 minutes** to let the final bar settle. Fetch and verify that the bar is closed before computing.
- Everything in UTC internally. Convert to America/Denver only for human-facing logs/alerts.

---

## 7. Phase 1 details — data + spread logger

- **Historical data:** Alpaca's crypto bar history may not go back far enough (verify depth). For long backtests (2015+), pull daily BTC/ETH from a free public source (e.g. Coinbase or Kraken public candles via CCXT, or a CSV source). Record the source of every series. **Validate:** overlapping periods between the long-history source and Alpaca should agree closely; log discrepancies.
- **Integrity checks:** no gaps, no duplicate timestamps, monotonic time, no zero/negative prices, flag >25% single-bar moves for manual review.
- **Spread logger** (start this on day 1, runs forever): every 60s, record best bid, best ask, mid and spread in bps for BTC/USD, ETH/USD and SOL/USD. Output a heatmap of median spread by hour-of-day (UTC) × weekday. This decides whether off-hours execution is acceptable and feeds the backtest cost model.

---

## 8. Phase 2 details — backtest + validation

- **Splits:** calibration 2015–2020, walk-forward 2021–2024, **untouched holdout 2025–2026**. Look at the holdout **once**, at the end.
- **Costs:** model Alpaca's tier: maker 0.15% / taker 0.25% per side (**verify on Alpaca's fee page first**) + half the median observed spread from the logger + a slippage buffer. Run the cost grid at **1×, 2× and 3×** that, plus the paper's 10/25/50 bps for comparison.
- **Assume worst case on fills:** assume taker on every fill unless the spread logger and paper-trading fill logs justify a maker-fill-rate assumption.
- **Report for each variant (daily, 4h) × asset × cost level:** CAGR, Sharpe, Sortino, max DD, time in market, trades/yr, win rate, avg win/avg loss, turnover, fee drag % of gross. Compare to buy-and-hold.
- **Robustness:** lookbacks perturbed ±20%; vol target 15/20/25/30/35%; block-bootstrap Monte Carlo (≥ 1,000 runs) → 95th-percentile drawdown. Compare that against the 25% kill switch and flag if it is likely to trip during normal operation.
- **Overfitting stats:** Deflated Sharpe Ratio using the total variant count from `variants_log.md`; PBO if feasible.
- **4h vs daily decision rule (pre-register):** the 4h variant replaces daily **only if** its net Sharpe at 2× costs beats daily's by a meaningful margin in walk-forward AND holdout, and its DSR is still significant. Otherwise daily stays the only live variant.

---

## 9. Testing requirements

Use pytest. These tests are **mandatory**:
1. **No-lookahead test:** for random t, compute signals on data[:t] and on data[:t+k]. Signals at t must be identical. Shift future prices to absurd values and assert nothing at ≤ t changes.
2. **Bar-boundary test:** daily bars aggregate exactly 00:00–24:00 UTC; 4h bars align to 00/04/…/20 UTC.
3. **Stop monotonicity:** trailing stop never decreases while in position.
4. **Sizing:** weights never exceed caps; zero vol / NaN handled safely (go flat, alert).
5. **Backtest/live parity:** feed the same bars through the live pipeline (with a mock broker) and through the backtest → identical target weights.
6. **Risk manager:** each kill-switch condition triggers a halt; halt persists across restart.
7. **Restart recovery:** kill the runner mid-cycle; on restart, state (sub-model states, stops) matches pre-crash.
8. **Reconciliation:** simulated fee-in-asset fills don't trigger false state-mismatch halts.

---

## 10. Deployment & ops

- Run on an always-on machine (homelab box or a small VPS). Use a systemd service or Docker with restart policy.
- Heartbeat: alert if no heartbeat in 15 min. Alert on every trade, every halt, every error.
- Weekly auto-report: equity, trades, net P&L, fees paid, maker %, avg spread paid, drawdown vs kill-switch level.
- Back up the SQLite DB daily. The trade log is the track record, so treat it as precious and append-only.
- **Tax:** every sell is a taxable event. Keep the trade log export-ready for Form 8949 reconciliation against Alpaca's 1099-DA.

---

## 11. Verify before building (flag results in DECISIONS.md)

These facts came from research dated December 2026 and may be wrong or stale:
- [ ] Alpaca crypto fees (expected 0.15% maker / 0.25% taker at < $100K 30-day volume).
- [ ] Alpaca crypto trading is available in Colorado for this account.
- [ ] Alpaca minimum crypto order size/notional, and fractional quantity precision for BTC/ETH/SOL.
- [ ] Whether Alpaca supports post-only / maker-only orders for crypto.
- [ ] How Alpaca's paper environment simulates crypto fills (paper fills may be optimistic; don't treat paper maker fills as real evidence).
- [ ] Alpaca crypto historical bar depth and the timezone of its daily bar boundary.
- [ ] Alpaca's crypto quote/orderbook endpoint for the spread logger, and its rate limits.

---

## 12. How to work with the owner

- Before each phase, give a short plan and wait for a go-ahead. After each phase, give a short summary plus the exit-check result.
- When a decision isn't covered here, pick the more conservative option, log it in `DECISIONS.md`, and mention it.
- **Never change v1.0 strategy rules to make results look better.** If results are bad, report them plainly. Bad results that were pre-registered are worth more than good results that were tuned.
- If you disagree with something in this plan, say so with a reason before building around it.
