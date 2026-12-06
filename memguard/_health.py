"""Is the watchdog alive? One source of truth for the heartbeat, the diagnosis and the
restart, used by the daemon (writes the heartbeat), the health check (asks the person
what to do) and the agent hook (tells the person inside Claude Code).

launchd restarts a watchdog that exits, but nothing told the person when it could not
start at all, was unloaded, or hung: the Mac was silently unprotected.
"""
from __future__ import annotations

import os
import shlex
import subprocess
import time
from pathlib import Path
from typing import Optional

LABEL = "com.memguard.memwatch"
HEALTHCHECK_LABEL = "com.memguard.healthcheck"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
ERR_LOG = Path(__file__).resolve().parents[1] / "logs" / "memwatch.err.log"
LOG = ERR_LOG.with_name("memwatch.log")

STATE_DIR = Path(os.environ.get("MEMGUARD_STATE_DIR",
                                os.path.expanduser("~/.cache/memguard")))
HEARTBEAT = STATE_DIR / "heartbeat"
#: Present while the person has switched the watchdog off (turn_off).
OFF = STATE_DIR / "off"

#: The armed watchdog beats every 15 s. Older than this, in time the Mac was awake, means
#: it is not running or not sampling; generous enough that a slow sample under pressure
#: is not "down".
STALE_S = 90.0


def service(label: str = LABEL) -> str:
    return f"gui/{os.getuid()}/{label}"


def _loaded(label: str) -> bool:
    return subprocess.run(["launchctl", "print", service(label)],
                          capture_output=True, timeout=10).returncode == 0


def restart_argvs() -> list[list[str]]:
    """The commands that start the watchdog again from its current launchd state: a
    loaded job is kickstarted; an unloaded one (`launchctl bootout`, a partial
    uninstall) must be bootstrapped from its plist, and so must the health check if it
    was unloaded with it. kickstart alone fails on an unloaded job."""
    if _loaded(LABEL):
        argvs = [["launchctl", "kickstart", "-k", service()]]
    else:
        argvs = [["launchctl", "bootstrap", f"gui/{os.getuid()}", str(PLIST)]]
    if not _loaded(HEALTHCHECK_LABEL):
        argvs.append(["launchctl", "bootstrap", f"gui/{os.getuid()}",
                      str(PLIST.with_name(f"{HEALTHCHECK_LABEL}.plist"))])
    return argvs


def restart_command() -> str:
    """restart_argvs() as one line for a person to run."""
    return " && ".join(shlex.join(argv) for argv in restart_argvs())


def _awake_s() -> float:
    """Seconds this Mac has been awake since it booted. This clock stands still while
    the Mac sleeps, as does time.monotonic(), on which the watchdog paces its beats."""
    return time.clock_gettime(time.CLOCK_UPTIME_RAW)


def _booted_at() -> float:
    """When this Mac booted (CLOCK_MONOTONIC keeps counting through sleep)."""
    return time.time() - time.clock_gettime(time.CLOCK_MONOTONIC)


def beat() -> None:
    """Called by the armed watchdog every memwatch.HEARTBEAT_EVERY_S (15 s). The file
    holds the awake clock at the beat; its mtime is the wall-clock time of the beat."""
    stamp = HEARTBEAT.with_name(f"{HEARTBEAT.name}.{os.getpid()}")
    try:
        stamp.write_text(repr(_awake_s()))
    except FileNotFoundError:
        HEARTBEAT.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(repr(_awake_s()))
    os.replace(stamp, HEARTBEAT)       # a reader never sees a half-written beat
    OFF.unlink(missing_ok=True)        # a beating watchdog is on, however it was started


def last_beat_at() -> Optional[float]:
    """Wall-clock time of the last beat, or None if the watchdog never beat."""
    try:
        return HEARTBEAT.stat().st_mtime
    except FileNotFoundError:
        return None


def heartbeat_age_s() -> Optional[float]:
    """Seconds the Mac has been AWAKE since the last beat, or None if the watchdog
    never beat. Sleep does not count: the watchdog cannot beat while the Mac sleeps,
    and after waking it beats once 15 s of awake time have passed since its last beat,
    so by the wall clock every wake looked like a watchdog that was down."""
    try:
        beat_at = HEARTBEAT.stat().st_mtime
        awake_at_beat = HEARTBEAT.read_text()
    except FileNotFoundError:
        return None
    if beat_at < _booted_at():         # the awake clock restarted at boot
        return _awake_s()
    if not awake_at_beat:
        # DEPRECATED: a watchdog up to 0.4.1 only touched the file. One keeps beating
        # while an upgrade replaces the code around it, until the installer restarts it.
        return time.time() - beat_at
    return _awake_s() - float(awake_at_beat)


def is_off() -> bool:
    """Did the person switch the watchdog off? Off lasts until turn_on() or the next
    login, when launchd starts the watchdog again."""
    return OFF.exists()


def turn_off() -> None:
    """Stop the watchdog because the person asked. It resumes a job it holds suspended
    before it exits. The mark is written once the watchdog is gone (bootout returns
    about a second earlier): a last beat would remove it."""
    subprocess.run(["launchctl", "bootout", service()], capture_output=True, timeout=30)
    deadline = time.monotonic() + 15
    while _loaded(LABEL) and time.monotonic() < deadline:
        time.sleep(0.2)
    OFF.parent.mkdir(parents=True, exist_ok=True)
    OFF.touch()


def turn_on() -> bool:
    """Start the watchdog again after turn_off(); True once it is beating."""
    OFF.unlink(missing_ok=True)
    return restart()


def is_down() -> bool:
    """Is the watchdog not running although it should be? Not when it is off."""
    if is_off():
        return False
    age = heartbeat_age_s()
    return age is None or age > STALE_S


def down_since() -> str:
    """When the last beat was, for messages ("15:10"), or "unknown"."""
    beat_at = last_beat_at()
    return "unknown" if beat_at is None else time.strftime(
        "%H:%M", time.localtime(beat_at))


def last_error() -> Optional[str]:
    """The last line of the watchdog's error log, if it was written after the last
    beat. An older line is from an earlier failure the watchdog survived, not the
    reason it is down now."""
    try:
        written = ERR_LOG.stat().st_mtime
        lines = [l for l in ERR_LOG.read_text(errors="replace").splitlines() if l.strip()]
    except FileNotFoundError:
        return None
    beat_at = last_beat_at()
    if not lines or (beat_at is not None and written < beat_at):
        return None
    return lines[-1].strip()[:160]


def diagnosis() -> str:
    """Why it is down, in one line, from launchd and the watchdog's error log."""
    result = subprocess.run(["launchctl", "print", service()],
                            capture_output=True, text=True, timeout=10)
    if result.returncode != 0:
        return "it is not loaded in launchd (stopped or partly uninstalled)"
    fields = {}
    for line in result.stdout.splitlines():
        key, _, value = line.strip().partition(" = ")
        fields.setdefault(key, value)
    reason = f"launchd state: {fields.get('state', '?')}"
    if fields.get("last exit code"):
        reason += f", last exit code {fields['last exit code']}"
    error = last_error()
    if error:
        reason += f"; last error: {error}"
    return reason


def restart(wait_s: float = 20.0) -> bool:
    """Start the watchdog again; True once it is beating."""
    for argv in restart_argvs():
        subprocess.run(argv, capture_output=True, timeout=30)
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if not is_down() and heartbeat_age_s() < 5:
            return True
        time.sleep(1)
    return False
