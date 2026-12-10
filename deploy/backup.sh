#!/usr/bin/env bash
# Consistent online copies of every SQLite DB in state/ (sqlite3 .backup is safe while the bot runs).
# Keeps 30 days locally; copy backups/ off the machine too (rsync, rclone, ...).
set -euo pipefail
cd "$(dirname "$0")/.."
dest="backups/$(date -u +%Y%m%d)"
mkdir -p "$dest"
py=".venv/bin/python"; [ -x "$py" ] || py="python3"   # the venv has requests for the alert
failed=0
for db in state/*.sqlite; do
  [ -e "$db" ] || continue
  if "$py" - "$db" "$dest/$(basename "$db")" <<'PY'
import sqlite3, sys


def fail(msg):
    # Exit non-zero BEFORE old backups are pruned below, and tell the phone.
    try:
        from bot.monitor.alerts import Alerter
        Alerter("backup", heartbeat_file="state/heartbeat_backup")("critical", f"backup FAILED: {msg}")
    finally:
        sys.exit(f"backup failed: {msg}")


try:
    src, dst = sqlite3.connect(sys.argv[1]), sqlite3.connect(sys.argv[2])
    src.backup(dst)
    ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
    has_fills = dst.execute("SELECT 1 FROM sqlite_master WHERE name='fills'").fetchone()
    n = dst.execute("SELECT COUNT(*) FROM fills").fetchone()[0] if has_fills else None
    dst.close(); src.close()
except sqlite3.Error as e:
    fail(f"{sys.argv[1]}: {e}")
if ok != "ok":
    fail(f"{sys.argv[1]}: integrity_check {ok}")
print(f"{sys.argv[1]}: ok" + (f", {n} fills" if n is not None else ""))
PY
  then :; else failed=1; fi   # keep backing up the other DBs, fail at the end
done
if [ "$failed" -ne 0 ]; then echo "backup had failures; old backups NOT pruned" >&2; exit 1; fi
find backups -mindepth 1 -maxdepth 1 -type d -mtime +30 -exec rm -rf {} +
echo "backed up to $dest"
# Optional off-machine copy (the trade log is the track record; one disk is not a backup).
# BACKUP_REMOTE = an rsync target: a mounted dir or user@host:path (ssh key for this user).
# Never --delete: the remote keeps every day even after local pruning.
if [ -n "${BACKUP_REMOTE:-}" ]; then
  if rsync -a backups/ "${BACKUP_REMOTE%/}/"; then
    echo "copied to $BACKUP_REMOTE"
  else
    "$py" -c 'from bot.monitor.alerts import Alerter; Alerter("backup", heartbeat_file="state/heartbeat_backup")("critical", "off-machine backup copy FAILED (BACKUP_REMOTE)")' || true
    exit 1
  fi
fi
