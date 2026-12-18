"""Sway (and i3-IPC-compatible) focused-window capture.

Sway exposes its layout over a UNIX socket named by ``SWAYSOCK``. The wire
protocol is i3's: a 14-byte header (``i3-ipc``, native-endian payload length,
message type) followed by JSON. ``GET_TREE`` returns every container with a
``focused`` flag, ``pid``, ``app_id`` (Wayland) or ``window_properties.class``
(XWayland), a title and a rectangle.

Only the socket is a boundary; tree parsing is pure and tested with fixtures.
"""

from __future__ import annotations

import json
import os
import socket
import struct
from pathlib import Path
from typing import Callable, Iterable, Mapping

from app.tracker.linux_browser import OsWindow

__all__ = ["list_windows", "parse_sway_tree", "read_focused_window", "sway_socket"]

_IPC_MAGIC = b"i3-ipc"
_HEADER = struct.Struct("=6sII")
_GET_TREE = 4
_MAX_REPLY_BYTES = 16 * 1024 * 1024
_WINDOW_TYPES = frozenset({"con", "floating_con"})


def sway_socket(env: Mapping[str, str] | None = None) -> Path | None:
    values = os.environ if env is None else env
    raw = values.get("SWAYSOCK")
    return Path(raw) if raw else None


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _node_window(node: Mapping[str, object]) -> OsWindow | None:
    if node.get("type") not in _WINDOW_TYPES:
        return None
    properties = node.get("window_properties")
    properties = properties if isinstance(properties, dict) else {}
    app_name = _text(node.get("app_id")) or _text(properties.get("class"))
    pid = _int(node.get("pid"))
    title = _text(node.get("name")) or _text(properties.get("title"))
    window_id = _int(node.get("id"))
    if window_id is None or (app_name is None and pid is None):
        return None
    rect = node.get("rect")
    rect = rect if isinstance(rect, dict) else {}
    return OsWindow(
        window_id=str(window_id),
        title=title,
        pid=pid if pid and pid > 0 else None,
        width=_int(rect.get("width")),
        height=_int(rect.get("height")),
        left=_int(rect.get("x")),
        top=_int(rect.get("y")),
        app_name=app_name,
    )


def _walk(node: object) -> Iterable[Mapping[str, object]]:
    if not isinstance(node, dict):
        return
    yield node
    for key in ("nodes", "floating_nodes"):
        children = node.get(key)
        if isinstance(children, list):
            for child in children:
                yield from _walk(child)


def parse_sway_tree(payload: object) -> list[OsWindow]:
    """Every window container in a GET_TREE reply, focused or not."""
    windows: list[OsWindow] = []
    for node in _walk(payload):
        window = _node_window(node)
        if window is not None:
            windows.append(window)
    return windows


def _ipc_request(
    socket_path: Path,
    message_type: int = _GET_TREE,
    timeout: float = 1.0,
) -> object | None:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(timeout)
            connection.connect(str(socket_path))
            connection.sendall(_HEADER.pack(_IPC_MAGIC, 0, message_type))
            header = _read_exact(connection, _HEADER.size)
            if header is None:
                return None
            magic, length, _reply_type = _HEADER.unpack(header)
            if magic != _IPC_MAGIC or length > _MAX_REPLY_BYTES:
                return None
            body = _read_exact(connection, length)
            if body is None:
                return None
            return json.loads(body)
    except (OSError, ValueError):
        return None


def _read_exact(connection: socket.socket, size: int) -> bytes | None:
    data = bytearray()
    while len(data) < size:
        chunk = connection.recv(size - len(data))
        if not chunk:
            return None
        data.extend(chunk)
    return bytes(data)


def _tree(
    env: Mapping[str, str] | None,
    request: Callable[[Path, int], object | None],
) -> tuple[object | None, str | None]:
    path = sway_socket(env)
    if path is None:
        return None, "No Sway socket is available for this session."
    tree = request(path, _GET_TREE)
    if tree is None:
        return None, "Sway did not return a readable window tree."
    return tree, None


def read_focused_window(
    env: Mapping[str, str] | None = None,
    request: Callable[[Path, int], object | None] = _ipc_request,
) -> tuple[OsWindow | None, str | None]:
    tree, error = _tree(env, request)
    if tree is None:
        return None, error
    for node in _walk(tree):
        if node.get("focused") is True:
            window = _node_window(node)
            if window is not None:
                return window, None
    return None, "Sway reports no focused window."


def list_windows(
    pid: int | None = None,
    env: Mapping[str, str] | None = None,
    request: Callable[[Path, int], object | None] = _ipc_request,
) -> list[OsWindow] | None:
    tree, _error = _tree(env, request)
    if tree is None:
        return None
    windows = parse_sway_tree(tree)
    return [window for window in windows if pid is None or window.pid == pid]
