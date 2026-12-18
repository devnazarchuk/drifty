"""niri focused-window capture over its JSON IPC socket.

``NIRI_SOCKET`` names a UNIX socket that accepts one JSON request per line and
returns one JSON reply, e.g. ``"FocusedWindow"`` ->
``{"Ok":{"FocusedWindow":{"id":12,"title":"...","app_id":"...","pid":1234}}}``.
``"Windows"`` returns the whole list for uniqueness checks.

The socket is the only boundary; payload parsing is pure.
"""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from typing import Callable, Iterable, Mapping

from app.tracker.linux_browser import OsWindow

__all__ = [
    "list_windows",
    "niri_socket",
    "parse_niri_window",
    "parse_niri_windows",
    "read_focused_window",
]

_MAX_REPLY_BYTES = 16 * 1024 * 1024


def niri_socket(env: Mapping[str, str] | None = None) -> Path | None:
    values = os.environ if env is None else env
    raw = values.get("NIRI_SOCKET")
    return Path(raw) if raw else None


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def parse_niri_window(payload: object) -> OsWindow | None:
    """Map one niri Window object onto the shared shape."""
    if not isinstance(payload, dict):
        return None
    window_id = _int(payload.get("id"))
    if window_id is None:
        return None
    app_name = _text(payload.get("app_id"))
    title = _text(payload.get("title"))
    pid = _int(payload.get("pid"))
    if app_name is None and pid is None:
        return None
    layout = payload.get("layout")
    layout = layout if isinstance(layout, dict) else {}
    size = layout.get("window_size")
    width = height = None
    if (
        isinstance(size, list)
        and len(size) == 2
        and all(isinstance(value, int) and not isinstance(value, bool) for value in size)
    ):
        width, height = size
    return OsWindow(
        window_id=str(window_id),
        title=title,
        pid=pid if pid and pid > 0 else None,
        width=width,
        height=height,
        # niri does not expose a global window position to clients.
        left=None,
        top=None,
        app_name=app_name,
    )


def parse_niri_windows(payload: object) -> list[OsWindow]:
    if not isinstance(payload, list):
        return []
    return [
        window
        for item in payload
        if (window := parse_niri_window(item)) is not None
    ]


def _request(socket_path: Path, message: str, timeout: float = 1.0) -> object | None:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(timeout)
            connection.connect(str(socket_path))
            connection.sendall((json.dumps(message) + "\n").encode("utf-8"))
            data = bytearray()
            while b"\n" not in data and len(data) <= _MAX_REPLY_BYTES:
                chunk = connection.recv(4096)
                if not chunk:
                    break
                data.extend(chunk)
    except OSError:
        return None
    if len(data) > _MAX_REPLY_BYTES:
        return None
    try:
        return json.loads(bytes(data).decode("utf-8"))
    except (UnicodeError, ValueError):
        return None


def _ok(reply: object, key: str) -> object | None:
    if not isinstance(reply, dict):
        return None
    value = reply.get("Ok")
    if not isinstance(value, dict) or key not in value:
        return None
    return value[key]


def read_focused_window(
    env: Mapping[str, str] | None = None,
    request: Callable[[Path, str], object | None] = _request,
) -> tuple[OsWindow | None, str | None]:
    path = niri_socket(env)
    if path is None:
        return None, "No niri socket is available for this session."
    reply = request(path, "FocusedWindow")
    if reply is None:
        return None, "niri did not return a readable focused window."
    focused = _ok(reply, "FocusedWindow")
    if focused is None:
        return None, "niri reports no focused window."
    window = parse_niri_window(focused)
    if window is None:
        return None, "niri's focused window has no readable identity."
    return window, None


def list_windows(
    pid: int | None = None,
    env: Mapping[str, str] | None = None,
    request: Callable[[Path, str], object | None] = _request,
) -> list[OsWindow] | None:
    path = niri_socket(env)
    if path is None:
        return None
    reply = request(path, "Windows")
    if reply is None:
        return None
    windows = parse_niri_windows(_ok(reply, "Windows"))
    return [window for window in windows if pid is None or window.pid == pid]
