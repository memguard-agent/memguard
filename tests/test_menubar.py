"""The menu bar icon's text, and the history of notifications it lists."""
import subprocess
import time

import pytest

from memguard import _health, _history, _release, memwatch, menubar


def _memory(usable_free_gb, total_gb=64.0):
    return memwatch.MemoryReading(usable_free_gb, usable_free_gb, total_gb, 0.0, 50.0, 1)


@pytest.fixture
def free(monkeypatch):
    def set_free(usable_free_gb):
        monkeypatch.setattr(memwatch, "read_memory", lambda: _memory(usable_free_gb))
    set_free(20.0)
    return set_free


class TestHistory:
    def test_nothing_recorded_yet_is_empty(self):
        assert _history.recent(8) == []

    def test_the_newest_notification_comes_first(self):
        _history.record("Memory low", "only 5.7 GB free")
        _history.record("SUSPENDED your job (memory)", "heavy.py pid 77 using 9.0 GB")
        newest, older = _history.recent(8)
        assert (newest.title, older.title) == ("SUSPENDED your job (memory)", "Memory low")
        assert older.message == "only 5.7 GB free" and older.at <= newest.at

    def test_only_the_asked_number_is_returned(self):
        for i in range(5):
            _history.record(f"t{i}", "m")
        assert [r.title for r in _history.recent(2)] == ["t4", "t3"]

    def test_a_long_history_is_cut_back_to_its_newest_records(self, monkeypatch):
        monkeypatch.setattr(_history, "MAX_BYTES", 2000)
        for i in range(100):
            _history.record(f"t{i}", "m" * 50)
        assert _history.HISTORY.stat().st_size <= 2000 + 200
        assert _history.recent(1)[0].title == "t99"

    def test_the_watchdog_records_what_it_does_to_a_job(self, monkeypatch):
        monkeypatch.setattr(memwatch._desktop, "notification", lambda *a: None)
        monkeypatch.setattr(memwatch._inbox, "session_of", lambda pid: None)  # no agent
        memwatch.notify("SUSPENDED your job (memory)", "heavy.py pid 77", pid=77)
        (record,) = _history.recent(8)
        assert (record.title, record.message) == (
            "SUSPENDED your job (memory)", "heavy.py pid 77")

    def test_a_notice_about_the_memory_level_is_no_activity(self, monkeypatch):
        monkeypatch.setattr(memwatch._desktop, "notification", lambda *a: None)
        memwatch.notify("Memory low", "only 5.7 GB free")
        assert _history.recent(8) == []

    def test_a_dry_run_records_nothing(self):
        memwatch.notify("SUSPENDED", "your job", dry_run=True)
        assert _history.recent(8) == []


class TestReadMemory:
    def test_it_is_the_usable_figure_the_watchdog_decides_on(self, monkeypatch):
        monkeypatch.setattr(memwatch, "SWAP_ROOM_GB", 8.0)
        monkeypatch.setattr(memwatch, "system_memory", lambda: (7.0, 24.0, 1.5))
        monkeypatch.setattr(memwatch, "swap_room_gb", lambda: 5.0)
        monkeypatch.setattr(memwatch, "kernel_pressure_level", lambda: 2)
        assert memwatch.read_memory() == memwatch.MemoryReading(4.0, 7.0, 24.0, 1.5, 5.0, 2)


class TestRoom:
    def test_room_is_what_is_free_above_the_level_at_which_a_job_is_paused(self):
        assert menubar.room_gb(memwatch.STOP_FREE_GB + 12.5) == 12.5

    def test_there_is_no_negative_room(self):
        assert menubar.room_gb(memwatch.STOP_FREE_GB - 2.0) == 0.0


class TestSymbol:
    def test_active(self):
        assert menubar.symbol(False, False, 20.0) == ("checkmark.shield", "memguard is active")

    def test_low_memory(self):
        assert menubar.symbol(False, False, memwatch.WARN_FREE_GB - 0.1)[0] == "exclamationmark.shield"

    def test_down_wins_over_memory(self):
        assert menubar.symbol(False, True, 1.0) == ("shield.slash", "memguard is not running")

    def test_off(self):
        assert menubar.symbol(True, False, 20.0) == ("shield.slash", "memguard is off")


class TestRows:
    def test_an_active_watchdog_with_room(self, free):
        free(memwatch.STOP_FREE_GB + 12.4)
        menu = menubar.rows()
        titles = [r.title for r in menu]
        assert (menu[0].title, menu[0].switch_on) == ("memguard is active", True)
        assert [r.switch_on for r in menu[1:]] == [None] * (len(menu) - 1)
        assert "Room for new jobs: 12.4 GB" in titles
        assert titles[titles.index("Recent activity") + 1] == "None"

    def test_the_room_row_shows_the_subtraction_behind_its_number(self, free):
        free(18.4)
        (room,) = [r for r in menubar.rows() if r.title.startswith("Room")]
        assert room.title == f"Room for new jobs: {18.4 - memwatch.STOP_FREE_GB:.1f} GB"
        assert room.subtitle == (f"18.4 GB free, less the {memwatch.STOP_FREE_GB:g} GB "
                                 f"memguard keeps free")
        assert room.tooltip == (
            f"18.4 GB of 64 GB is free. Under {memwatch.STOP_FREE_GB:g} GB free "
            f"memguard pauses the largest job; under {memwatch.WARN_FREE_GB:g} GB it "
            f"notifies you.")

    def test_low_memory_leaves_no_room(self, free):
        free(memwatch.STOP_FREE_GB - 1.0)
        assert "No room for new jobs" in [r.title for r in menubar.rows()]

    def test_a_down_watchdog_is_named_with_its_switch_off(self, free, monkeypatch):
        monkeypatch.setattr(_health, "is_down", lambda: True)
        monkeypatch.setattr(_health, "diagnosis", lambda: "launchd state: not running")
        first = menubar.rows()[0]
        assert first.title == f"memguard is not running (since {_health.down_since()})"
        assert first.tooltip.endswith("Why: launchd state: not running")
        assert first.switch_on is False

    def test_a_watchdog_switched_off_says_so(self, free):
        _health.OFF.touch()
        first = menubar.rows()[0]
        assert (first.title, first.switch_on) == ("memguard is off", False)

    def test_recent_notifications_are_listed_newest_first(self, free):
        _history.record("RESUMED your job", "only 5.7 GB free; largest job: a.py")
        _history.record("SUSPENDED your job (memory)",
                        "heavy.py pid 77 using 9.0 GB; box had 2.9 GB free. It resumes.")
        menu = menubar.rows()
        at = [r.title for r in menu].index("Recent activity")
        newest, older = menu[at + 1], menu[at + 2]
        stamp = time.strftime("%H:%M")
        assert newest.title.endswith("SUSPENDED your job (memory)")
        assert newest.title[:5] in (stamp, time.strftime("%H:%M", time.localtime(time.time() - 60)))
        assert newest.subtitle == "heavy.py pid 77 using 9.0 GB"
        assert newest.tooltip.endswith("It resumes.")
        assert older.subtitle == "only 5.7 GB free"

    def test_an_older_notification_carries_its_date(self):
        yesterday = time.time() - 86400
        assert menubar._when(yesterday, time.time()) == time.strftime(
            "%-d %b %H:%M", time.localtime(yesterday))

    def test_a_long_detail_is_cut(self):
        assert len(menubar._detail("x" * 200)) == menubar.DETAIL_CHARS

    def test_every_action_is_a_method_of_the_menu(self, free):
        assert {r.action for r in menubar.rows("9.9.9") if r.action} == {
            "openLog:", "openDownload:"}

    def test_a_newer_release_is_offered(self, free):
        (offer,) = [r for r in menubar.rows("9.9.9") if r.action == "openDownload:"]
        assert offer.title == "Get memguard 9.9.9"
        assert offer.subtitle == f"installed: {_release.installed()}"

    def test_without_recorded_levels_there_is_no_chart(self, free):
        menu = menubar.rows()
        assert [r.chart for r in menu] == [None] * len(menu)
        assert menu[[r.title for r in menu].index("Free memory in GB, last 10 min") + 1].title \
            == "None recorded yet"

    def test_recorded_levels_are_charted(self, free):
        recorder = _history.LevelRecorder()
        now = time.time()
        recorder.add(9.0, now - 120)
        recorder.add(7.0, now - 60)
        recorder.add(8.0, now)
        (row,) = [r for r in menubar.rows() if r.chart]
        assert len(row.chart.lines) == 1 and len(row.chart.lines[0]) == 2


class TestLevels:
    def test_each_minute_keeps_its_lowest_reading(self):
        recorder = _history.LevelRecorder()
        for at, free_gb in ((600, 8.0), (630, 5.5), (659, 7.0), (660, 9.0), (725, 4.0)):
            recorder.add(free_gb, at)
        assert _history.levels(0) == [_history.Level(600.0, 5.5), _history.Level(660.0, 9.0)]

    def test_only_minutes_from_the_asked_time_on_are_returned(self):
        recorder = _history.LevelRecorder()
        for at in (600, 660, 720, 780):
            recorder.add(8.0, at)
        assert [level.at for level in _history.levels(660)] == [660.0, 720.0]

    def test_the_watchdog_records_the_level_it_decides_on(self, monkeypatch):
        added = []
        monkeypatch.setattr(_history.LevelRecorder, "add",
                            lambda self, free_gb, now=None: added.append(free_gb))
        from tests.test_memwatch_accounting import TestWarnBeforeStop
        TestWarnBeforeStop._drive(monkeypatch, [(9.0, 24.0, 0.0), (8.0, 24.0, 0.0)])
        assert added == [9.0, 8.0]


class TestChart:
    def _levels(self, *minutes_ago_and_gb, now=10_000.0):
        return [_history.Level(now - 60 * ago, gb) for ago, gb in minutes_ago_and_gb]

    def test_the_newest_minute_is_at_the_right_edge_and_time_runs_rightwards(self):
        (line,) = menubar.chart(self._levels((61, 12.0), (60, 12.0), (59, 12.0)),
                                10_000.0).lines
        assert [x for x, _ in line[1:]] == pytest.approx([0.0, menubar.CHART_WIDTH / 60])
        (new,) = menubar.chart(self._levels((0, 12.0)), 10_000.0).lines
        assert new[0][0] == menubar.CHART_WIDTH

    def test_a_short_record_fills_the_width(self):
        drawn = menubar.chart(self._levels((20, 12.0), (19, 12.0)), 10_000.0)
        assert drawn.lines[0][0][0] == 0.0 and drawn.heading == "Free memory in GB, last 20 min"

    def test_a_record_of_a_few_minutes_spans_ten(self):
        drawn = menubar.chart(self._levels((2, 12.0), (1, 12.0)), 10_000.0)
        assert drawn.lines[0][0][0] == pytest.approx(menubar.CHART_WIDTH * 0.8)
        assert drawn.heading == "Free memory in GB, last 10 min"

    def test_an_hour_is_called_an_hour_and_the_red_line_is_named(self):
        drawn = menubar.chart(self._levels((60, 12.0), (59, 12.0)), 10_000.0)
        assert drawn.heading == "Free memory in GB, last hour"
        assert drawn.pause_label == f"jobs are paused under {memwatch.STOP_FREE_GB:g} GB"

    def test_height_is_free_memory_and_the_highest_level_is_the_top_edge(self):
        drawn = menubar.chart(self._levels((1, 12.0), (0, 6.0)), 10_000.0)
        assert drawn.top_gb == 12.0
        assert [y for _, y in drawn.lines[0]] == [menubar.CHART_HEIGHT, menubar.CHART_HEIGHT / 2]
        assert drawn.pause_y == menubar.CHART_HEIGHT * memwatch.STOP_FREE_GB / 12.0

    @pytest.mark.parametrize("highest, numbers", [
        (5.0, ["0", "2", "4", "6"]), (8.1, ["0", "4", "8", "12"]),
        (16.0, ["0", "4", "8", "12", "16"]), (40.0, ["0", "16", "32", "48"])])
    def test_the_scale_has_a_few_round_numbers_up_to_the_top(self, highest, numbers):
        drawn = menubar.chart(self._levels((0, highest)), 10_000.0)
        assert [label for _, label in drawn.ticks] == numbers
        assert [y for y, _ in drawn.ticks] == pytest.approx(
            [menubar.CHART_HEIGHT * int(n) / drawn.top_gb for n in numbers])
        assert drawn.ticks[-1][0] == menubar.CHART_HEIGHT and drawn.top_gb >= highest

    def test_the_pause_level_stays_in_view_when_memory_is_low(self):
        drawn = menubar.chart(self._levels((0, 1.0)), 10_000.0)
        assert drawn.top_gb == memwatch.WARN_FREE_GB and drawn.pause_y < menubar.CHART_HEIGHT

    def test_minutes_without_a_running_watchdog_break_the_line(self):
        drawn = menubar.chart(self._levels((20, 8.0), (19, 8.0), (5, 8.0), (4, 8.0)), 10_000.0)
        assert [len(line) for line in drawn.lines] == [2, 2]


class TestLogView:
    LOG = """[memwatch] watchdog up, written without any time
2026-12-03 13:27:40 [memguard] sample: usable 3.3 GB
2026-12-03 22:37:24 [memguard] Memory low: only 5.7 GB free
----- 2026-12-04 -----
16:28 [memguard] watchdog up [ARMED]
16:33 [memguard] suspended pid 77
"""

    def test_newest_first_under_its_day_each_entry_starting_with_its_time(self):
        assert memwatch.newest_first(self.LOG.splitlines()) == """----- 2026-12-04 -----
16:33 [memguard] suspended pid 77
16:28 [memguard] watchdog up [ARMED]
----- 2026-12-03 -----
22:37 [memguard] Memory low: only 5.7 GB free
13:27 [memguard] sample: usable 3.3 GB
"""

    def test_only_the_newest_entries_are_shown(self, monkeypatch):
        monkeypatch.setattr(memwatch, "LOG_VIEW_ENTRIES", 1)
        assert memwatch.newest_first(self.LOG.splitlines()) == (
            "----- 2026-12-04 -----\n16:33 [memguard] suspended pid 77\n")

    def test_the_view_reads_what_the_watchdog_writes(self, capsys, monkeypatch):
        monkeypatch.setattr(memwatch, "_logged_day", "")
        print(f"{memwatch._stamp()} [memguard] watchdog up")
        day, entry, _ = memwatch.newest_first(capsys.readouterr().out.splitlines()).split("\n")
        assert day == time.strftime("----- %Y-%m-%d -----")
        assert entry == time.strftime("%H:%M") + " [memguard] watchdog up"


class TestRelease:
    @pytest.mark.parametrize("released, newer", [
        ("0.0.1", None), ("999.0.0", "999.0.0"), ("0.10.0", "0.10.0")])
    def test_only_a_higher_version_is_newer(self, released, newer, monkeypatch):
        monkeypatch.setattr(_release, "installed", lambda: "0.9.5")
        assert _release.newer_than_installed(released) == newer

    def test_the_installed_version_is_not_newer(self):
        assert _release.newer_than_installed(_release.installed()) is None

    def test_a_version_is_announced_once(self, tmp_path, monkeypatch):
        monkeypatch.setattr(_release, "NOTIFIED", tmp_path / "state" / "release_notified")
        assert [_release.announce_once(v) for v in ("1.0.0", "1.0.0", "1.1.0", "1.1.0")] \
            == [True, False, True, False]


class TestOnOff:
    @pytest.fixture
    def launchctl(self, monkeypatch):
        """launchctl's calls; the watchdog stays loaded for two checks after bootout."""
        calls = []

        def run(argv, **_k):
            calls.append(argv[:2])
            still_loaded = calls.count(["launchctl", "print"]) <= 2
            return subprocess.CompletedProcess(argv, 0 if still_loaded else 113)
        monkeypatch.setattr(_health.subprocess, "run", run)
        monkeypatch.setattr(_health.time, "sleep", lambda _s: None)
        return calls

    def test_switching_off_stops_the_watchdog_and_is_not_down(self, launchctl):
        _health.turn_off()
        assert launchctl == [["launchctl", "bootout"]] + [["launchctl", "print"]] * 3
        _health.HEARTBEAT.unlink()                    # no beat any more
        assert _health.is_off() and not _health.is_down()

    def test_switching_on_restarts_the_watchdog(self, launchctl, monkeypatch):
        _health.turn_off()
        monkeypatch.setattr(_health, "restart", lambda: True)
        assert _health.turn_on() and not _health.is_off()

    def test_a_beating_watchdog_is_on(self, launchctl):
        """launchd starts the watchdog again at the next login: off must not outlive it."""
        _health.turn_off()
        _health.beat()
        assert not _health.is_off()
