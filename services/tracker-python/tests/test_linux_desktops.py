from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from app.tracker import linux_gnome, linux_niri, linux_sway
from app.tracker.linux_workspace import select_backend

SWAY_TREE = {
    "type": "root",
    "focused": False,
    "nodes": [
        {
            "type": "output",
            "name": "eDP-1",
            "nodes": [
                {
                    "type": "workspace",
                    "name": "1",
                    "focused": False,
                    "nodes": [
                        {
                            "type": "con", "id": 10, "focused": True,
                            "name": "Docs - Firefox", "app_id": "firefox", "pid": 1234,
                            "rect": {"x": 0, "y": 0, "width": 1200, "height": 800},
                            "nodes": [], "floating_nodes": [],
                        },
                        {
                            "type": "con", "id": 11, "focused": False,
                            "name": "Other", "app_id": "firefox", "pid": 1234,
                            "rect": {"x": 10, "y": 10, "width": 900, "height": 700},
                            "nodes": [], "floating_nodes": [],
                        },
                    ],
                }
            ],
        }
    ],
}


class SwayTests(unittest.TestCase):
    def test_parses_every_window(self) -> None:
        windows = linux_sway.parse_sway_tree(SWAY_TREE)
        self.assertEqual([window.window_id for window in windows], ["10", "11"])
        self.assertEqual(windows[0].app_name, "firefox")
        self.assertEqual(windows[0].width, 1200)

    def test_focused_window(self) -> None:
        env = {"SWAYSOCK": "/run/user/1000/sway-ipc.sock"}
        window, error = linux_sway.read_focused_window(env, request=lambda _path, _kind: SWAY_TREE)
        self.assertIsNone(error)
        assert window is not None
        self.assertEqual(window.window_id, "10")
        self.assertEqual(window.pid, 1234)

    def test_a_focused_workspace_is_not_a_window(self) -> None:
        tree = {"type": "root", "focused": False, "nodes": [
            {"type": "workspace", "focused": True, "nodes": []}
        ]}
        window, error = linux_sway.read_focused_window(
            {"SWAYSOCK": "/tmp/sock"}, request=lambda _path, _kind: tree
        )
        self.assertIsNone(window)
        self.assertIn("no focused window", error or "")

    def test_no_socket_is_unavailable(self) -> None:
        window, error = linux_sway.read_focused_window({}, request=lambda _p, _k: SWAY_TREE)
        self.assertIsNone(window)
        self.assertIsNotNone(error)

    def test_unreadable_tree_is_unavailable(self) -> None:
        window, error = linux_sway.read_focused_window(
            {"SWAYSOCK": "/tmp/sock"}, request=lambda _p, _k: None
        )
        self.assertIsNone(window)
        self.assertIsNotNone(error)


NIRI_REPLY = {
    "Ok": {
        "FocusedWindow": {
            "id": 12, "title": "Docs", "app_id": "firefox", "pid": 1234,
            "layout": {"window_size": [1200, 800]},
        }
    }
}


class NiriTests(unittest.TestCase):
    def test_parses_a_window_with_size(self) -> None:
        window = linux_niri.parse_niri_window(NIRI_REPLY["Ok"]["FocusedWindow"])
        assert window is not None
        self.assertEqual(window.window_id, "12")
        self.assertEqual((window.width, window.height), (1200, 800))
        self.assertIsNone(window.left)

    def test_focused_window(self) -> None:
        window, error = linux_niri.read_focused_window(
            {"NIRI_SOCKET": "/run/user/1000/niri.sock"},
            request=lambda _path, message: NIRI_REPLY if message == "FocusedWindow" else None,
        )
        self.assertIsNone(error)
        assert window is not None
        self.assertEqual(window.app_name, "firefox")

    def test_no_focused_window(self) -> None:
        window, error = linux_niri.read_focused_window(
            {"NIRI_SOCKET": "/tmp/sock"},
            request=lambda _p, _m: {"Ok": {"FocusedWindow": None}},
        )
        self.assertIsNone(window)
        self.assertIn("no focused window", error or "")

    def test_an_error_reply_is_unavailable(self) -> None:
        window, error = linux_niri.read_focused_window(
            {"NIRI_SOCKET": "/tmp/sock"}, request=lambda _p, _m: {"Err": "no such request"}
        )
        self.assertIsNone(window)
        self.assertIsNotNone(error)

    def test_lists_and_filters_windows(self) -> None:
        reply = {"Ok": {"Windows": [
            {"id": 1, "app_id": "firefox", "pid": 1234, "layout": {"window_size": [10, 10]}},
            {"id": 2, "app_id": "kitty", "pid": 999, "layout": {}},
        ]}}
        windows = linux_niri.list_windows(
            pid=1234, env={"NIRI_SOCKET": "/tmp/sock"}, request=lambda _p, _m: reply
        )
        assert windows is not None
        self.assertEqual([window.window_id for window in windows], ["1"])


def gnome_payload(updated_at: str = "2026-12-18T10:00:00.000Z") -> dict:
    return {
        "version": 1,
        "updatedAt": updated_at,
        "focused": {
            "id": 5, "title": "Docs", "wmClass": "firefox", "wmClassInstance": "Navigator",
            "pid": 1234, "bounds": {"left": 10, "top": 20, "width": 1200, "height": 800},
        },
        "windows": [
            {"id": 5, "title": "Docs", "wmClass": "firefox", "pid": 1234,
             "bounds": {"left": 10, "top": 20, "width": 1200, "height": 800}},
            {"id": 6, "title": "Other", "wmClass": "firefox", "pid": 1234,
             "bounds": {"left": 30, "top": 40, "width": 900, "height": 700}},
        ],
    }


class GnomeTests(unittest.TestCase):
    NOW = datetime(2026, 12, 18, 10, 0, 5, tzinfo=timezone.utc)

    def test_parses_focused_and_same_process_windows(self) -> None:
        parsed = linux_gnome.parse_gnome_state(gnome_payload(), now=self.NOW)
        assert parsed is not None
        focused, windows = parsed
        assert focused is not None
        self.assertEqual(focused.window_id, "5")
        self.assertEqual(focused.app_name, "firefox")
        self.assertEqual(len(windows), 2)

    def test_rejects_stale_state(self) -> None:
        stale = datetime(2026, 12, 18, 10, 5, tzinfo=timezone.utc)
        self.assertIsNone(linux_gnome.parse_gnome_state(gnome_payload(), now=stale))

    def test_rejects_wrong_version_or_shape(self) -> None:
        self.assertIsNone(linux_gnome.parse_gnome_state({"version": 2}))
        self.assertIsNone(linux_gnome.parse_gnome_state("nope"))

    def test_reads_a_private_state_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "gnome-window.json"
            path.write_text(json.dumps(gnome_payload()), encoding="utf-8")
            path.chmod(0o600)
            focused, windows, error = linux_gnome.read_gnome_state(path=path, now=self.NOW)
            self.assertIsNone(error)
            assert focused is not None
            self.assertEqual(len(windows), 2)

    def test_refuses_an_unsafe_file_mode(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "gnome-window.json"
            path.write_text(json.dumps(gnome_payload()), encoding="utf-8")
            path.chmod(0o644)
            focused, _windows, error = linux_gnome.read_gnome_state(path=path, now=self.NOW)
            self.assertIsNone(focused)
            self.assertIn("permissions", error or "")

    def test_a_missing_file_names_the_extension(self) -> None:
        focused, _windows, error = linux_gnome.read_gnome_state(path=Path("/nonexistent/state.json"))
        self.assertIsNone(focused)
        self.assertIn("extension", error or "")


class BackendTests(unittest.TestCase):
    def test_sway_and_niri_are_selected_on_wayland(self) -> None:
        base = {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-1", "DISPLAY": ":0"}
        self.assertEqual(select_backend({**base, "SWAYSOCK": "/tmp/sway"}), "sway")
        self.assertEqual(select_backend({**base, "NIRI_SOCKET": "/tmp/niri"}), "niri")

    def test_gnome_is_selected_only_on_wayland(self) -> None:
        wayland = {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "w", "XDG_CURRENT_DESKTOP": "GNOME"}
        x11 = {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "GNOME"}
        self.assertEqual(select_backend(wayland), "gnome")
        self.assertEqual(select_backend(x11), "x11")

    def test_hyprland_still_wins(self) -> None:
        env = {"WAYLAND_DISPLAY": "w", "HYPRLAND_INSTANCE_SIGNATURE": "sig", "SWAYSOCK": "/tmp/s"}
        self.assertEqual(select_backend(env), "hyprland")


if __name__ == "__main__":
    unittest.main()
