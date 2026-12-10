"""Load .env for commands run by hand. Under systemd the units' EnvironmentFile= does this; a
manual `python -m bot.runner --once` used to start with no keys at all. Parsing follows what
systemd accepts for simple files, so one .env behaves the same both ways: `KEY=value`,
optional `export ` prefix, matching single/double quotes stripped, `#` comment lines skipped.
Variables already in the environment win (systemd/explicit exports are never overridden)."""
from __future__ import annotations

import os
from pathlib import Path


def parse_env(text: str) -> dict[str, str]:
    out = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
            v = v[1:-1]
        if k:
            out[k] = v
    return out


def load_env(path: Path | str = ".env") -> dict[str, str]:
    p = Path(path)
    if not p.exists():
        return {}
    vals = parse_env(p.read_text())
    for k, v in vals.items():
        os.environ.setdefault(k, v)
    return vals
