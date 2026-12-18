from __future__ import annotations

import atexit
import ctypes
import ctypes.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path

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
    active person as idle and stop recording their work.

    Wayland has no portable "seconds since input" API. This tries the two
    desktop services that expose one - Mutter's IdleMonitor on GNOME and the
    ScreenSaver service on KDE and others - and returns None when neither is
    present. None is reported as idle-detection-unavailable, not as zero idle:
    pretending the person is active would record an unattended machine, and
    pretending they are idle would stop recording their work.
    """
    if not sys.platform.startswith("linux"):
        return None
    if not os.environ.get("WAYLAND_DISPLAY"):
        x11_reader = _make_x11_idle_reader()
        if x11_reader is not None:
            return x11_reader
        return _make_screensaver_dbus_reader()
    factories = [_make_mutter_idle_reader, _make_screensaver_dbus_reader]
    # Measured on Hyprland 0.57.2 (2026-12-18): ext-idle-notify-v1 sends
    # periodic resumed events with no user input, so the helper cannot be
    # trusted as a default source there. Keep it opt-in until a compositor
    # without that behavior is verified.
    if os.environ.get("DRIFTY_ENABLE_WAYLAND_IDLE_HELPER") == "1":
        factories.append(_make_wayland_idle_helper_reader)
    for factory in factories:
        reader = factory()
        if reader is not None:
            return reader
    return None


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
_DBUS_MUTTER_IDLE_MS = re.compile(r"uint64\s+(\d+)")

# One introspection per service per process: the answer cannot change without
# a session restart, and the reader itself is built once.
_DBUS_CAPABILITIES: dict[tuple[str, str, str], bool] = {}


def _dbus_method_available(
    destination: str,
    object_path: str,
    method: str,
    run=subprocess.run,
) -> bool:
    """Whether a session service exports a method; False when it cannot be read."""
    key = (destination, object_path, method)
    cached = _DBUS_CAPABILITIES.get(key)
    if cached is not None:
        return cached
    gdbus = shutil.which("gdbus")
    if gdbus is None:
        return False
    try:
        result = run(
            [
                gdbus, "introspect",
                "--session",
                "--dest", destination,
                "--object-path", object_path,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=1.0,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    available = result.returncode == 0 and method in (result.stdout or "")
    _DBUS_CAPABILITIES[key] = available
    return available


def parse_screensaver_dbus_idle_seconds(output: str | None) -> float | None:
    """Seconds from `gdbus call ... GetSessionIdleTime` output, or None."""
    match = _DBUS_IDLE_SECONDS.search(output or "")
    if match is None:
        return None
    return int(match.group(1)) / 1000.0


def parse_mutter_idle_seconds(output: str | None) -> float | None:
    """Seconds from Mutter IdleMonitor.GetIdletime, which reports milliseconds."""
    match = _DBUS_MUTTER_IDLE_MS.search(output or "")
    if match is None:
        return None
    return int(match.group(1)) / 1000.0


def _gdbus_call(arguments: list[str]) -> str | None:
    gdbus = shutil.which("gdbus")
    if gdbus is None:
        return None
    try:
        result = subprocess.run(
            [gdbus, "call", "--session", *arguments],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=1.0,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def _make_mutter_idle_reader() -> IdleReader | None:
    """GNOME's IdleMonitor, the only GNOME idle API available to clients."""
    destination = "org.gnome.Mutter.IdleMonitor"
    path = "/org/gnome/Mutter/IdleMonitor/Core"
    if not _dbus_method_available(destination, path, "GetIdletime"):
        return None

    def read() -> float:
        seconds = parse_mutter_idle_seconds(
            _gdbus_call(
                [
                    "--dest", destination,
                    "--object-path", path,
                    "--method", "org.gnome.Mutter.IdleMonitor.GetIdletime",
                ]
            )
        )
        return -1.0 if seconds is None else seconds

    return read


def _make_screensaver_dbus_reader() -> IdleReader | None:
    destination = "org.freedesktop.ScreenSaver"
    path = "/org/freedesktop/ScreenSaver"
    # Owning the bus name is not evidence: hypridle owns it on Hyprland but
    # does not implement GetSessionIdleTime.
    if not _dbus_method_available(destination, path, "GetSessionIdleTime"):
        return None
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


_WAYLAND_IDLE_HELPER: subprocess.Popen | None = None
_WAYLAND_IDLE_STATE: Path | None = None
_WAYLAND_IDLE_ATEXIT = False


def wayland_idle_helper_path(env: Mapping[str, str] | None = None) -> Path | None:
    """The ext-idle-notify helper: env override, PATH, then a source build."""
    values = os.environ if env is None else env
    override = values.get("DRIFTY_LINUX_IDLE_HELPER")
    if override:
        candidate = Path(override)
        return candidate if candidate.is_file() else None
    found = shutil.which("drifty-linux-idle")
    if found:
        return Path(found)
    # services/tracker-python/app/tracker/idle.py -> repository root
    repo_root = Path(__file__).resolve().parents[4]
    for profile in ("release", "debug"):
        candidate = repo_root / "src-tauri" / "target" / profile / "drifty-linux-idle"
        if candidate.is_file():
            return candidate
    return None


def parse_wayland_idle_state(
    text: str | None,
    now_epoch_ms: int | None = None,
) -> float | None:
    """Seconds from the helper's state file, or None when it is not usable.

    The helper writes a base value and the time of the event; while idle the
    elapsed time since that event is added, so the value grows monotonically
    between events instead of freezing at the last threshold.
    """
    try:
        payload = json.loads(text or "")
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("available") is not True:
        return None
    idle = payload.get("idle")
    if not isinstance(idle, bool):
        return None
    if not idle:
        return 0.0
    base = payload.get("idleSeconds")
    updated_at = payload.get("updatedAtMs")
    if isinstance(base, bool) or not isinstance(base, (int, float)):
        return None
    if not math.isfinite(base) or base < 0:
        return None
    if isinstance(updated_at, bool) or not isinstance(updated_at, int) or updated_at <= 0:
        return None
    now = now_epoch_ms if now_epoch_ms is not None else int(time.time() * 1000)
    elapsed = max(0, now - updated_at) / 1000.0
    # A week is far beyond any lease; cap so a clock jump cannot explode it.
    return min(float(base) + elapsed, 7 * 24 * 3600.0)


def _stop_wayland_idle_helper() -> None:
    global _WAYLAND_IDLE_HELPER, _WAYLAND_IDLE_STATE
    process, _WAYLAND_IDLE_HELPER = _WAYLAND_IDLE_HELPER, None
    state, _WAYLAND_IDLE_STATE = _WAYLAND_IDLE_STATE, None
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    if state is not None:
        try:
            state.unlink()
        except OSError:
            pass


def _default_idle_state_path() -> Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    root = Path(runtime) if runtime and Path(runtime).is_absolute() else Path(tempfile.gettempdir())
    return root / "drifty" / f"idle-{os.getpid()}.json"


def _make_wayland_idle_helper_reader(
    helper: Path | None = None,
    state_path: Path | None = None,
    popen=subprocess.Popen,
    clock: Callable[[], float] = time.time,
) -> IdleReader | None:
    """Idle through the ext-idle-notify helper, or None when it is absent.

    The helper publishes a lower bound: the protocol has thresholds, not a
    duration, and a fresh helper cannot know about idle time before it started.
    Under-reporting is the safe direction - the tracker keeps recording until a
    threshold is reached - and the first user input synchronizes it exactly.
    """
    global _WAYLAND_IDLE_HELPER, _WAYLAND_IDLE_STATE, _WAYLAND_IDLE_ATEXIT
    if _WAYLAND_IDLE_HELPER is not None and _WAYLAND_IDLE_HELPER.poll() is None:
        process = _WAYLAND_IDLE_HELPER
        path = _WAYLAND_IDLE_STATE
    else:
        executable = helper or wayland_idle_helper_path()
        if executable is None:
            return None
        path = state_path or _default_idle_state_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        except OSError:
            return None
        try:
            process = popen(
                [str(executable), "--state", str(path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except OSError:
            return None
        _WAYLAND_IDLE_HELPER = process
        _WAYLAND_IDLE_STATE = path
        if not _WAYLAND_IDLE_ATEXIT:
            atexit.register(_stop_wayland_idle_helper)
            _WAYLAND_IDLE_ATEXIT = True
    if path is None:
        return None
    deadline = time.monotonic() + 0.5
    while time.monotonic() < deadline and not path.exists():
        if process.poll() is not None:
            return None
        time.sleep(0.02)

    def read() -> float:
        if process.poll() is not None:
            return -1.0
        try:
            info = path.stat()
        except OSError:
            return -1.0
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            return -1.0
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return -1.0
        seconds = parse_wayland_idle_state(text, now_epoch_ms=int(clock() * 1000))
        return -1.0 if seconds is None else seconds

    return read
