#!/usr/bin/env bash
# Consistent online copies of every SQLite DB in state/ (sqlite3 .backup is safe while the bot runs).
# Book DBs (the track record, small): a dated copy per day, 30 days kept locally.
# spreads.sqlite (research input, ~2 GB/year): ONE rolling gzip copy in backups/rolling/, so
# 30 dated copies (and a never-pruned remote) don't fill the disk.
set -euo pipefail
cd "$(dirname "$0")/.."
dest="backups/$(date -u +%Y%m%d)"
mkdir -p "$dest"
py=".venv/bin/python"; [ -x "$py" ] || py="python3"   # the venv has requests for the alert
failed=0
for db in state/*.sqlite; do
  [ -e "$db" ] || continue
  base=$(basename "$db")
  if [ "$base" = "spreads.sqlite" ]; then
    mkdir -p backups/rolling; target="backups/rolling/$base"; mode=gzip
  else
    target="$dest/$base"; mode=plain
  fi
  if "$py" - "$db" "$target" "$mode" <<'PY'
import gzip, os, shutil, sqlite3, sys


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
if sys.argv[3] == "gzip":   # write .gz atomically, then drop the uncompressed copy
    with open(sys.argv[2], "rb") as fi, gzip.open(sys.argv[2] + ".gz.tmp", "wb") as fo:
        shutil.copyfileobj(fi, fo)
    os.replace(sys.argv[2] + ".gz.tmp", sys.argv[2] + ".gz")
    os.remove(sys.argv[2])
print(f"{sys.argv[1]}: ok" + (f", {n} fills" if n is not None else ""))
PY
  then :; else failed=1; fi   # keep backing up the other DBs, fail at the end
done
if [ "$failed" -ne 0 ]; then echo "backup had failures; old backups NOT pruned" >&2; exit 1; fi
find backups -mindepth 1 -maxdepth 1 -type d -mtime +30 ! -name rolling -exec rm -rf {} +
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
