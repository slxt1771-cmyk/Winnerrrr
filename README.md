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
