from __future__ import annotations

import ctypes
import ctypes.util
import math
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable

IdleReader = Callable[[], float]

_HID_SYSTEM_STATE = 1
_ANY_INPUT_EVENT_TYPE = 0xFFFFFFFF
_reader: IdleReader | None = None
_reader_initialized = False


def seconds_since_last_input() -> float | None:
    reader = _idle_reader()
    if reader is None:
        return None

    try:
        value = float(reader())
    except Exception:
        return None

    if not math.isfinite(value) or value < 0:
        return None
    return value


def _idle_reader() -> IdleReader | None:
    global _reader, _reader_initialized
    if _reader_initialized:
        return _reader

    _reader = _make_quartz_reader() or _make_ctypes_reader()
    if _reader is None:
        _reader = _make_windows_reader()
    if _reader is None:
        _reader = _make_linux_reader()
    _reader_initialized = True
    return _reader


def _make_quartz_reader() -> IdleReader | None:
    try:
        from Quartz.CoreGraphics import (  # type: ignore[import-not-found]
            CGEventSourceSecondsSinceLastEventType,
            kCGAnyInputEventType,
            kCGEventSourceStateHIDSystemState,
        )
    except Exception:
        return None

    def read() -> float:
        return CGEventSourceSecondsSinceLastEventType(
            kCGEventSourceStateHIDSystemState,
            kCGAnyInputEventType,
        )

    return read


def _make_ctypes_reader() -> IdleReader | None:
    if sys.platform != "darwin":
        return None

    try:
        core_graphics = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        function = core_graphics.CGEventSourceSecondsSinceLastEventType
    except Exception:
        return None

    function.argtypes = [ctypes.c_int, ctypes.c_uint32]
    function.restype = ctypes.c_double

    def read() -> float:
        return function(_HID_SYSTEM_STATE, _ANY_INPUT_EVENT_TYPE)

    return read


def _make_windows_reader() -> IdleReader | None:
    """Idle reader backed by GetLastInputInfo.

    Without this the tracker has no idle signal on Windows at all: every
    reader above is macOS-only, ``seconds_since_last_input`` returns None, and
    an unattended machine records as continuously active. The wraparound and
    sleep-gap arithmetic lives in ``windows_idle`` and is unit-tested there.
    """
    if sys.platform != "win32":
        return None

    from app.tracker.windows_idle import read_idle_sample

    def read() -> float:
        sample = read_idle_sample()
        if not sample.available or sample.idle_seconds is None:
            # Signals "no reading" to seconds_since_last_input, which rejects
            # negatives, rather than reporting a fabricated zero.
            return -1.0
        return sample.idle_seconds

    return read


class _XScreenSaverInfo(ctypes.Structure):
    _fields_ = [
        ("window", ctypes.c_ulong),
        ("state", ctypes.c_int),
        ("kind", ctypes.c_int),
        ("til_or_since", ctypes.c_ulong),
        ("idle", ctypes.c_ulong),
        ("event_mask", ctypes.c_ulong),
    ]


def _make_linux_reader() -> IdleReader | None:
    """Idle time on Linux.

    An X11 session can be read from the XScreenSaver extension. Under Wayland
    the X server is XWayland, whose idle counter does not see input in native
    Wayland windows, so it is skipped there: a stale X counter would report an
    active person as idle and stop recording their work. Wayland falls back to
    the desktop's ScreenSaver DBus service, when one is installed.
    """
    if not sys.platform.startswith("linux"):
        return None
    if not os.environ.get("WAYLAND_DISPLAY"):
        x11_reader = _make_x11_idle_reader()
        if x11_reader is not None:
            return x11_reader
    return _make_screensaver_dbus_reader()


def _make_x11_idle_reader() -> IdleReader | None:
    if not os.environ.get("DISPLAY"):
        return None
    try:
        xlib = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
        xss = ctypes.CDLL(ctypes.util.find_library("Xss") or "libXss.so.1")
    except OSError:
        return None

    xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
    xlib.XOpenDisplay.restype = ctypes.c_void_p
    xlib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    xlib.XDefaultRootWindow.restype = ctypes.c_ulong
    xss.XScreenSaverAllocInfo.restype = ctypes.POINTER(_XScreenSaverInfo)
    xss.XScreenSaverQueryInfo.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_XScreenSaverInfo),
    ]
    xss.XScreenSaverQueryInfo.restype = ctypes.c_int

    display = xlib.XOpenDisplay(None)
    if not display:
        return None
    info = xss.XScreenSaverAllocInfo()
    if not info:
        return None
    root = xlib.XDefaultRootWindow(display)

    def read() -> float:
        if not xss.XScreenSaverQueryInfo(display, root, info):
            return -1.0
        return info.contents.idle / 1000.0

    return read


_DBUS_IDLE_SECONDS = re.compile(r"uint32\s+(\d+)")


def parse_screensaver_dbus_idle_seconds(output: str | None) -> float | None:
    """Seconds from `gdbus call ... GetSessionIdleTime` output, or None."""
    match = _DBUS_IDLE_SECONDS.search(output or "")
    if match is None:
        return None
    return int(match.group(1)) / 1000.0


def _make_screensaver_dbus_reader() -> IdleReader | None:
    gdbus = shutil.which("gdbus")
    if gdbus is None:
        return None

    def read() -> float:
        try:
            result = subprocess.run(
                [
                    gdbus, "call",
                    "--session",
                    "--dest", "org.freedesktop.ScreenSaver",
                    "--object-path", "/org/freedesktop/ScreenSaver",
                    "--method", "org.freedesktop.ScreenSaver.GetSessionIdleTime",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=1.0,
            )
        except (OSError, subprocess.TimeoutExpired):
            return -1.0
        if result.returncode != 0:
            return -1.0
        seconds = parse_screensaver_dbus_idle_seconds(result.stdout)
        return -1.0 if seconds is None else seconds

    return read
