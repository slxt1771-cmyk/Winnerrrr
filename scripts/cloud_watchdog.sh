#!/usr/bin/env bash
# TEMPORARY: keeps paper trading alive in the ephemeral cloud container until the VPS exists.
# Run hourly (by a scheduled task). Each run:
#   1. restores state/ from the last snapshot if the container was rebuilt and state/ is gone,
#   2. restarts the bot runner and the spread logger if either is not running,
#   3. snapshots every SQLite DB (consistent online copy, gzipped) into snapshots/ and pushes it,
#      so at most ~1 hour of data can be lost.
# On the VPS use deploy/install.sh (systemd + deploy/backup.sh) instead and delete this script.
set -uo pipefail
cd "$(dirname "$0")/.."
BRANCH=$(git rev-parse --abbrev-ref HEAD)
mkdir -p state logs snapshots

# 1. restore (never overwrite a DB that exists: the live file is always newer than a snapshot)
for gz in snapshots/*.sqlite.gz; do
  [ -e "$gz" ] || continue
  db="state/$(basename "$gz" .gz)"
  if [ ! -e "$db" ]; then gunzip -c "$gz" > "$db" && echo "restored $db from snapshot"; fi
done

# 2. restart what is not running. No .env = no paper keys (it is never committed): the sim
#    books still run, the Alpaca book cannot, so say so loudly.
[ -f .env ] || echo "WARNING: .env missing (container rebuilt?) - paper keys needed again"
pgrep -f "python -m bot.runner" > /dev/null || {
  setsid nohup python -m bot.runner >> logs/runner.log 2>&1 < /dev/null & echo "started runner"; }
pgrep -f "python -m bot.data.spread_logger" > /dev/null || {
  setsid nohup python -m bot.data.spread_logger >> logs/spreads.log 2>&1 < /dev/null & echo "started spread logger"; }

# 3. snapshot + push
for db in state/*.sqlite; do
  [ -e "$db" ] || continue
  python3 - "$db" "snapshots/$(basename "$db")" <<'PY' || echo "snapshot failed: $db"
import gzip, os, shutil, sqlite3, sys
src, tmp = sys.argv[1], sys.argv[2] + ".tmp"
s, d = sqlite3.connect(src, timeout=30), sqlite3.connect(tmp)
s.backup(d)
assert d.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
d.close(); s.close()
with open(tmp, "rb") as f, gzip.GzipFile(sys.argv[2] + ".gz", "wb", mtime=0) as g:
    shutil.copyfileobj(f, g)
os.remove(tmp)
PY
done
git add -f snapshots/*.sqlite.gz 2>/dev/null
if ! git diff --cached --quiet; then
  git commit -q -m "State snapshot $(date -u +%Y-%m-%dT%H:%MZ)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_019PPUMC6wivqpG1vqsH2oW5"
  for i in 1 2 3 4; do git push -q origin "$BRANCH" && break; sleep $((i * 5)); done
fi

# summary for whoever reads the output
pgrep -af "bot.runner|spread_logger" | grep -v pgrep
tail -n 3 logs/runner.log 2>/dev/null
ls state/HALT* 2>/dev/null && echo "HALTED - see logs"
exit 0
