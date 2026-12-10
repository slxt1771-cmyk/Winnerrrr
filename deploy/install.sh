#!/usr/bin/env bash
# One-shot setup for an always-on Linux box (systemd). Safe to re-run.
#   sudo bash deploy/install.sh <git-clone-url>
# Does SETUP.md steps 1-3 and 5, installs the units, and starts ONLY the spread logger and the
# backup timer. The spread logger needs no Alpaca keys, so the 7-day Phase 1 clock starts now.
# It does NOT start the trading runner: that waits for .env paper keys + scripts.check_alpaca.
set -euo pipefail
REPO_URL="${1:?usage: sudo bash deploy/install.sh <git-clone-url>}"
BRANCH="claude/new-session-vlqxkb"
DIR=/opt/Winnerrrr
[ "$(id -u)" -eq 0 ] || { echo "run with sudo"; exit 1; }
command -v python3 >/dev/null || { echo "python3 (3.12+) is required"; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' || { echo "python 3.12+ required"; exit 1; }
python3 -m venv --help >/dev/null 2>&1 || { echo "install python3-venv first (apt install python3-venv)"; exit 1; }

id trendbot >/dev/null 2>&1 || useradd -m trendbot
mkdir -p "$DIR" && chown trendbot "$DIR"
as_bot() { sudo -u trendbot -H bash -c "cd $DIR && $1"; }

if [ ! -d "$DIR/.git" ]; then
  sudo -u trendbot -H git clone "$REPO_URL" "$DIR"
fi
# Files the bot rewrites (data/MANIFEST.json after fetch_data, research outputs) would make the
# pull fail with a cryptic git error; say which ones instead and stop.
dirty=$(as_bot "git status --porcelain --untracked-files=no")
if [ -n "$dirty" ]; then
  echo "Local changes to tracked files block the update:"; echo "$dirty"
  echo "Keep a copy if you need them, then: sudo -u trendbot git -C $DIR stash (or checkout -- <file>)"
  exit 1
fi
as_bot "git fetch origin $BRANCH && git checkout $BRANCH && git pull --ff-only origin $BRANCH"
as_bot "[ -d .venv ] || python3 -m venv .venv"
as_bot ".venv/bin/pip install -q -c constraints.txt -e '.[dev,live]'"
as_bot ".venv/bin/python -m pytest -q"          # set -e: stops here if anything fails
as_bot "[ -f .env ] || (cp .env.example .env && chmod 600 .env)"

cp "$DIR"/deploy/*.service "$DIR"/deploy/*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now trendbot-spreads trendbot-backup.timer

echo
echo "Spread logger running: systemctl status trendbot-spreads"
echo "Next (see deploy/SETUP.md):"
echo "  1. edit $DIR/.env with Alpaca PAPER keys (+ ALERT_NTFY_TOPIC, HEARTBEAT_URL)"
echo "  2. cd $DIR && sudo -u trendbot .venv/bin/python -m scripts.fetch_data      (~20 min)"
echo "  3. cd $DIR && sudo -u trendbot .venv/bin/python -m scripts.check_alpaca    (Phase 0 exit check)"
echo "  4. only then: sudo systemctl enable --now trendbot-runner trendbot-report.timer"
echo "Progress at any time: cd $DIR && sudo -u trendbot .venv/bin/python -m scripts.preflight"
