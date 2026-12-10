# crypto-trend-bot

Pre-registered, long-only, vol-targeted Donchian trend ensemble on BTC/ETH (Alpaca spot).
Plan: `CLAUDE.md`. Evidence: `RESEARCH.md`. Frozen rules: `PREREGISTRATION.md`. Judgment calls: `DECISIONS.md`.

## Run the research pipeline
```bash
pip install -c constraints.txt -e '.[dev]'   # exact validated versions
python -m pytest -q                       # mandatory tests
python -m scripts.fetch_data              # download/extend hourly history -> data/, integrity report
python -m research.backtest               # pre-holdout backtest (2025+ data is never loaded)
python -m research.robustness             # grid, PBO, bootstrap drawdowns, kill-switch stats
python -m research.backtest --open-holdout  # ONCE, after pre-holdout results are recorded
```
Outputs go to `research/output/`.

## Paper trading (Phase 3)
```bash
python -m bot.runner --dry-run --once     # whole pipeline on live data, simulated brokers, no keys
python -m scripts.check_alpaca            # Phase 0 exit check (needs paper keys in .env)
python -m scripts.paper_drill             # one ~$15 paper round trip through the real order path (runner stopped)
python -m bot.runner                      # paper books from config/settings.yaml, forever
python -m bot.data.spread_logger          # run continuously (7+ days needed)
python -m reports.make_report --book daily
python -m reports.evaluate --book daily      # Phase 5: mechanical CONTINUE/STOP per prereg §8 (no verdict before 6 months AND 20 trades)
python -m reports.tax_export --book daily --year 2027   # Form 8949-style FIFO lots, to reconcile against the 1099-DA
python -m reports.spread_heatmap
python -m bot.status                      # one-screen status of every book
python -m scripts.preflight               # what still blocks the next phase (PASS / TODO / FAIL)
python -m bot.cashflow --book daily --amount 500   # record a deposit (negative = withdrawal), D-022
sudo bash deploy/install.sh <clone-url>   # always-on box: install + start the spread logger (no keys needed)
```
Deployment on an always-on machine: `deploy/SETUP.md`. A halt writes `state/<book>.HALT`; read it, fix the cause, delete it, then restart.

## How one day works (code map)

At 00:02 UTC (bar close + 2 minutes), `bot/runner.py::run_cycle` runs these steps for each book:

| Step | What happens | Where |
|---|---|---|
| 1 | Settle any order a crash left behind (booked only once its status is final) | `bot/execution/executor.py::recover_unresolved_orders` |
| 2 | Download new hourly candles, build UTC daily/4h bars, check the expected bar exists | `bot/data/live.py`, `bot/data/historical.py` |
| 3 | Compare our ledger with Alpaca's positions (fee-in-coin tolerance); halt on mismatch | `bot/risk/manager.py::check_reconciliation` |
| 4 | Drawdown and daily-loss kill switches (owner deposits/withdrawals rescale the baselines, D-022) | `bot/runner.py::equity_checks`, `apply_cashflows` |
| 5 | 7 Donchian sub-models per asset → vol-targeted weights → portfolio targets (pure functions, the same ones the backtest uses) | `bot/strategy/donchian.py`, `sizing.py`, `signals.py` |
| 6 | Trade only on a sub-model state change or > 20% drift; every order passes the risk manager | `bot/strategy/rebalance.py`, `bot/risk/manager.py::approve_order` |
| 7 | Passive limit order, re-quoted every 2 min for 30 min, then a market order; every fill logged | `bot/execution/executor.py::Executor.rebalance` |
| 8 | Save state, equity and heartbeat; alert on trades, halts and errors (halts also logged to the book DB, D-025) | `bot/state/store.py`, `bot/monitor/alerts.py` |

Between cycles, a watchdog re-checks the equity kill switches every 10 minutes; long waits inside a cycle keep the heartbeat alive. Around it: `bot/cashflow.py` (record transfers), `bot/envfile.py` (.env for manual runs), `reports/make_report.py` (weekly, flow-neutral), `reports/evaluate.py` (the Phase 5 verdict). Nothing in this path uses AI or adapts its parameters: the same bars always give the same orders.
