# crypto-trend-bot

Pre-registered, long-only, vol-targeted Donchian trend ensemble on BTC/ETH (Alpaca spot).
Plan: `CLAUDE.md`. Evidence: `RESEARCH.md`. Frozen rules: `PREREGISTRATION.md`. Judgment calls: `DECISIONS.md`.

## Run the research pipeline
```bash
pip install -e '.[dev]'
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
python -m bot.runner                      # paper books from config/settings.yaml, forever
python -m bot.data.spread_logger          # run continuously (7+ days needed)
python -m reports.make_report --book daily
python -m reports.tax_export --book daily --year 2027   # Form 8949-style FIFO lots, to reconcile against the 1099-DA
python -m reports.spread_heatmap
python -m bot.status                      # one-screen status of every book
python -m scripts.preflight               # what still blocks the next phase (PASS / TODO / FAIL)
```
Deployment on an always-on machine: `deploy/SETUP.md`. A halt writes `state/<book>.HALT`; read it, fix the cause, delete it, then restart.
