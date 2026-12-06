"""Menu bar icon, run by launchd (com.memguard.menubar): shows that the watchdog is
running, how much memory new jobs can still use, how free memory developed, what the
watchdog did to jobs recently, and whether a newer memguard is released.

    uv run --no-sync python -m memguard.menubar

Everything shown is read from the watchdog's own sources: its heartbeat
(memguard._health), its memory reading and thresholds (memguard.memwatch) and what it
recorded (memguard._history). AppKit is imported only in run(), so the content of the
menu is testable without a display.
"""
from __future__ import annotations

import math
import re
import sys
import threading
import time
from dataclasses import dataclass
from typing import Optional

from memguard import _desktop, _health, _history, _release, memwatch

#: How often the icon is brought up to date. The menu is rebuilt each time it opens.
REFRESH_S = 5.0
#: Notifications about jobs listed under "Recent activity".
RECENT_RECORDS = 8
#: The chart of free memory: the longest and shortest time it covers (it covers what
#: is recorded, so that a watchdog started minutes ago still fills the width) and its
#: size in points.
CHART_SPAN_S = 3600.0
CHART_MIN_SPAN_S = 600.0
CHART_WIDTH, CHART_HEIGHT = 230.0, 88.0
#: Room left of the plot for the numbers of the scale, and around it.
CHART_SCALE_WIDTH = 18.0
CHART_INSET = 6.0
#: At most this many steps on the scale of free memory above 0.
CHART_STEPS = 4
#: Minutes further apart than this are not joined by a line (the watchdog was not
#: running in between).
CHART_GAP_S = 150.0
#: What "Open log" shows: the watchdog's log, newest entry first. Written anew each
#: time; the log itself is _health.LOG.
LOG_VIEW = _health.STATE_DIR / "memguard recent.log"
#: Longest detail line under a notification's title; the tooltip holds the full text.
DETAIL_CHARS = 70


@dataclass(frozen=True)
class Row:
    """One line of the menu. `action` names a method of the menu's target; a row
    without one only informs."""
    title: str
    subtitle: str = ""
    action: str = ""
    tooltip: str = ""
    is_heading: bool = False
    #: The row carries an on/off switch in this position; None for no switch.
    switch_on: Optional[bool] = None
    #: The row is this chart instead of text.
    chart: Optional["Chart"] = None


@dataclass(frozen=True)
class Chart:
    """Free memory in GB over time, in points within CHART_WIDTH x CHART_HEIGHT, y
    upwards."""
    lines: tuple[tuple[tuple[float, float], ...], ...]   # one polyline per unbroken run
    pause_y: float                                       # height of memwatch.STOP_FREE_GB
    top_gb: float                                        # free memory at the top edge
    span_s: float                                        # time from left to right edge
    ticks: tuple[tuple[float, str], ...]                 # scale: (height, GB written)

    @property
    def heading(self) -> str:
        if self.span_s >= CHART_SPAN_S:
            return "Free memory in GB, last hour"
        return f"Free memory in GB, last {self.span_s / 60:.0f} min"

    @property
    def pause_label(self) -> str:
        return f"jobs are paused under {memwatch.STOP_FREE_GB:g} GB"


SEPARATOR = Row("")


def room_gb(usable_free_gb: float) -> float:
    """Memory new jobs can use and still run: what is free above the level under which
    the watchdog pauses the largest job (memwatch.STOP_FREE_GB)."""
    return max(0.0, usable_free_gb - memwatch.STOP_FREE_GB)


def symbol(is_off: bool, is_down: bool, usable_free_gb: float) -> tuple[str, str]:
    """(SF Symbol name, what it means) for the menu bar."""
    if is_off:
        return "shield.slash", "memguard is off"
    if is_down:
        return "shield.slash", "memguard is not running"
    if usable_free_gb < memwatch.WARN_FREE_GB:
        return "exclamationmark.shield", "memguard is active: memory is low"
    return "checkmark.shield", "memguard is active"


def _when(at: float, now: float) -> str:
    then = time.localtime(at)
    if then[:3] == time.localtime(now)[:3]:
        return time.strftime("%H:%M", then)
    return time.strftime("%-d %b %H:%M", then)


def _detail(message: str) -> str:
    first = re.split(r"; |\. ", message, maxsplit=1)[0]
    return first if len(first) <= DETAIL_CHARS else first[:DETAIL_CHARS - 1] + "…"


def chart(levels: list[_history.Level], now: float) -> Chart:
    """The recorded minutes as lines, `now` at the right edge and the oldest minute
    (at most CHART_SPAN_S ago, at least CHART_MIN_SPAN_S) at the left. The scale runs
    from 0 in at most CHART_STEPS round steps to the highest level shown, at least
    memwatch.WARN_FREE_GB so that the pause level stays in view."""
    highest = max([memwatch.WARN_FREE_GB] + [level.free_gb for level in levels])
    step = 1
    while highest > CHART_STEPS * step:
        step *= 2
    top_gb = float(step * math.ceil(highest / step))
    span_s = min(CHART_SPAN_S, max([CHART_MIN_SPAN_S] + [now - level.at for level in levels]))
    lines: list[list[tuple[float, float]]] = []
    previous_at = None
    for level in levels:
        if previous_at is None or level.at - previous_at > CHART_GAP_S:
            lines.append([])
        previous_at = level.at
        lines[-1].append((CHART_WIDTH * (1 - (now - level.at) / span_s),
                          CHART_HEIGHT * max(0.0, level.free_gb) / top_gb))
    return Chart(tuple(tuple(line) for line in lines),
                 CHART_HEIGHT * memwatch.STOP_FREE_GB / top_gb, top_gb, span_s,
                 tuple((CHART_HEIGHT * gb / top_gb, str(gb))
                       for gb in range(0, int(top_gb) + 1, step)))


def rows(update: Optional[str] = None) -> list[Row]:
    """The menu, top to bottom. `update` is a newer released version, if there is one."""
    now = time.time()
    memory = memwatch.read_memory()
    room = room_gb(memory.usable_free_gb)

    unprotected = "This Mac is not protected against running out of memory."
    if _health.is_off():
        status = Row("memguard is off", tooltip=unprotected, switch_on=False)
    elif _health.is_down():
        status = Row(f"memguard is not running (since {_health.down_since()})",
                     tooltip=f"{unprotected} Why: {_health.diagnosis()}", switch_on=False)
    else:
        status = Row("memguard is active", switch_on=True)
    menu = [
        status,
        SEPARATOR,
        Row(f"Room for new jobs: {room:.1f} GB" if room > 0 else "No room for new jobs",
            f"{memory.usable_free_gb:.1f} GB free, less the "
            f"{memwatch.STOP_FREE_GB:g} GB memguard keeps free",
            tooltip=f"{memory.usable_free_gb:.1f} GB of {memory.total_gb:.0f} GB is "
                    f"free. Under {memwatch.STOP_FREE_GB:g} GB free memguard pauses "
                    f"the largest job; under {memwatch.WARN_FREE_GB:g} GB it notifies "
                    f"you."),
    ]
    levels = _history.levels(now - CHART_SPAN_S)
    drawn = chart(levels, now)
    menu += [
        Row(drawn.heading, is_heading=True),
        Row("", chart=drawn,
            tooltip=f"Lowest free memory in each minute. "
                    f"The room for new jobs is what lies above the red line: under "
                    f"{memwatch.STOP_FREE_GB:g} GB free memguard pauses the largest job.")
        if levels else Row("None recorded yet"),
        SEPARATOR,
        Row("Recent activity", is_heading=True),
    ]
    records = _history.recent(RECENT_RECORDS)
    menu += [Row(f"{_when(r.at, now)}  {r.title}", _detail(r.message), tooltip=r.message)
             for r in records] or [Row("None")]
    menu.append(SEPARATOR)
    if update:
        menu.append(Row(f"Get memguard {update}", f"installed: {_release.installed()}",
                        action="openDownload:"))
    menu += [
        Row("Open log", action="openLog:"),
    ]
    return menu


def run() -> int:
    from AppKit import (NSApplication, NSApplicationActivationPolicyAccessory,
                        NSBezierPath, NSColor, NSControlSizeSmall, NSFont,
                        NSFontAttributeName, NSForegroundColorAttributeName, NSImage,
                        NSMakeRect, NSMenu, NSWorkspace,
                        NSMenuItem, NSSquareStatusItemLength, NSStatusBar, NSSwitch,
                        NSTextField, NSView, NSViewMinXMargin, NSViewWidthSizable)
    from Foundation import NSURL, NSAffineTransform, NSObject, NSString, NSTimer

    class StatusItem(NSObject):
        def show(self):
            self.item = NSStatusBar.systemStatusBar().statusItemWithLength_(
                NSSquareStatusItemLength)
            menu = NSMenu.alloc().init()
            menu.setAutoenablesItems_(False)
            menu.setDelegate_(self)
            self.item.setMenu_(menu)
            self.update = None             # a newer released version, once known
            threading.Thread(target=self.watchReleases, daemon=True).start()
            self.refresh_(None)
            self.timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                REFRESH_S, self, "refresh:", None, True)

        def refresh_(self, _timer):
            name, meaning = symbol(_health.is_off(), _health.is_down(),
                                   memwatch.read_memory().usable_free_gb)
            image = NSImage.imageWithSystemSymbolName_accessibilityDescription_(
                name, meaning)
            image.setTemplate_(True)       # follows the menu bar's light or dark look
            self.item.button().setImage_(image)
            self.item.button().setToolTip_(meaning)

        def menuNeedsUpdate_(self, menu):
            self.refresh_(None)
            menu.removeAllItems()
            for row in rows(self.update):
                if row is SEPARATOR:
                    menu.addItem_(NSMenuItem.separatorItem())
                    continue
                item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                    row.title, row.action or None, "")
                item.setTarget_(self)
                item.setEnabled_(not row.is_heading)
                item.setToolTip_(row.tooltip or row.subtitle)
                if row.switch_on is not None:
                    item.setView_(self.switchRow_(row))
                if row.chart is not None:
                    item.setImage_(self.chartImage_(row.chart))
                if row.subtitle and item.respondsToSelector_("setSubtitle:"):
                    item.setSubtitle_(row.subtitle)        # macOS 14 and later
                menu.addItem_(item)

        def switchRow_(self, row):
            """The row's title with an on/off switch at its right edge."""
            margin, height = 14.0, 30.0
            label = NSTextField.labelWithString_(row.title)
            label.setFont_(NSFont.menuFontOfSize_(0))
            label.sizeToFit()
            switch = NSSwitch.alloc().init()
            switch.setControlSize_(NSControlSizeSmall)
            switch.sizeToFit()
            switch.setState_(1 if row.switch_on else 0)
            switch.setTarget_(self)
            switch.setAction_("switched:")
            text, knob = label.frame().size, switch.frame().size
            width = max(280.0, text.width + knob.width + 3 * margin)
            view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, width, height))
            view.setAutoresizingMask_(NSViewWidthSizable)
            label.setFrameOrigin_((margin, (height - text.height) / 2))
            switch.setFrameOrigin_((width - knob.width - margin, (height - knob.height) / 2))
            switch.setAutoresizingMask_(NSViewMinXMargin)    # stays at the right edge
            view.addSubview_(label)
            view.addSubview_(switch)
            view.setToolTip_(row.tooltip)
            return view

        def chartImage_(self, drawn):
            small = NSFont.systemFontOfSize_(8)

            def text(string, at, color):
                NSString.stringWithString_(string).drawAtPoint_withAttributes_(
                    at, {NSFontAttributeName: small, NSForegroundColorAttributeName: color})

            def level_line(y, color, width):
                line = NSBezierPath.bezierPath()
                line.moveToPoint_((0, y))
                line.lineToPoint_((CHART_WIDTH, y))
                line.setLineWidth_(width)
                color.setStroke()
                line.stroke()

            def draw(_rect):
                # The plot lies right of the scale and inside a margin, so that a line
                # along an edge and the top and bottom numbers are not cut.
                plot = NSAffineTransform.transform()
                plot.translateXBy_yBy_(CHART_SCALE_WIDTH, CHART_INSET)
                plot.concat()
                faint = NSColor.labelColor().colorWithAlphaComponent_(0.18)
                for y, label in drawn.ticks:
                    level_line(y, faint, 0.5)
                    text(label, (-CHART_SCALE_WIDTH + 2, y - 5),
                         NSColor.secondaryLabelColor())
                level_line(drawn.pause_y, NSColor.systemRedColor(), 0.5)
                text(drawn.pause_label, (3, drawn.pause_y - 11), NSColor.systemRedColor())
                NSColor.labelColor().setStroke()
                faint.setFill()
                for line in drawn.lines:
                    area = NSBezierPath.bezierPath()     # the memory that is free
                    area.moveToPoint_((line[0][0], 0))
                    for point in line:
                        area.lineToPoint_(point)
                    area.lineToPoint_((line[-1][0], 0))
                    area.fill()
                    path = NSBezierPath.bezierPath()
                    path.moveToPoint_(line[0])
                    for point in line[1:] or line:       # a single minute: a dot
                        path.lineToPoint_(point)
                    path.setLineWidth_(1.2)
                    path.setLineCapStyle_(1)             # round
                    path.stroke()
                return True
            # Drawn anew whenever the menu changes between its light and dark look.
            return NSImage.imageWithSize_flipped_drawingHandler_(
                (CHART_SCALE_WIDTH + CHART_WIDTH + CHART_INSET,
                 CHART_HEIGHT + 2 * CHART_INSET), False, draw)

        def watchReleases(self):
            while True:
                try:
                    self.update = _release.newer_than_installed(_release.latest())
                except OSError as exc:         # offline: ask again next time
                    print(f"release check failed: {exc!r}", file=sys.stderr, flush=True)
                if self.update and _release.announce_once(self.update):
                    _desktop.notification(
                        "memguard", f"Version {self.update} is available. Click the "
                                    f"shield in the menu bar to get it.")
                time.sleep(_release.CHECK_EVERY_S)

        def openDownload_(self, _sender):
            NSWorkspace.sharedWorkspace().openURL_(
                NSURL.URLWithString_(_release.DOWNLOAD_PAGE))

        def switched_(self, switch):
            # Off the main thread: turn_on() waits up to 20 s for the first heartbeat.
            turn = _health.turn_on if switch.state() else _health.turn_off
            threading.Thread(target=turn, daemon=True).start()
            self.item.menu().cancelTracking()

        def openLog_(self, _sender):
            LOG_VIEW.write_text(memwatch.newest_first(
                _health.LOG.read_text(errors="replace").splitlines()))
            _desktop.open_in_console(LOG_VIEW)

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)   # no Dock icon
    status_item = StatusItem.alloc().init()
    status_item.show()
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(run())
