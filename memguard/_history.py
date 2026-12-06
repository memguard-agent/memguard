"""What the menu bar icon shows of the past: what the watchdog did to jobs (warned,
suspended, resumed, killed) and how much memory was free, minute by minute.

One source of truth for the locations and formats, used by the writer (the armed
watchdog) and the reader (memguard.menubar). The watchdog's log is for a post-mortem
and holds one line per sample in the alarm zone; these files hold only what the menu
shows.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from memguard import _health

HISTORY = _health.STATE_DIR / "history.jsonl"
LEVELS = _health.STATE_DIR / "levels.jsonl"

#: Past this size a file is cut back to the newer half of its records. For LEVELS, one
#: record a minute, that always keeps more than a day.
MAX_BYTES = 256 * 1024


@dataclass(frozen=True)
class Record:
    at: float           # wall-clock time of the notification
    title: str
    message: str


@dataclass(frozen=True)
class Level:
    at: float           # wall-clock start of the minute
    free_gb: float      # lowest usable free memory in that minute


def _append(path: Path, record: dict) -> None:
    """Add one record. Called by the armed watchdog only (one writer)."""
    line = json.dumps(record) + "\n"
    try:
        handle = open(path, "a", encoding="utf-8")
    except FileNotFoundError:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(path, "a", encoding="utf-8")
    with handle:
        handle.write(line)
    if path.stat().st_size > MAX_BYTES:
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        trimmed = path.with_name(f"{path.name}.{os.getpid()}")
        trimmed.write_text("".join(lines[len(lines) // 2:]), encoding="utf-8")
        os.replace(trimmed, path)      # a reader never sees a half-written file


def _read(path: Path) -> list[dict]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    return [json.loads(line) for line in lines]


def record(title: str, message: str) -> None:
    """Keep one notification about a job."""
    _append(HISTORY, {"at": time.time(), "title": title, "message": message})


def recent(count: int) -> list[Record]:
    """The newest `count` records, newest first; empty if nothing was recorded yet."""
    return [Record(**fields) for fields in reversed(_read(HISTORY)[-count:])]


class LevelRecorder:
    """Keeps the lowest free memory of each minute, from the watchdog's readings."""

    def __init__(self) -> None:
        self._minute: Optional[int] = None
        self._low = 0.0

    def add(self, free_gb: float, now: Optional[float] = None) -> None:
        minute = int((time.time() if now is None else now) // 60)
        if minute == self._minute:
            self._low = min(self._low, free_gb)
            return
        if self._minute is not None:
            _append(LEVELS, {"at": self._minute * 60.0, "free_gb": round(self._low, 2)})
        self._minute, self._low = minute, free_gb


def levels(since: float) -> list[Level]:
    """The recorded minutes from `since` on, oldest first."""
    return [Level(**fields) for fields in _read(LEVELS) if fields["at"] >= since]
