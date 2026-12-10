# Deploying on an always-on machine (homelab / VPS)

1. `sudo useradd -m trendbot && sudo mkdir -p /opt/Winnerrrr && sudo chown trendbot /opt/Winnerrrr`
2. As trendbot: `git clone <repo> /opt/Winnerrrr && cd /opt/Winnerrrr && git checkout claude/new-session-vlqxkb`
3. `python3 -m venv .venv && .venv/bin/pip install -e '.[dev,live]'`
4. `cp .env.example .env`, then fill in the **paper** keys. Optionally add `ALERT_NTFY_TOPIC` (install the ntfy app and subscribe to the same topic) and `HEARTBEAT_URL` (a healthchecks.io check with a 15-minute grace period).
5. `.venv/bin/python -m pytest -q`: everything must pass.
6. `.venv/bin/python -m scripts.fetch_data`: downloads ~11 years of hourly history (~20 min).
7. `.venv/bin/python -m scripts.check_alpaca`: the Phase 0 exit check. Paste its output into DECISIONS.md.
8. Install the services (see the header of `deploy/trendbot-runner.service`). **Start the spread logger first.** The runner can start once you've confirmed the Phase 0 check passed.
9. Weekly: automatic via `trendbot-report.timer` (Monday 14:17 UTC; the daily book report is pushed to your phone if `ALERT_NTFY_TOPIC` is set). Manual: `.venv/bin/python -m reports.make_report --book daily` and `python -m reports.spread_heatmap`.

To clear a halt: read `state/<book>.HALT`, fix the cause, `rm state/<book>.HALT`, then `sudo systemctl restart trendbot-runner`.
