"""Stable Linux application identity from /proc and desktop entries.

A window class is not an application identity: ``firefox``, ``Navigator`` and
``org.mozilla.firefox`` can name the same program, and a Flatpak app's class is
its sandbox ID. This module resolves one identity from several signals so the
tracker can store the Linux analogue of a macOS bundle ID in ``bundle_id`` and
a human name in ``app_name``.

Rules:

* ``bundle_id`` is, in order: the Flatpak/Snap/AppImage ID, the desktop file ID
  without its ``.desktop`` suffix, or the lowercased executable path. Never a
  bare window class.
* A desktop entry is attached only when the best match is unique. Two entries
  with the same score mean "unknown", not "pick one".
* All reads are bounded and same-user only. Nothing here needs root.
"""

from __future__ import annotations

import configparser
import os
import shlex
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Iterable, Mapping

__all__ = [
    "DesktopEntry",
    "LinuxAppIdentity",
    "ProcessIdentity",
    "build_app_identity",
    "data_dirs",
    "desktop_entry_id",
    "load_desktop_entries",
    "match_desktop_entry",
    "parse_desktop_entry",
    "read_process_identity",
    "resolve_app_identity",
]

_MAX_PROC_READ: Final = 128 * 1024
_DESKTOP_CACHE_SECONDS: Final = 60.0
_desktop_cache: tuple[tuple[str, ...], float, tuple["DesktopEntry", ...]] | None = None


@dataclass(frozen=True)
class ProcessIdentity:
    """The parts of /proc a capture needs, read once per sample."""

    pid: int
    exe_path: str | None = None
    comm: str | None = None
    start_time: int | None = None
    uid: int | None = None
    parent_pid: int | None = None


@dataclass(frozen=True)
class DesktopEntry:
    """One ``.desktop`` application entry."""

    desktop_id: str  # full ID, including the .desktop suffix
    name: str | None = None
    icon: str | None = None
    exec_line: str | None = None
    startup_wm_class: str | None = None
    no_display: bool = False

    @property
    def app_id(self) -> str:
        """The stable ID without the filename suffix, e.g. ``org.mozilla.firefox``."""
        return self.desktop_id.removesuffix(".desktop")


@dataclass(frozen=True)
class LinuxAppIdentity:
    """What the tracker records for one Linux window."""

    app_name: str
    bundle_id: str | None
    exe_path: str | None = None
    desktop_id: str | None = None
    icon_name: str | None = None


def _read_text(path: Path, limit: int = _MAX_PROC_READ) -> str | None:
    try:
        with open(path, "rb") as handle:
            return handle.read(limit).decode("utf-8", "replace")
    except OSError:
        return None


def _read_link(path: Path) -> str | None:
    try:
        return os.readlink(path)
    except OSError:
        return None


def _stat_start_time(pid: int, proc_root: Path) -> tuple[int | None, int | None]:
    """(start time, parent pid) from /proc/<pid>/stat fields 22 and 4.

    The command name is parenthesized and may contain spaces or parentheses,
    so split only after the last ')'.
    """
    raw = _read_text(proc_root / str(pid) / "stat")
    if not raw or ")" not in raw:
        return None, None
    fields = raw.rsplit(")", 1)[1].split()
    # After the command: state is field 3, so ppid is fields[1] (field 4) and
    # starttime is field 22 -> fields[19].
    try:
        return int(fields[19]), int(fields[1])
    except (IndexError, ValueError):
        return None, None


def read_process_identity(pid: int, proc_root: Path = Path("/proc")) -> ProcessIdentity | None:
    """Read one process's identity; None for an invalid or unreadable PID."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    root = proc_root / str(pid)
    exe_path = _read_link(root / "exe")
    comm_raw = _read_text(root / "comm")
    comm = comm_raw.strip() if comm_raw else None
    start_time, parent_pid = _stat_start_time(pid, proc_root)
    try:
        uid: int | None = root.stat().st_uid
    except OSError:
        uid = None
    if exe_path is None and comm is None and start_time is None:
        return None
    if exe_path and exe_path.endswith(" (deleted)"):
        exe_path = exe_path[: -len(" (deleted)")]
    return ProcessIdentity(
        pid=pid,
        exe_path=exe_path or None,
        comm=comm or None,
        start_time=start_time,
        uid=uid,
        parent_pid=parent_pid,
    )


def _xdg_path(value: str | None, fallback: Path) -> Path:
    if value:
        candidate = Path(value)
        if candidate.is_absolute():
            return candidate
    return fallback


def data_dirs(env: Mapping[str, str] | None = None, home: Path | None = None) -> tuple[Path, ...]:
    """Application data roots in XDG precedence order, including container exports."""
    values = os.environ if env is None else env
    home_path = home or Path(values.get("HOME") or Path.home())
    data_home = _xdg_path(values.get("XDG_DATA_HOME"), home_path / ".local/share")
    raw_system = values.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share")
    roots = [data_home]
    # The XDG spec says relative entries are invalid and must be ignored.
    roots.extend(Path(part) for part in raw_system.split(":") if part and Path(part).is_absolute())
    # Flatpak and Snap export desktop files outside the usual XDG dirs.
    roots.extend(
        [
            data_home / "flatpak/exports/share",
            Path("/var/lib/flatpak/exports/share"),
            Path("/var/lib/snapd/desktop"),
        ]
    )
    seen: list[Path] = []
    for root in roots:
        if root not in seen:
            seen.append(root)
    return tuple(seen)


def desktop_entry_id(applications_root: Path, path: Path) -> str:
    """The desktop file ID: path relative to applications/, '/' -> '-'."""
    relative = path.relative_to(applications_root).as_posix()
    return relative.replace("/", "-")


def parse_desktop_entry(text: str, desktop_id: str) -> DesktopEntry | None:
    """Parse the ``[Desktop Entry]`` group; None when it is not an application."""
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read_string(text)
    except configparser.Error:
        return None
    if not parser.has_section("Desktop Entry"):
        return None
    section = parser["Desktop Entry"]

    def value(key: str) -> str | None:
        for existing in section:
            if existing.casefold() == key.casefold():
                cleaned = section[existing].strip()
                return cleaned or None
        return None

    if (value("Type") or "Application") != "Application":
        return None
    return DesktopEntry(
        desktop_id=desktop_id,
        name=value("Name"),
        icon=value("Icon"),
        exec_line=value("Exec"),
        startup_wm_class=value("StartupWMClass"),
        no_display=(value("NoDisplay") or "").strip().lower() == "true",
    )


def _applications_root(data_root: Path) -> Path:
    return data_root / "applications"


def load_desktop_entries(roots: Iterable[Path], now: float | None = None) -> tuple[DesktopEntry, ...]:
    """Parse every application entry under the given data roots, with a TTL cache."""
    global _desktop_cache
    root_key = tuple(str(root) for root in roots)
    moment = time.monotonic() if now is None else now
    if _desktop_cache is not None:
        cached_roots, cached_at, cached_entries = _desktop_cache
        if cached_roots == root_key and moment - cached_at < _DESKTOP_CACHE_SECONDS:
            return cached_entries
    entries: list[DesktopEntry] = []
    seen: set[str] = set()
    for root in roots:
        applications = _applications_root(Path(root))
        try:
            paths = sorted(applications.rglob("*.desktop"))
        except OSError:
            continue
        for path in paths:
            try:
                desktop_id = desktop_entry_id(applications, path)
            except ValueError:
                continue
            # XDG precedence: the first file with an ID wins.
            if desktop_id in seen:
                continue
            text = _read_text(path)
            entry = parse_desktop_entry(text, desktop_id) if text is not None else None
            if entry is not None:
                seen.add(desktop_id)
                entries.append(entry)
    result = tuple(entries)
    _desktop_cache = (root_key, moment, result)
    return result


def _exec_program(exec_line: str | None) -> str | None:
    """The executable basename from a desktop Exec line."""
    if not exec_line:
        return None
    try:
        tokens = shlex.split(exec_line)
    except ValueError:
        return None
    for token in tokens:
        if token.startswith("%") or token.startswith("-"):
            continue
        if "=" in token and not token.startswith("/"):
            # env-style assignment before the command
            continue
        return Path(token).name
    return None


def _basename(path: str | None) -> str | None:
    return Path(path).name if path else None


def _entry_score(
    entry: DesktopEntry,
    app_id: str | None,
    wm_class: str | None,
    exe_name: str | None,
) -> int:
    app = (app_id or "").casefold()
    wm = (wm_class or "").casefold()
    exe = (exe_name or "").casefold()
    entry_app = entry.app_id.casefold()
    startup = (entry.startup_wm_class or "").casefold()
    program = (_exec_program(entry.exec_line) or "").casefold()
    score = 0
    if app and entry_app == app:
        score = max(score, 100)
    if wm and startup and startup == wm:
        score = max(score, 90)
    if exe and startup and startup == exe:
        score = max(score, 80)
    if exe and program and program == exe:
        score = max(score, 70)
    if wm and entry_app == wm:
        score = max(score, 60)
    if exe and entry_app == exe:
        score = max(score, 50)
    if wm and program and program == wm:
        score = max(score, 40)
    return score


def match_desktop_entry(
    app_id: str | None,
    wm_class: str | None,
    exe_path: str | None,
    entries: Iterable[DesktopEntry],
) -> DesktopEntry | None:
    """The unique best desktop entry, or None when nothing or several match."""
    exe_name = _basename(exe_path)
    scored: list[tuple[int, DesktopEntry]] = []
    for entry in entries:
        score = _entry_score(entry, app_id, wm_class, exe_name)
        if score:
            scored.append((score, entry))
    if not scored:
        return None
    best = max(score for score, _ in scored)
    winners = [entry for score, entry in scored if score == best]
    if len(winners) > 1:
        visible = [entry for entry in winners if not entry.no_display]
        if len(visible) != 1:
            return None
        return visible[0]
    return winners[0]


def _container_id(pid: int, env: Mapping[str, str], proc_root: Path) -> str | None:
    """Flatpak/Snap/AppImage ID for a process, when it has one."""
    root = proc_root / str(pid) / "root"
    flatpak_info = root / ".flatpak-info"
    if flatpak_info.exists():
        text = _read_text(flatpak_info, 64 * 1024)
        if text:
            for line in text.splitlines():
                if line.startswith("name="):
                    value = line.partition("=")[2].strip()
                    if value:
                        return value
    for key in ("FLATPAK_ID", "SNAP_INSTANCE_NAME", "SNAP_NAME"):
        value = (env.get(key) or "").strip()
        if value:
            return value
    appimage = (env.get("APPIMAGE") or "").strip()
    if appimage:
        return Path(appimage).name
    return None


def build_app_identity(
    app_id: str,
    process: ProcessIdentity | None,
    container_id: str | None,
    entries: Iterable[DesktopEntry],
) -> LinuxAppIdentity:
    """Combine window class, process identity, container and desktop entries."""
    wm_class = (app_id or "").strip() or None
    exe_path = process.exe_path if process is not None else None
    entry = match_desktop_entry(
        app_id=container_id or wm_class,
        wm_class=wm_class,
        exe_path=exe_path,
        entries=entries,
    )
    bundle_id: str | None = None
    if container_id:
        bundle_id = container_id
    elif entry is not None:
        bundle_id = entry.app_id
    elif exe_path:
        bundle_id = exe_path.lower()
    comm = process.comm if process is not None else None
    app_name = (
        (entry.name if entry is not None else None)
        or comm
        or wm_class
        or "Unavailable"
    )
    return LinuxAppIdentity(
        app_name=app_name,
        bundle_id=bundle_id,
        exe_path=exe_path,
        desktop_id=entry.desktop_id if entry is not None else None,
        icon_name=entry.icon if entry is not None else None,
    )


def _process_environment(pid: int, proc_root: Path) -> dict[str, str]:
    raw = _read_text(proc_root / str(pid) / "environ")
    if not raw:
        return {}
    values: dict[str, str] = {}
    for item in raw.split("\x00"):
        key, separator, value = item.partition("=")
        if separator and key:
            values[key] = value
    return values


def resolve_app_identity(
    app_id: str,
    pid: int | None,
    env: Mapping[str, str] | None = None,
    entries: Iterable[DesktopEntry] | None = None,
    proc_root: Path = Path("/proc"),
) -> LinuxAppIdentity:
    """Resolve identity for one captured window, bounded and same-user only."""
    values = os.environ if env is None else env
    process = read_process_identity(pid, proc_root) if pid else None
    if process is not None and process.uid is not None and process.uid != os.getuid():
        # Another user's window: never read its environment or claim its app.
        return LinuxAppIdentity(app_name=app_id or "Unavailable", bundle_id=None)
    container_id = _container_id(pid, values, proc_root) if pid else None
    if entries is None:
        entries = load_desktop_entries(data_dirs(values))
    return build_app_identity(app_id, process, container_id, entries)
