"""Alerts + heartbeat (CLAUDE.md §10).

- Alerts go to ntfy.sh if ALERT_NTFY_TOPIC is set (free phone push), and always to the log.
- Heartbeat: touches state/heartbeat and, if HEARTBEAT_URL is set (e.g. a healthchecks.io
  check with a 15-minute grace period), pings it. The external service alerts you when pings
  STOP, which is the only reliable way to notice a dead bot.
Times are shown in America/Denver for humans; everything else is UTC.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

log = logging.getLogger("alerts")
DENVER = ZoneInfo("America/Denver")
PRIORITY = {"info": "default", "trade": "default", "warning": "high", "critical": "urgent", "error": "high"}


def local_time(ts: datetime | None = None) -> str:
    return (ts or datetime.now(timezone.utc)).astimezone(DENVER).strftime("%Y-%m-%d %H:%M %Z")


class Alerter:
    def __init__(self, book: str, topic: str | None = None, heartbeat_url: str | None = None,
                 heartbeat_file: Path | str = "state/heartbeat"):
        self.book = book
        self.topic = topic if topic is not None else os.environ.get("ALERT_NTFY_TOPIC") or None
        self.heartbeat_url = heartbeat_url if heartbeat_url is not None else os.environ.get("HEARTBEAT_URL") or None
        self.heartbeat_file = Path(heartbeat_file)
        self.sent: list[tuple[str, str]] = []  # kept for tests / inspection
        self._last: dict[str, datetime] = {}
        self.dedupe_window = timedelta(minutes=30)
        self._last_beat: datetime | None = None

    def __call__(self, level: str, message: str, now: datetime | None = None) -> None:
        # Identical warnings/errors within 30 minutes are sent once (a retry loop must not spam
        # the phone). Trades and critical halts always go out.
        now = now or datetime.now(timezone.utc)
        if level in ("warning", "error", "info"):
            last = self._last.get(message)
            if last is not None and now - last < self.dedupe_window:
                log.info("suppressed duplicate alert: %s", message)
                return
            self._last[message] = now
        text = f"[{self.book}] {message} ({local_time(now)})"
        self.sent.append((level, text))
        getattr(log, "error" if level in ("critical", "error") else "info")(text)
        if self.topic:
            try:
                requests.post(f"https://ntfy.sh/{self.topic}", data=text.encode(),
                              headers={"Priority": PRIORITY.get(level, "default"), "Title": f"trend-bot {level}"},
                              timeout=10)
            except requests.RequestException as e:
                log.error("alert delivery failed: %s", e)

    def beat_if_due(self, every: timedelta = timedelta(minutes=5), now: datetime | None = None) -> bool:
        """Heartbeat from inside long waits (a 30-minute passive re-quote loop, bar retries), so
        the external 15-minute check does not report a busy bot as dead. Throttled."""
        now = now or datetime.now(timezone.utc)
        if self._last_beat is not None and now - self._last_beat < every:
            return False
        self.heartbeat(now)
        return True

    def heartbeat(self, now: datetime | None = None) -> None:
        self._last_beat = now or datetime.now(timezone.utc)
        self.heartbeat_file.parent.mkdir(parents=True, exist_ok=True)
        self.heartbeat_file.write_text(datetime.now(timezone.utc).isoformat())
        if self.heartbeat_url:
            try:
                requests.get(self.heartbeat_url, timeout=10)
            except requests.RequestException as e:
                log.error("heartbeat ping failed: %s", e)
