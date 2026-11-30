"""The watchdog being down must never be silent: the person is asked what to do."""
from __future__ import annotations

import io
import json
import os
import sys
import time

import pytest

from memguard import _desktop, _health, _inbox, agent_hook, health_check

SESSION = "health-test-session"


def _stop_beating(awake_s=_health.STALE_S + 60, asleep_s=0.0):
    """The last beat was awake_s of awake time ago; the Mac also slept asleep_s since."""
    _health.HEARTBEAT.write_text(repr(_health._awake_s() - awake_s))
    at = time.time() - awake_s - asleep_s
    os.utime(_health.HEARTBEAT, (at, at))


@pytest.fixture(autouse=True)
def _tmp_inbox(tmp_path, monkeypatch):
    monkeypatch.setattr(_inbox, "INBOX_DIR", tmp_path / "inbox")
    monkeypatch.setattr(_health, "diagnosis", lambda: "launchd state: not running")


class TestHeartbeat:
    def test_a_beating_watchdog_is_up(self):
        assert not _health.is_down()

    def test_a_stale_heartbeat_is_down(self):
        _stop_beating()
        assert _health.is_down()

    def test_a_watchdog_that_never_beat_is_down(self):
        _health.HEARTBEAT.unlink()
        assert _health.is_down()

    def test_a_mac_that_slept_since_the_last_beat_is_not_down(self):
        """2026-11-30: opening the lid showed "memguard is not running". The watchdog
        cannot beat while the Mac sleeps, and after waking it beats only once 15 s of
        awake time have passed since its last beat."""
        _stop_beating(awake_s=10, asleep_s=8 * 3600)
        assert not _health.is_down()
        assert _health.down_since() == time.strftime(
            "%H:%M", time.localtime(_health.HEARTBEAT.stat().st_mtime))

    def test_a_watchdog_down_before_the_mac_slept_is_still_down(self):
        _stop_beating(asleep_s=8 * 3600)
        assert _health.is_down()

    def test_a_beat_from_before_the_last_boot_counts_the_time_since_boot(self, monkeypatch):
        """The awake clock restarts at boot: a stamp from the previous boot says nothing."""
        _stop_beating(awake_s=-5000, asleep_s=6000)       # stamp ahead of this boot's clock
        monkeypatch.setattr(_health, "_booted_at", lambda: time.time() - 600)
        monkeypatch.setattr(_health, "_awake_s", lambda: 30.0)
        assert not _health.is_down()                       # booted 30 awake seconds ago
        monkeypatch.setattr(_health, "_awake_s", lambda: 300.0)
        assert _health.is_down()

    def test_a_beat_without_an_awake_stamp_is_aged_by_the_wall_clock(self):
        """Watchdogs up to 0.4.1 only touched the file; one keeps running, and beating,
        while an upgrade replaces the code around it."""
        _health.HEARTBEAT.write_text("")
        assert not _health.is_down()
        old = time.time() - _health.STALE_S - 60
        os.utime(_health.HEARTBEAT, (old, old))
        assert _health.is_down()


class TestLastError:
    @pytest.fixture
    def err_log(self, tmp_path, monkeypatch):
        log = tmp_path / "memwatch.err.log"
        log.write_text("sample failed: OSError(28, 'No space left on device')\n")
        monkeypatch.setattr(_health, "ERR_LOG", log)
        return log

    def test_an_error_written_after_the_last_beat_is_quoted(self, err_log):
        _stop_beating()
        assert "No space left" in _health.last_error()

    def test_an_error_older_than_the_last_beat_is_not_the_reason(self, err_log):
        """2026-11-25: the watchdog had suspended itself, and the dialog blamed a
        "No space left on device" line that was eleven days old."""
        old = time.time() - 11 * 86400
        os.utime(err_log, (old, old))
        _stop_beating()
        assert _health.last_error() is None

    def test_a_watchdog_that_never_beat_quotes_its_error(self, err_log):
        _health.HEARTBEAT.unlink()
        assert "No space left" in _health.last_error()


class TestDesktop:
    @pytest.mark.parametrize("text", ["Memory low", 'say "hi"', "it's \\ odd"])
    def test_applescript_strings_are_valid(self, text):
        """Python repr() gave 'single quotes': every notification was a syntax error."""
        import subprocess
        script = f"return {_desktop.applescript_str(text)}"
        out = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
        assert out.returncode == 0, out.stderr
        assert out.stdout.rstrip("\n") == text


class TestHealthCheckDialog:
    @pytest.fixture
    def down(self, monkeypatch):
        _stop_beating()
        asked, done = [], []
        monkeypatch.setattr(health_check, "_show_log", lambda: done.append("log"))
        monkeypatch.setattr(_desktop, "notification", lambda t, m: done.append("notified"))
        def answer(*choices):
            replies = iter(choices)
            monkeypatch.setattr(_desktop, "dialog",
                                lambda text, buttons, timeout_s=600:
                                    (asked.append((text, buttons)), next(replies))[1])
        return asked, done, answer

    def test_nothing_happens_while_the_watchdog_beats(self, monkeypatch):
        monkeypatch.setattr(_desktop, "dialog", lambda *a, **k: pytest.fail("asked"))
        assert health_check.main() == 0

    def test_nothing_is_asked_when_the_mac_wakes_from_sleep(self, monkeypatch):
        _stop_beating(awake_s=10, asleep_s=8 * 3600)
        monkeypatch.setattr(_desktop, "dialog", lambda *a, **k: pytest.fail("asked"))
        monkeypatch.setattr(health_check.time, "sleep", lambda _s: pytest.fail("waited"))
        assert health_check.main() == 0

    def test_the_person_is_offered_restart_log_and_later(self, down, monkeypatch):
        asked, done, answer = down
        answer(health_check.RESTART)
        monkeypatch.setattr(_health, "restart", lambda: True)
        health_check.main()
        text, buttons = asked[0]
        assert "not running" in text and "launchd state" in text
        assert buttons == (health_check.LATER, health_check.SHOW_LOG, health_check.RESTART)
        assert done == ["notified"]

    def test_a_failed_restart_asks_again_with_what_is_left(self, down, monkeypatch):
        asked, done, answer = down
        answer(health_check.RESTART, health_check.SHOW_LOG)
        monkeypatch.setattr(_health, "restart", lambda: False)
        health_check.main()
        assert "did not help" in asked[1][0]
        assert done == ["log"]

    def test_remind_later_is_quiet_for_an_hour(self, down, monkeypatch):
        asked, _, answer = down
        answer(health_check.LATER)
        health_check.main()
        monkeypatch.setattr(_desktop, "dialog", lambda *a, **k: pytest.fail("asked again"))
        health_check.main()
        assert float(health_check.SNOOZE.read_text()) - time.time() > 3500


class TestHookDownNotice:
    def _run(self, monkeypatch):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
            {"session_id": SESSION, "hook_event_name": "PostToolUse"})))
        out = io.StringIO()
        monkeypatch.setattr(sys, "stdout", out)
        agent_hook.main()
        return out.getvalue()

    def test_silent_while_up(self, monkeypatch):
        assert self._run(monkeypatch) == ""

    def test_silent_when_the_mac_wakes_from_sleep(self, monkeypatch):
        _stop_beating(awake_s=10, asleep_s=8 * 3600)
        assert self._run(monkeypatch) == ""

    def test_down_tells_person_and_agent_with_options_once(self, monkeypatch):
        _stop_beating()
        payload = json.loads(self._run(monkeypatch))
        assert "NOT running" in payload["systemMessage"]
        assert _health.restart_command() in payload["systemMessage"]
        assert "offer to restart" in payload["hookSpecificOutput"]["additionalContext"]
        assert self._run(monkeypatch) == "", "not again within DOWN_NOTICE_EVERY_S"


class TestRestartCommand:
    """The offered command must work from the state launchd is actually in: after
    `launchctl bootout`, kickstart fails ("Could not find service")."""

    def _with_loaded(self, monkeypatch, loaded: set[str]):
        monkeypatch.setattr(_health, "_loaded", lambda label: label in loaded)

    def test_a_loaded_watchdog_is_kickstarted(self, monkeypatch):
        self._with_loaded(monkeypatch, {_health.LABEL, _health.HEALTHCHECK_LABEL})
        assert _health.restart_command() == f"launchctl kickstart -k {_health.service()}"

    def test_unloaded_jobs_are_bootstrapped_from_their_plists(self, monkeypatch):
        self._with_loaded(monkeypatch, set())
        command = _health.restart_command()
        assert "kickstart" not in command
        assert f"bootstrap gui/{os.getuid()} {_health.PLIST}" in command
        assert f"{_health.HEALTHCHECK_LABEL}.plist" in command

    def test_restart_runs_the_same_commands_it_offers(self, monkeypatch):
        self._with_loaded(monkeypatch, set())
        ran = []
        monkeypatch.setattr(_health.subprocess, "run",
                            lambda argv, **k: ran.append(argv))
        monkeypatch.setattr(_health, "is_down", lambda: True)
        assert _health.restart(wait_s=0) is False
        assert ran == _health.restart_argvs()
