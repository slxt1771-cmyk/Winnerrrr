#!/usr/bin/env bash
# Consistent online copies of every SQLite DB in state/ (sqlite3 .backup is safe while the bot runs).
# Keeps 30 days locally; copy backups/ off the machine too (rsync, rclone, ...).
set -euo pipefail
cd "$(dirname "$0")/.."
dest="backups/$(date -u +%Y%m%d)"
mkdir -p "$dest"
for db in state/*.sqlite; do
  [ -e "$db" ] || continue
  python3 - "$db" "$dest/$(basename "$db")" <<'PY'
import sqlite3, sys
src, dst = sqlite3.connect(sys.argv[1]), sqlite3.connect(sys.argv[2])
src.backup(dst); dst.close(); src.close()
PY
done
find backups -mindepth 1 -maxdepth 1 -type d -mtime +30 -exec rm -rf {} +
echo "backed up to $dest"
