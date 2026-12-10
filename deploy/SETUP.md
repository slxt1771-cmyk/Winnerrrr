# Deploying on an always-on machine (homelab / VPS)

**Fast path:** `sudo bash deploy/install.sh <git-clone-url>` does steps 1–3 and 5 below, installs the units, and starts only the spread logger and backups (no keys needed, so the 7-day Phase 1 clock starts at once). Re-running it is safe; it never overwrites `.env` and never starts the trading runner. Then continue from step 4.

Manual steps:

1. `sudo useradd -m trendbot && sudo mkdir -p /opt/Winnerrrr && sudo chown trendbot /opt/Winnerrrr`
2. As trendbot: `git clone <repo> /opt/Winnerrrr && cd /opt/Winnerrrr && git checkout claude/new-session-vlqxkb`
3. `python3 -m venv .venv && .venv/bin/pip install -c constraints.txt -e '.[dev,live]'` (installs the exact versions the validation ran on)
4. In the Alpaca dashboard, reset the **paper** account's balance to about $1,000 (the default $100,000 would make paper orders ~100× the live size and hide small-order problems). `cp .env.example .env`, then fill in the **paper** keys. Optionally add `ALERT_NTFY_TOPIC` (install the ntfy app and subscribe to the same topic), `HEARTBEAT_URL` (a healthchecks.io check with a 15-minute grace period, for the trading runner) and `SPREADS_HEARTBEAT_URL` (a *second, separate* check for the spread logger; never reuse the runner's, or a live logger hides a dead runner).
5. `.venv/bin/python -m pytest -q`: everything must pass.
6. `.venv/bin/python -m scripts.fetch_data`: downloads ~11 years of hourly history (~20 min).
7. `.venv/bin/python -m scripts.check_alpaca`: the Phase 0 exit check. Paste its output into DECISIONS.md. Then `.venv/bin/python -m scripts.paper_drill`: one ~$15 BTC round trip on paper through the real order path (the strategy may not trade for weeks, so this is the only guaranteed exercise of it before Phase 4). Run it with the runner stopped, and preferably before the paper book's first cycle, so its few cents of fees stay out of the paper track record (if run later, record the cost with `bot.cashflow` as a negative flow).
8. Install the services (see the header of `deploy/trendbot-runner.service`). **Start the spread logger first.** The runner can start once you've confirmed the Phase 0 check passed.
9. Weekly: automatic via `trendbot-report.timer` (Monday 14:17 UTC; the daily book report is pushed to your phone if `ALERT_NTFY_TOPIC` is set). Manual: `.venv/bin/python -m reports.make_report --book daily` and `python -m reports.spread_heatmap`.

## Runbook: the bot halted

A halt never clears itself. While halted the bot still lets trend exits (sells) through and blocks every buy (D-001). Start with `.venv/bin/python -m bot.status`, then read `state/<book>.HALT`: its first line is a UTC timestamp followed by which switch fired.

| Reason (after the timestamp) | What it means | What to check before clearing |
|---|---|---|
| `drawdown` | Equity is > 25% below its peak | This is the strategy's own big risk switch. Compare with the weekly report's §4.8 section. Do **not** clear it just to "get back in". Decide deliberately, and log the decision in DECISIONS.md. |
| `daily loss` | Equity is down > 5% since 00:00 UTC | Was it a real market move (check BTC/ETH) or a bad fill? Look at `fills` in the report. |
| `3 order rejections` | 3 rejections in 10 minutes | `events` in the book DB holds the broker's messages. Usual causes: buying power, minimum order size, symbol status, an API key problem. |
| `stale data` | No fresh quote for > 5 minutes at order time | Alpaca data status, network, the machine's clock (`timedatectl`). |
| `missing expected bar` | The expected bar wasn't available after 10 retries | Coinbase API status; whether `data/coinbase_*_1h.csv.gz` is still updating. |
| `unconfirmed large move` | A new bar moved > 25% but Alpaca's price disagrees with it by > 3% (D-026) | Compare the bar in `data/coinbase_*_1h.csv.gz` with Alpaca/Coinbase charts. A bad candle: delete the cache file's last rows (or the file; it re-downloads), then clear. |
| `bar source disagrees` | The new bar's close is > 3% from Alpaca's own bar for the same hour (D-027) | Same as above: compare the Coinbase candle with Alpaca's; fix or delete the bad cache rows, then clear. |
| `clock skew` | The machine's clock is > 30 s off exchange time (D-019) | `timedatectl status`; enable NTP (`sudo timedatectl set-ntp true`). Clear only once the skew is gone. |
| `state mismatch` | The bot's ledger disagrees with Alpaca's positions | **Never clear this blind.** Did you trade manually in the account? Did an order fill after a crash? Compare the Alpaca positions page with `ledger` in `bot.status`. |

To clear: fix the cause, then `rm state/<book>.HALT` (and `state/<book>.HALT.rejections` for a rejection halt), then `sudo systemctl restart trendbot-runner`. Every halt and every clearance belongs in your own notes. They are part of the track record.

## Off-machine backups
`trendbot-backup.timer` makes daily verified copies of the book DBs in `backups/<date>/` (30 days kept locally) and one rolling gzip copy of the spread logger's DB (`backups/rolling/spreads.sqlite.gz`; it grows ~2 GB/year, so it is not kept per day). One disk is not a backup: set `BACKUP_REMOTE` in `.env` to an rsync target (a mounted NAS/USB directory, or `user@host:path` with an ssh key for the `trendbot` user; needs `rsync` installed). The remote copy is never pruned. A failed copy sends a critical alert.

## Copying or restoring a database
State DBs run in SQLite WAL mode: recent writes can sit in `state/<book>.sqlite-wal` until checkpointed. Never copy a `.sqlite` file on its own while the bot runs; use the daily copies in `backups/` (made with SQLite's online backup, which includes the WAL). To restore: stop the service, delete `state/<book>.sqlite`, `-wal` and `-shm`, copy the backup in as `state/<book>.sqlite`, start.

## Deposits and withdrawals
Record every transfer, or the bot and the reports treat it as profit or loss (D-022):
`.venv/bin/python -m bot.cashflow --book daily --amount 500 --note "top-up"` (negative for a withdrawal), **after** it shows in the Alpaca account. An unrecorded withdrawal can trigger a `drawdown`/`daily loss` halt: record it, then clear the halt. Keep the bot's account for the bot only: a manual trade causes a `state mismatch` halt.

## Running a cycle by hand
Only one runner can use a state directory at a time (`state/runner.lock`). While the service is running, `python -m bot.runner --once` will refuse to start; that is deliberate, so two processes can never trade the same signal. Stop the service first (`sudo systemctl stop trendbot-runner`), or use `--dry-run`, which runs on simulated brokers in `state/dryrun/` and is safe alongside the service.
