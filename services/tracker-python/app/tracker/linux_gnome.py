"""Read the focused window from Drifty's GNOME Shell extension.

GNOME exposes no focused-window API to ordinary clients. The bundled
extension (``src-tauri/linux/gnome-extension``) writes a small JSON state file
to the private runtime directory on focus changes and every few seconds. This
module validates ownership, mode, schema and freshness before trusting it.

No extension means no state: the caller reports an actionable unavailable
snapshot rather than guessing from XWayland.
"""

from __future__ import annotations

import json
import os
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping

from app.tracker.linux_browser import OsWindow

__all__ = ["gnome_state_path", "parse_gnome_state", "read_gnome_state"]

STATE_NAME = "gnome-window.json"
MAX_STATE_BYTES = 64 * 1024
MAX_AGE_SECONDS = 20.0


def gnome_state_path(env: Mapping[str, str] | None = None) -> Path | None:
    values = os.environ if env is None else env
    override = values.get("DRIFTY_GNOME_WINDOW_STATE")
    if override:
        return Path(override)
    runtime = values.get("XDG_RUNTIME_DIR")
    if runtime and Path(runtime).is_absolute():
        return Path(runtime) / "drifty" / STATE_NAME
    return None


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _window(payload: object) -> OsWindow | None:
    if not isinstance(payload, dict):
        return None
    window_id = _int(payload.get("id"))
    if window_id is None:
        return None
    app_name = _text(payload.get("wmClass")) or _text(payload.get("wmClassInstance"))
    pid = _int(payload.get("pid"))
    if app_name is None and pid is None:
        return None
    bounds = payload.get("bounds")
    bounds = bounds if isinstance(bounds, dict) else {}
    width = _int(bounds.get("width"))
    height = _int(bounds.get("height"))
    left = _int(bounds.get("left"))
    top = _int(bounds.get("top"))
    return OsWindow(
        window_id=str(window_id),
        title=_text(payload.get("title")),
        pid=pid if pid and pid > 0 else None,
        width=width,
        height=height,
        left=left,
        top=top,
        app_name=app_name,
    )


def _fresh(updated_at: object, now: datetime) -> bool:
    if not isinstance(updated_at, str) or len(updated_at) > 64:
        return False
    try:
        moment = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    if moment.tzinfo is None:
        return False
    age = (now - moment).total_seconds()
    return -5.0 <= age <= MAX_AGE_SECONDS


def parse_gnome_state(
    payload: object,
    now: datetime | None = None,
) -> tuple[OsWindow | None, list[OsWindow]] | None:
    """(focused, same-process windows) or None when the state is invalid."""
    if not isinstance(payload, dict) or payload.get("version") != 1:
        return None
    if not _fresh(payload.get("updatedAt"), now or datetime.now(timezone.utc)):
        return None
    raw_windows = payload.get("windows")
    if not isinstance(raw_windows, list):
        return None
    windows = [
        window
        for item in raw_windows[:256]
        if (window := _window(item)) is not None
    ]
    focused_raw = payload.get("focused")
    focused = _window(focused_raw) if focused_raw is not None else None
    return focused, windows


def read_gnome_state(
    path: Path | None = None,
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> tuple[OsWindow | None, list[OsWindow], str | None]:
    """Read and validate the extension state; the error explains a refusal."""
    resolved = path or gnome_state_path(env)
    if resolved is None:
        return None, [], "No GNOME extension state directory is available."
    try:
        info = resolved.lstat()
    except OSError:
        return None, [], (
            "The Drifty GNOME extension is not installed or not running. Install "
            "it from the app's Linux integration and enable it in GNOME."
        )
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        return None, [], "The GNOME extension state file is not owned by this user."
    if info.st_mode & 0o077 or info.st_size > MAX_STATE_BYTES:
        return None, [], "The GNOME extension state file has unsafe permissions or size."
    try:
        payload = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None, [], "The GNOME extension state is unreadable."
    parsed = parse_gnome_state(payload, now=now)
    if parsed is None:
        return None, [], "The GNOME extension state is stale or invalid."
    focused, windows = parsed
    if focused is None:
        return None, windows, "GNOME reports no focused window."
    return focused, windows, None
