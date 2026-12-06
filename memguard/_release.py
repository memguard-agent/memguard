"""Is a newer memguard released? Asked by the menu bar icon once a day.

The only thing sent is one anonymous request for the public list of releases.
"""
from __future__ import annotations

import importlib.metadata
import json
import urllib.request
from typing import Optional

from memguard import _health

LATEST_URL = "https://api.github.com/repos/memguard-agent/memguard/releases/latest"
#: Where a person downloads the newest disk image.
DOWNLOAD_PAGE = "https://github.com/memguard-agent/memguard/releases/latest"
CHECK_EVERY_S = 24 * 3600.0

#: The newest version the person was already notified about, so each is announced once.
NOTIFIED = _health.STATE_DIR / "release_notified"


def installed() -> str:
    return importlib.metadata.version("memguard")


def latest() -> str:
    """The newest released version ("0.4.1"). Raises OSError when GitHub cannot be
    reached."""
    request = urllib.request.Request(LATEST_URL, headers={"User-Agent": "memguard"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)["tag_name"].lstrip("v")


def _numbers(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def newer_than_installed(released: str) -> Optional[str]:
    """`released` if it is newer than what runs here, else None."""
    return released if _numbers(released) > _numbers(installed()) else None


def announce_once(version: str) -> bool:
    """True the first time `version` is asked about, False afterwards."""
    try:
        if NOTIFIED.read_text() == version:
            return False
    except FileNotFoundError:
        NOTIFIED.parent.mkdir(parents=True, exist_ok=True)
    NOTIFIED.write_text(version)
    return True
