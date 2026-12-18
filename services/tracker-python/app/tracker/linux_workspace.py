"""Linux foreground-activity capture.

Two backends, chosen from the session environment:

1. Hyprland (Wayland): ``hyprctl -j activewindow`` while
   ``HYPRLAND_INSTANCE_SIGNATURE`` is set.
2. X11: the EWMH ``_NET_ACTIVE_WINDOW`` window read through libX11 (ctypes),
   only in a real X11 session.

``DISPLAY`` alone never selects X11: every Wayland session also exports
``DISPLAY`` for XWayland, and XWayland cannot see native Wayland windows. A
Wayland session without a supported compositor integration reports an honest
unavailable snapshot instead of reading the X server or borrowing the macOS
capture. LibX11 and hyprctl are the only boundaries: identity parsing, title
decoding and snapshot assembly stay pure so they are covered on any platform.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import json
import os
import subprocess
from dataclasses import dataclass
from typing import Callable, Literal, Mapping

from app.text_safety import replace_lone_surrogates
from app.tracker import linux_browser, linux_gnome, linux_niri, linux_sway
from app.tracker.browser_automation import BrowserMetadata
from app.tracker.capture_contract import LINUX_SESSION_LOCKED, Snapshot, utc_now_iso
from app.tracker.linux_browser import AssociationCache, OsWindow
from app.tracker.linux_identity import LinuxAppIdentity, resolve_app_identity

HYPRCTL_TIMEOUT_SECONDS = 1.0
LOCK_PROBE_TIMEOUT_SECONDS = 1.0
_X11_MAX_PROPERTY_WORDS = 1024

CaptureSource = Literal["hyprland", "x11-ewmh", "sway", "niri", "gnome-extension"]
Bounds = tuple[int | None, int | None, int | None, int | None]
# A bridge title/family/PID proof is corroboration, not an HWND-local document
# read, so it keeps the same reduced confidence as the Windows bridge path.
_BRIDGE_PROOF_CONFIDENCE = 0.8
_BROWSER_CACHE = AssociationCache()


@dataclass(frozen=True)
class LinuxWindow:
    """One foreground observation from a Linux backend."""

    app_name: str
    window_title: str | None
    pid: int | None
    source: CaptureSource
    # Compositor-native window identity (Hyprland address, X11 XID). Stable
    # for the window's lifetime; the browser association learns it.
    window_id: str | None = None
    # (left, top, width, height); Wayland reports size but not global position.
    bounds: Bounds | None = None


# Desktop-file style window classes of the browsers this repository names
# elsewhere. An unknown class stays an ordinary app instead of being guessed.
_LINUX_BROWSER_NAMES = {
    "firefox": "Firefox",
    "firefox-esr": "Firefox",
    "librewolf": "LibreWolf",
    "google-chrome": "Google Chrome",
    "google-chrome-stable": "Google Chrome",
    "chromium": "Chromium",
    "chromium-browser": "Chromium",
    "brave-browser": "Brave Browser",
    "brave": "Brave Browser",
    "microsoft-edge": "Microsoft Edge",
    "vivaldi": "Vivaldi",
    "vivaldi-stable": "Vivaldi",
    "opera": "Opera",
    "whale": "Whale",
    "floorp": "Floorp",
    "waterfox": "Waterfox",
    "zen": "Zen",
    "zen-browser": "Zen",
}


SessionKind = Literal["wayland", "x11", "unknown"]


def session_kind(env: Mapping[str, str] | None = None) -> SessionKind:
    """The display session kind, for dispatch that must not guess.

    ``WAYLAND_DISPLAY`` is authoritative evidence of a Wayland connection even
    when ``XDG_SESSION_TYPE`` is missing or stale. ``DISPLAY`` is not evidence
    of an X11 *session*: XWayland sets it inside Wayland sessions.
    """
    values = os.environ if env is None else env
    session_type = (values.get("XDG_SESSION_TYPE") or "").strip().lower()
    if session_type == "wayland" or values.get("WAYLAND_DISPLAY"):
        return "wayland"
    if session_type == "x11" or values.get("DISPLAY"):
        return "x11"
    return "unknown"


Backend = Literal["hyprland", "sway", "niri", "gnome", "x11", "unavailable"]


def select_backend(env: Mapping[str, str] | None = None) -> Backend:
    """Which capture backend this session supports, from its environment."""
    values = os.environ if env is None else env
    # The Hyprland signature is direct evidence, stronger than the session
    # type, and Hyprland is Wayland-only.
    if values.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return "hyprland"
    kind = session_kind(values)
    if kind == "wayland":
        # Each Wayland compositor exposes its own interface. Never fall back
        # to XWayland: it cannot see native Wayland windows.
        if values.get("SWAYSOCK"):
            return "sway"
        if values.get("NIRI_SOCKET"):
            return "niri"
        if "gnome" in (values.get("XDG_CURRENT_DESKTOP") or "").casefold():
            return "gnome"
        return "unavailable"
    if kind == "x11" and values.get("DISPLAY"):
        return "x11"
    return "unavailable"


def browser_display_name(app_name: str | None) -> str | None:
    """The browser product name for a Linux window class, when it is one."""
    if not app_name:
        return None
    return _LINUX_BROWSER_NAMES.get(app_name.strip().casefold())


def process_name(pid: int | None) -> str | None:
    """The executable name of a process, from /proc; None when unreadable."""
    if not pid or pid <= 0:
        return None
    try:
        with open(f"/proc/{pid}/comm", encoding="utf-8", errors="replace") as handle:
            name = handle.read().strip()
    except OSError:
        return None
    return name or None


def parse_hyprland_activewindow(payload: object) -> LinuxWindow | None:
    """Map one `hyprctl -j activewindow` object onto the shared window shape."""
    if not isinstance(payload, dict):
        return None
    app_name = _clean_text(payload.get("class")) or _clean_text(payload.get("initialClass"))
    title = _clean_text(payload.get("title"))
    pid = payload.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        pid = None
    if not app_name:
        app_name = process_name(pid)
    if not app_name:
        return None
    address = _clean_text(payload.get("address"))
    return LinuxWindow(
        app_name=app_name, window_title=title, pid=pid, source="hyprland",
        window_id=address, bounds=_hyprland_bounds(payload),
    )


def _hyprland_bounds(payload: dict[str, object]) -> tuple[int, int, int, int] | None:
    """(left, top, width, height) from Hyprland's at/size arrays."""
    position = payload.get("at")
    size = payload.get("size")
    if (
        isinstance(position, list)
        and isinstance(size, list)
        and len(position) == 2
        and len(size) == 2
        and all(isinstance(value, int) and not isinstance(value, bool) for value in (*position, *size))
    ):
        return (position[0], position[1], size[0], size[1])
    return None


def read_hyprland_window(
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> tuple[LinuxWindow | None, str | None]:
    """Ask Hyprland for its active window; returns (window, capture error)."""
    try:
        result = run(
            ["hyprctl", "-j", "activewindow"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=HYPRCTL_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None, "hyprctl is unavailable for this Hyprland session."
    if result.returncode != 0:
        return None, f"hyprctl exited with {result.returncode}."
    try:
        payload = json.loads(result.stdout)
    except (TypeError, ValueError):
        return None, "hyprctl returned unreadable JSON."
    window = parse_hyprland_activewindow(payload)
    if window is None:
        return None, "Hyprland reported no readable active window."
    return window, None


def parse_wm_class(raw: bytes | None) -> str | None:
    """The stable class from WM_CLASS (instance\\0class\\0), not the instance."""
    if not raw:
        return None
    parts = [part.decode("utf-8", "replace").strip() for part in raw.split(b"\x00") if part.strip()]
    if not parts:
        return None
    return parts[1] if len(parts) > 1 else parts[0]


def parse_x11_text(raw: bytes | None) -> str | None:
    """Decode a NUL-terminated X11 text property."""
    if not raw:
        return None
    text = raw.rstrip(b"\x00").decode("utf-8", "replace").strip()
    return text or None


class _X11Display:
    """The three libX11 calls X11 capture needs, with their real signatures."""

    def __init__(self) -> None:
        library = ctypes.util.find_library("X11") or "libX11.so.6"
        self.lib = ctypes.CDLL(library)
        self.lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.lib.XOpenDisplay.restype = ctypes.c_void_p
        self.lib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        self.lib.XDefaultRootWindow.restype = ctypes.c_ulong
        self.lib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        self.lib.XInternAtom.restype = ctypes.c_ulong
        self.lib.XGetWindowProperty.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_long,
            ctypes.c_long,
            ctypes.c_int,
            ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        self.lib.XGetWindowProperty.restype = ctypes.c_int
        self.lib.XFree.argtypes = [ctypes.c_void_p]
        self.lib.XCloseDisplay.argtypes = [ctypes.c_void_p]
        self.display = self.lib.XOpenDisplay(None)
        if not self.display:
            raise OSError("XOpenDisplay failed")
        self.root = self.lib.XDefaultRootWindow(self.display)

    def _property(self, window: int, name: str, words: int) -> tuple[int, ctypes.c_void_p, int, int]:
        atom = self.lib.XInternAtom(self.display, name.encode("ascii"), 0)
        actual_type = ctypes.c_ulong()
        actual_format = ctypes.c_int()
        nitems = ctypes.c_ulong()
        bytes_after = ctypes.c_ulong()
        prop = ctypes.c_void_p()
        if not atom:
            return 0, prop, 0, 0
        status = self.lib.XGetWindowProperty(
            self.display,
            window,
            atom,
            0,
            words,
            0,
            0,
            ctypes.byref(actual_type),
            ctypes.byref(actual_format),
            ctypes.byref(nitems),
            ctypes.byref(bytes_after),
            ctypes.byref(prop),
        )
        if status != 0 or not prop.value:
            if prop.value:
                self.lib.XFree(prop)
            return 0, prop, 0, 0
        return status, prop, actual_format.value, nitems.value

    def text(self, window: int, name: str) -> bytes | None:
        """A format-8 property, such as WM_CLASS or _NET_WM_NAME."""
        status, prop, actual_format, nitems = self._property(window, name, _X11_MAX_PROPERTY_WORDS)
        if not status or not prop.value:
            return None
        try:
            if actual_format != 8:
                return None
            return ctypes.string_at(prop, nitems)
        finally:
            self.lib.XFree(prop)

    def cardinals(self, window: int, name: str, count: int = 1) -> list[int]:
        """A format-32 property, such as _NET_ACTIVE_WINDOW or _NET_WM_PID.

        Xlib returns format-32 data as an array of C ``long``, so each item is
        read through ``c_ulong`` rather than assumed to be 4 bytes wide.
        """
        status, prop, actual_format, nitems = self._property(window, name, count)
        if not status or not prop.value:
            return []
        try:
            if actual_format != 32:
                return []
            values = ctypes.cast(prop, ctypes.POINTER(ctypes.c_ulong))
            return [int(values[index]) for index in range(min(nitems, count))]
        finally:
            self.lib.XFree(prop)

    def close(self) -> None:
        if self.display:
            self.lib.XCloseDisplay(self.display)
            self.display = None


def read_x11_window(display: _X11Display | None = None) -> tuple[LinuxWindow | None, str | None]:
    """Read the EWMH active window; returns (window, capture error)."""
    owned = display is None
    if display is None:
        try:
            display = _X11Display()
        except (OSError, AttributeError):
            return None, "The X11 display is unavailable."
    try:
        active = display.cardinals(display.root, "_NET_ACTIVE_WINDOW")
        if not active or active[0] == 0:
            return None, "The window manager reports no active window."
        window_id = active[0]
        app_name = parse_wm_class(display.text(window_id, "WM_CLASS"))
        pids = display.cardinals(window_id, "_NET_WM_PID")
        pid = pids[0] if pids and pids[0] > 0 else None
        if not app_name:
            app_name = process_name(pid)
        title = parse_x11_text(display.text(window_id, "_NET_WM_NAME"))
        if not app_name:
            return None, "The active X11 window has no readable app identity."
        return LinuxWindow(
            app_name=app_name, window_title=title, pid=pid, source="x11-ewmh",
            window_id=f"0x{window_id:x}",
        ), None
    finally:
        if owned and display is not None:
            display.close()


def build_snapshot(
    window: LinuxWindow | None,
    observed_at: str | None = None,
    capture_error: str | None = None,
    browser_metadata: BrowserMetadata | None = None,
    identity: LinuxAppIdentity | None = None,
    private_window: bool | None = None,
    browser_confidence: float = _BRIDGE_PROOF_CONFIDENCE,
) -> Snapshot:
    """Assemble the shared Snapshot shape from Linux capture results."""
    observed = observed_at or utc_now_iso()
    if window is None:
        return Snapshot(
            observed_at=observed,
            app_name="Unavailable",
            bundle_id=None,
            window_title=None,
            source="unknown",
            frontmost_capture_source="unavailable",
            frontmost_capture_error=capture_error or "No Linux foreground capture is available.",
        )
    # Browser detection uses the raw window class; the recorded app name comes
    # from the desktop entry so users do not see "firefox" or a Flatpak ID.
    browser = browser_display_name(window.app_name)
    recorded_name = identity.app_name if identity is not None else window.app_name
    recorded_bundle_id = identity.bundle_id if identity is not None else None
    if browser_metadata is not None and browser is None:
        browser_metadata = None
    if browser_metadata is None:
        return Snapshot(
            observed_at=observed,
            app_name=recorded_name,
            bundle_id=recorded_bundle_id,
            window_title=window.window_title,
            source=window.source,
            frontmost_capture_source=window.source,
            browser_name=browser,
            browser_automation_status="unavailable" if browser else "not_applicable",
            browser_automation_error="Browser page context is not available on Linux yet." if browser else None,
            private_window=private_window,
        )
    metadata = browser_metadata
    return Snapshot(
        observed_at=observed,
        app_name=recorded_name,
        bundle_id=recorded_bundle_id,
        window_title=window.window_title,
        source=window.source,
        frontmost_capture_source=window.source,
        browser_name=metadata.browser_name,
        site_domain=metadata.site_domain,
        site_title=metadata.site_title,
        site_url=metadata.site_url,
        youtube_video_id=metadata.youtube_video_id,
        youtube_playlist_id=metadata.youtube_playlist_id,
        youtube_is_shorts=metadata.youtube_is_shorts,
        site_source="browser-extension",
        capture_confidence=browser_confidence,
        browser_automation_status=metadata.browser_automation_status,
        private_window=private_window,
    )


def parse_locked_hint(value: str | None) -> bool | None:
    """logind's LockedHint as a tri-state: locked, unlocked, or unknown."""
    text = (value or "").strip().lower()
    if text in ("yes", "true", "1"):
        return True
    if text in ("no", "false", "0"):
        return False
    return None


def read_session_locked(
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    env: Mapping[str, str] | None = None,
) -> bool | None:
    """Whether logind reports this session locked; None when it cannot tell.

    Unknown stays None rather than False so callers can tell "unlocked" from
    "no answer", even though both currently allow capture.
    """
    values = os.environ if env is None else env
    session_id = values.get("XDG_SESSION_ID")
    if not session_id:
        return None
    try:
        result = run(
            ["loginctl", "show-session", session_id, "--property=LockedHint", "--value"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=LOCK_PROBE_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return parse_locked_hint(result.stdout)


def _os_window_from_hyprland(payload: object) -> OsWindow | None:
    if not isinstance(payload, dict):
        return None
    address = _clean_text(payload.get("address"))
    pid = payload.get("pid")
    if not address or not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    bounds = _hyprland_bounds(payload)
    return OsWindow(
        window_id=address,
        title=_clean_text(payload.get("title")),
        pid=pid,
        width=bounds[2] if bounds else None,
        height=bounds[3] if bounds else None,
        left=bounds[0] if bounds else None,
        top=bounds[1] if bounds else None,
        app_name=_clean_text(payload.get("class")) or _clean_text(payload.get("initialClass")),
    )


def list_hyprland_windows(
    pid: int | None = None,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> list[OsWindow] | None:
    """Every Hyprland window, or None when the list cannot be read."""
    try:
        result = run(
            ["hyprctl", "-j", "clients"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=HYPRCTL_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    try:
        payload = json.loads(result.stdout)
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, list):
        return None
    windows = [
        window
        for item in payload
        if (window := _os_window_from_hyprland(item)) is not None
    ]
    return [window for window in windows if pid is None or window.pid == pid]


def list_x11_windows(
    pid: int | None = None,
    display: _X11Display | None = None,
) -> list[OsWindow] | None:
    """Every X11 client window, or None when the display cannot be read."""
    owned = display is None
    if display is None:
        try:
            display = _X11Display()
        except (OSError, AttributeError):
            return None
    try:
        clients = display.cardinals(display.root, "_NET_CLIENT_LIST", 1024)
        windows: list[OsWindow] = []
        for window_id in clients:
            pids = display.cardinals(window_id, "_NET_WM_PID")
            owner = pids[0] if pids and pids[0] > 0 else None
            if pid is not None and owner != pid:
                continue
            windows.append(
                OsWindow(
                    window_id=f"0x{window_id:x}",
                    title=parse_x11_text(display.text(window_id, "_NET_WM_NAME")),
                    pid=owner,
                    app_name=parse_wm_class(display.text(window_id, "WM_CLASS")),
                )
            )
        return windows
    finally:
        if owned and display is not None:
            display.close()


def _from_os_window(window: OsWindow, source: CaptureSource) -> LinuxWindow:
    bounds: Bounds | None = None
    if any(value is not None for value in (window.left, window.top, window.width, window.height)):
        bounds = (window.left, window.top, window.width, window.height)
    return LinuxWindow(
        app_name=window.app_name or "Unavailable",
        window_title=window.title,
        pid=window.pid,
        source=source,
        window_id=window.window_id,
        bounds=bounds,
    )


def _windows_for_pid(pid: int, backend: Backend) -> list[OsWindow] | None:
    if backend == "hyprland":
        return list_hyprland_windows(pid=pid)
    if backend == "x11":
        return list_x11_windows(pid=pid)
    if backend == "sway":
        return linux_sway.list_windows(pid=pid)
    if backend == "niri":
        return linux_niri.list_windows(pid=pid)
    if backend == "gnome":
        _focused, windows, _error = linux_gnome.read_gnome_state()
        return [window for window in windows if window.pid == pid]
    return None


def _read_window(backend: Backend) -> tuple[LinuxWindow | None, str | None]:
    """One foreground read from the selected backend."""
    if backend == "hyprland":
        return read_hyprland_window()
    if backend == "x11":
        return read_x11_window()
    if backend == "sway":
        focused, error = linux_sway.read_focused_window()
        return (_from_os_window(focused, "sway") if focused is not None else None), error
    if backend == "niri":
        focused, error = linux_niri.read_focused_window()
        return (_from_os_window(focused, "niri") if focused is not None else None), error
    if backend == "gnome":
        focused, _windows, error = linux_gnome.read_gnome_state()
        return (_from_os_window(focused, "gnome-extension") if focused is not None else None), error
    return None, "No Linux window backend is selected."


def _same_window(before: LinuxWindow | None, after: LinuxWindow | None) -> bool:
    """Identity fields that must not change while optional context is read."""
    if before is None or after is None:
        return False
    return (
        before.window_id == after.window_id
        and before.pid == after.pid
        and before.window_title == after.window_title
        and before.app_name == after.app_name
    )


def current_snapshot(include_system_transient: bool = True) -> Snapshot:
    """The foreground snapshot for this Linux session.

    ``include_system_transient`` is accepted for dispatcher parity; Linux
    backends do not report macOS-style transient system UI.
    """
    del include_system_transient
    observed_at = utc_now_iso()
    if read_session_locked():
        return build_snapshot(None, observed_at, LINUX_SESSION_LOCKED)
    backend = select_backend()
    if backend == "unavailable":
        kind = session_kind()
        if kind == "wayland":
            message = (
                "Wayland session detected, but no supported window integration is "
                "available. Supported: Hyprland, Sway, niri, GNOME with the Drifty "
                "extension."
            )
        elif kind == "x11":
            message = "An X11 session was detected, but its display is unavailable."
        else:
            message = "No supported Linux display session detected."
        return build_snapshot(None, observed_at, message)
    window, error = _read_window(backend)
    association = None
    browser = browser_display_name(window.app_name) if window is not None else None
    if window is not None and browser:
        snapshots = linux_browser.load_bridge_snapshots()
        if snapshots:
            association = linux_browser.associate_browser(
                window_class=window.app_name,
                window_title=window.window_title,
                window_pid=window.pid,
                window_id=window.window_id,
                window_bounds=window.bounds,
                browser_name=browser,
                snapshots=snapshots,
                windows_for_pid=lambda browser_pid: _windows_for_pid(browser_pid, backend),
                cache=_BROWSER_CACHE,
                position_is_global=backend == "x11",
            )
            if association is not None:
                # Optional context must never describe a window the user has
                # already left. A changed identity discards the association,
                # keeping the originally observed app-only snapshot.
                final_window, _final_error = _read_window(backend)
                if not _same_window(window, final_window):
                    association = None
    identity = (
        resolve_app_identity(window.app_name, window.pid) if window is not None else None
    )
    return build_snapshot(
        window,
        observed_at,
        error,
        association.metadata if association is not None else None,
        identity,
        association.private if association is not None else None,
        association.confidence if association is not None else _BRIDGE_PROOF_CONFIDENCE,
    )


def _clean_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = replace_lone_surrogates(value).strip()
    return text or None
