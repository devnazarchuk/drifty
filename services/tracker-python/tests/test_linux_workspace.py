from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from app.tracker import linux_workspace, platform_workspace
from app.tracker.browser_automation import BrowserMetadata
from app.tracker.capture_contract import LINUX_SESSION_LOCKED
from app.tracker.linux_browser import BrowserAssociation
from app.tracker.linux_identity import LinuxAppIdentity
from app.tracker.linux_workspace import (
    LinuxWindow,
    browser_display_name,
    build_snapshot,
    parse_hyprland_activewindow,
    parse_locked_hint,
    parse_wm_class,
    parse_x11_text,
    process_name,
    read_hyprland_window,
    read_session_locked,
    read_x11_window,
    select_backend,
    session_kind,
)


class BackendSelectionTests(unittest.TestCase):
    def test_hyprland_wins_over_x11(self) -> None:
        env = {"HYPRLAND_INSTANCE_SIGNATURE": "sig", "DISPLAY": ":0"}
        self.assertEqual(select_backend(env), "hyprland")

    def test_x11_when_only_display_is_set(self) -> None:
        self.assertEqual(select_backend({"DISPLAY": ":0"}), "x11")

    def test_unavailable_without_a_session(self) -> None:
        self.assertEqual(select_backend({}), "unavailable")

    def test_wayland_with_display_never_selects_x11(self) -> None:
        # XWayland exports DISPLAY in every Wayland session. Reading it would
        # attribute native Wayland windows to whatever X11 window is left.
        env = {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-1", "DISPLAY": ":0"}
        self.assertEqual(select_backend(env), "unavailable")

    def test_wayland_display_wins_over_a_stale_x11_session_type(self) -> None:
        env = {"XDG_SESSION_TYPE": "x11", "WAYLAND_DISPLAY": "wayland-1", "DISPLAY": ":0"}
        self.assertEqual(session_kind(env), "wayland")
        self.assertEqual(select_backend(env), "unavailable")

    def test_hyprland_is_selected_in_a_wayland_session(self) -> None:
        env = {
            "XDG_SESSION_TYPE": "wayland",
            "WAYLAND_DISPLAY": "wayland-1",
            "DISPLAY": ":0",
            "HYPRLAND_INSTANCE_SIGNATURE": "sig",
        }
        self.assertEqual(select_backend(env), "hyprland")

    def test_explicit_x11_session_uses_ewmh(self) -> None:
        env = {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}
        self.assertEqual(session_kind(env), "x11")
        self.assertEqual(select_backend(env), "x11")

    def test_tty_session_is_unavailable(self) -> None:
        env = {"XDG_SESSION_TYPE": "tty"}
        self.assertEqual(session_kind(env), "unknown")
        self.assertEqual(select_backend(env), "unavailable")


class HyprlandParsingTests(unittest.TestCase):
    def test_maps_the_active_window(self) -> None:
        window = parse_hyprland_activewindow(
            {"class": "firefox", "title": "Docs - Firefox", "pid": 42}
        )
        self.assertEqual(window, LinuxWindow("firefox", "Docs - Firefox", 42, "hyprland"))

    def test_falls_back_to_initial_class(self) -> None:
        window = parse_hyprland_activewindow({"class": "", "initialClass": "kitty", "title": "~"})
        self.assertEqual(window.app_name, "kitty")

    def test_rejects_a_missing_identity(self) -> None:
        self.assertIsNone(parse_hyprland_activewindow({"class": "", "title": "?"}))
        self.assertIsNone(parse_hyprland_activewindow("not a window"))
        self.assertIsNone(parse_hyprland_activewindow([]))

    def test_ignores_an_invalid_pid(self) -> None:
        window = parse_hyprland_activewindow({"class": "kitty", "pid": -1})
        self.assertIsNotNone(window)
        self.assertIsNone(window.pid)

    def test_uses_the_process_name_when_the_class_is_missing(self) -> None:
        with patch.object(linux_workspace, "process_name", return_value="hyprland-helper"):
            window = parse_hyprland_activewindow({"title": "Hello", "pid": 7})
        self.assertEqual(window.app_name, "hyprland-helper")


class HyprlandReadTests(unittest.TestCase):
    @staticmethod
    def _run(stdout: str = "", returncode: int = 0):
        def run(*args, **kwargs):
            return subprocess.CompletedProcess(args=args[0], returncode=returncode, stdout=stdout, stderr="")

        return run

    def test_reads_json_from_hyprctl(self) -> None:
        window, error = read_hyprland_window(self._run('{"class": "kitty", "title": "shell", "pid": 3}'))
        self.assertIsNone(error)
        self.assertEqual(window.app_name, "kitty")

    def test_reports_a_failed_hyprctl(self) -> None:
        window, error = read_hyprland_window(self._run(returncode=2))
        self.assertIsNone(window)
        self.assertIn("exited with 2", error)

    def test_reports_unreadable_json(self) -> None:
        window, error = read_hyprland_window(self._run("not json"))
        self.assertIsNone(window)
        self.assertIn("unreadable JSON", error)

    def test_reports_a_missing_hyprctl(self) -> None:
        def run(*args, **kwargs):
            raise FileNotFoundError("hyprctl")

        window, error = read_hyprland_window(run)
        self.assertIsNone(window)
        self.assertIn("unavailable", error)

    def test_reports_no_active_window(self) -> None:
        window, error = read_hyprland_window(self._run("{}"))
        self.assertIsNone(window)
        self.assertIn("no readable active window", error)


class X11ParsingTests(unittest.TestCase):
    def test_reads_the_class_not_the_instance(self) -> None:
        self.assertEqual(parse_wm_class(b"Navigator\x00firefox\x00"), "firefox")

    def test_accepts_a_single_wm_class_part(self) -> None:
        self.assertEqual(parse_wm_class(b"kitty\x00"), "kitty")

    def test_rejects_empty_wm_class(self) -> None:
        self.assertIsNone(parse_wm_class(None))
        self.assertIsNone(parse_wm_class(b"\x00\x00"))

    def test_decodes_a_title(self) -> None:
        self.assertEqual(parse_x11_text(b"Project Plan\x00"), "Project Plan")

    def test_replaces_undecodable_title_bytes(self) -> None:
        self.assertEqual(parse_x11_text(b"bad\xff\x00"), "bad\ufffd")

    def test_rejects_empty_title(self) -> None:
        self.assertIsNone(parse_x11_text(b"\x00"))
        self.assertIsNone(parse_x11_text(None))


class FakeX11Display:
    root = 1

    def __init__(self, active: list[int], texts: dict[str, bytes], pids: list[int]) -> None:
        self.active = active
        self.texts = texts
        self.pids = pids
        self.closed = False

    def cardinals(self, window: int, name: str, count: int = 1) -> list[int]:
        if name == "_NET_ACTIVE_WINDOW":
            return self.active
        if name == "_NET_WM_PID":
            return self.pids
        return []

    def text(self, window: int, name: str) -> bytes | None:
        return self.texts.get(name)

    def close(self) -> None:
        self.closed = True


class X11ReadTests(unittest.TestCase):
    def test_reads_the_active_window(self) -> None:
        display = FakeX11Display(
            [42],
            {"WM_CLASS": b"Navigator\x00firefox\x00", "_NET_WM_NAME": b"Docs\x00"},
            [1234],
        )
        window, error = read_x11_window(display)
        self.assertIsNone(error)
        self.assertEqual(window, LinuxWindow("firefox", "Docs", 1234, "x11-ewmh", "0x2a"))
        self.assertFalse(display.closed)

    def test_reports_no_active_window(self) -> None:
        window, error = read_x11_window(FakeX11Display([], {}, []))
        self.assertIsNone(window)
        self.assertIn("no active window", error)

    def test_falls_back_to_the_process_name(self) -> None:
        display = FakeX11Display([42], {}, [99])
        with patch.object(linux_workspace, "process_name", return_value="kitty"):
            window, error = read_x11_window(display)
        self.assertIsNone(error)
        self.assertEqual(window.app_name, "kitty")

    def test_reports_a_window_without_identity(self) -> None:
        window, error = read_x11_window(FakeX11Display([42], {}, []))
        self.assertIsNone(window)
        self.assertIn("no readable app identity", error)


class ProcessNameTests(unittest.TestCase):
    def test_reads_the_current_process(self) -> None:
        self.assertTrue(process_name(os.getpid()))

    def test_rejects_missing_pids(self) -> None:
        self.assertIsNone(process_name(None))
        self.assertIsNone(process_name(0))
        self.assertIsNone(process_name(-5))
        self.assertIsNone(process_name(2**31))


class SnapshotTests(unittest.TestCase):
    def test_an_unavailable_capture_stays_honest(self) -> None:
        snapshot = build_snapshot(None, "2026-12-13T10:00:00+00:00", "No session.")
        self.assertEqual(snapshot.app_name, "Unavailable")
        self.assertEqual(snapshot.source, "unknown")
        self.assertEqual(snapshot.frontmost_capture_source, "unavailable")
        self.assertEqual(snapshot.frontmost_capture_error, "No session.")

    def test_a_plain_app_window(self) -> None:
        snapshot = build_snapshot(LinuxWindow("kitty", "shell", 1, "hyprland"), "2026-12-13T10:00:00+00:00")
        self.assertEqual(snapshot.app_name, "kitty")
        self.assertEqual(snapshot.source, "hyprland")
        self.assertEqual(snapshot.frontmost_capture_source, "hyprland")
        self.assertIsNone(snapshot.browser_name)
        self.assertEqual(snapshot.browser_automation_status, "not_applicable")

    def test_a_browser_window_is_named_but_has_no_page_context_yet(self) -> None:
        snapshot = build_snapshot(LinuxWindow("firefox", "Docs", 1, "x11-ewmh"))
        self.assertEqual(snapshot.browser_name, "Firefox")
        self.assertEqual(snapshot.browser_automation_status, "unavailable")
        self.assertIsNotNone(snapshot.browser_automation_error)

    @staticmethod
    def _identity() -> LinuxAppIdentity:
        return LinuxAppIdentity(app_name="Firefox", bundle_id="org.mozilla.firefox")

    def test_an_associated_browser_tab_fills_the_shared_site_fields(self) -> None:
        metadata = BrowserMetadata(
            browser_name="Firefox",
            site_domain="example.com",
            site_title="Docs",
            site_url="https://www.example.com/docs",
            match_state="linux-bridge-window",
            browser_automation_status="granted",
        )
        snapshot = build_snapshot(
            LinuxWindow("firefox", "Docs — Mozilla Firefox", 1235, "hyprland", "0x1"),
            "2026-12-17T10:00:00+00:00",
            None,
            metadata,
            self._identity(),
            None,
            0.8,
        )
        self.assertEqual(snapshot.browser_name, "Firefox")
        self.assertEqual(snapshot.site_domain, "example.com")
        self.assertEqual(snapshot.site_title, "Docs")
        self.assertEqual(snapshot.site_url, "https://www.example.com/docs")
        self.assertEqual(snapshot.site_source, "browser-extension")
        self.assertEqual(snapshot.browser_automation_status, "granted")
        self.assertEqual(snapshot.capture_confidence, 0.8)

    def test_browser_metadata_cannot_label_a_non_browser_window(self) -> None:
        metadata = BrowserMetadata(
            browser_name="Firefox", site_url="https://example.com",
            browser_automation_status="granted",
        )
        snapshot = build_snapshot(
            LinuxWindow("kitty", "shell", 1, "hyprland"), None, None, metadata,
        )
        self.assertIsNone(snapshot.site_url)
        self.assertEqual(snapshot.browser_automation_status, "not_applicable")

    def test_a_private_association_is_recorded_as_private(self) -> None:
        metadata = BrowserMetadata(
            browser_name="Firefox", private_window=True, browser_automation_status="granted",
        )
        snapshot = build_snapshot(
            LinuxWindow("firefox", "Private Browsing", 1235, "hyprland", "0x1"),
            None, None, metadata, self._identity(), True, 0.8,
        )
        self.assertTrue(snapshot.private_window)
        self.assertIsNone(snapshot.site_url)

    def test_current_snapshot_associates_only_browser_windows(self) -> None:
        window = LinuxWindow("firefox", "Docs — Mozilla Firefox", 1235, "hyprland", "0x1")
        metadata = BrowserMetadata(
            browser_name="Firefox", site_url="https://example.com",
            browser_automation_status="granted",
        )
        association = BrowserAssociation(metadata=metadata, private=False, confidence=0.8)
        with (
            patch.object(linux_workspace, "read_session_locked", return_value=False),
            patch.object(linux_workspace, "select_backend", return_value="hyprland"),
            patch.object(linux_workspace, "read_hyprland_window", return_value=(window, None)),
            patch.object(linux_workspace, "resolve_app_identity", return_value=self._identity()),
            patch.object(
                linux_workspace.linux_browser, "load_bridge_snapshots", return_value={1235: object()}
            ),
            patch.object(
                linux_workspace.linux_browser, "associate_browser", return_value=association
            ) as associate,
        ):
            snapshot = linux_workspace.current_snapshot()
        self.assertEqual(associate.call_args.kwargs["window_class"], "firefox")
        self.assertEqual(associate.call_args.kwargs["window_id"], "0x1")
        self.assertEqual(snapshot.site_url, "https://example.com")

    def test_a_focus_change_discards_the_browser_association(self) -> None:
        first = LinuxWindow("firefox", "Docs — Mozilla Firefox", 1235, "hyprland", "0x1")
        second = LinuxWindow("kitty", "shell", 999, "hyprland", "0x2")
        metadata = BrowserMetadata(
            browser_name="Firefox", site_url="https://example.com",
            browser_automation_status="granted",
        )
        association = BrowserAssociation(metadata=metadata, private=False, confidence=0.8)
        with (
            patch.object(linux_workspace, "read_session_locked", return_value=False),
            patch.object(linux_workspace, "select_backend", return_value="hyprland"),
            patch.object(
                linux_workspace, "_read_window", side_effect=[(first, None), (second, None)]
            ),
            patch.object(linux_workspace, "resolve_app_identity", return_value=self._identity()),
            patch.object(
                linux_workspace.linux_browser, "load_bridge_snapshots", return_value={1235: object()}
            ),
            patch.object(
                linux_workspace.linux_browser, "associate_browser", return_value=association
            ),
        ):
            snapshot = linux_workspace.current_snapshot()
        self.assertIsNone(snapshot.site_url)
        self.assertEqual(snapshot.browser_name, "Firefox")

    def test_current_snapshot_skips_the_bridge_for_non_browsers(self) -> None:
        window = LinuxWindow("kitty", "shell", 1235, "hyprland", "0x1")
        with (
            patch.object(linux_workspace, "read_session_locked", return_value=False),
            patch.object(linux_workspace, "select_backend", return_value="hyprland"),
            patch.object(linux_workspace, "read_hyprland_window", return_value=(window, None)),
            patch.object(linux_workspace, "resolve_app_identity", return_value=self._identity()),
            patch.object(linux_workspace.linux_browser, "load_bridge_snapshots") as load,
        ):
            linux_workspace.current_snapshot()
        load.assert_not_called()


class BrowserNameTests(unittest.TestCase):
    def test_maps_known_browser_classes(self) -> None:
        self.assertEqual(browser_display_name("firefox"), "Firefox")
        self.assertEqual(browser_display_name("Brave-Browser"), "Brave Browser")

    def test_leaves_other_apps_alone(self) -> None:
        self.assertIsNone(browser_display_name("org.gnome.Nautilus"))
        self.assertIsNone(browser_display_name(None))


class SessionLockTests(unittest.TestCase):
    def test_reads_the_tristate_hint(self) -> None:
        for raw, expected in (
            ("yes\n", True), ("true", True), ("1", True),
            ("no\n", False), ("false", False), ("0", False),
            ("", None), ("maybe", None), (None, None),
        ):
            self.assertEqual(parse_locked_hint(raw), expected, raw)

    @staticmethod
    def _run(stdout: str = "", returncode: int = 0):
        def run(*args, **kwargs):
            return subprocess.CompletedProcess(args=args[0], returncode=returncode, stdout=stdout, stderr="")

        return run

    def test_asks_logind_for_the_session_hint(self) -> None:
        self.assertTrue(read_session_locked(self._run("yes\n"), {"XDG_SESSION_ID": "2"}))
        self.assertFalse(read_session_locked(self._run("no\n"), {"XDG_SESSION_ID": "2"}))

    def test_without_a_session_id_nothing_is_probed(self) -> None:
        def run(*args, **kwargs):
            raise AssertionError("must not run loginctl")

        self.assertIsNone(read_session_locked(run, {}))

    def test_a_failed_probe_is_unknown_not_unlocked(self) -> None:
        self.assertIsNone(read_session_locked(self._run(returncode=1), {"XDG_SESSION_ID": "2"}))

        def missing(*args, **kwargs):
            raise FileNotFoundError("loginctl")

        self.assertIsNone(read_session_locked(missing, {"XDG_SESSION_ID": "2"}))

    def test_a_locked_session_is_a_capture_boundary(self) -> None:
        with (
            patch.object(linux_workspace, "read_session_locked", return_value=True),
            patch.object(linux_workspace, "read_hyprland_window") as hyprland,
        ):
            snapshot = linux_workspace.current_snapshot()
        hyprland.assert_not_called()
        self.assertEqual(snapshot.app_name, "Unavailable")
        self.assertEqual(snapshot.frontmost_capture_error, LINUX_SESSION_LOCKED)

    def test_unsupported_wayland_compositor_never_reads_x11(self) -> None:
        with (
            patch.object(linux_workspace, "read_session_locked", return_value=False),
            patch.object(linux_workspace, "select_backend", return_value="unavailable"),
            patch.object(linux_workspace, "session_kind", return_value="wayland"),
            patch.object(linux_workspace, "read_x11_window") as x11,
            patch.object(linux_workspace, "read_hyprland_window") as hyprland,
        ):
            snapshot = linux_workspace.current_snapshot()
        x11.assert_not_called()
        hyprland.assert_not_called()
        self.assertEqual(snapshot.app_name, "Unavailable")
        self.assertIn("Hyprland", snapshot.frontmost_capture_error or "")


class PlatformDispatchTests(unittest.TestCase):
    def test_linux_uses_linux_capture(self) -> None:
        sentinel = object()
        with (
            patch.object(platform_workspace.sys, "platform", "linux"),
            patch("app.tracker.linux_workspace.current_snapshot", return_value=sentinel) as linux_capture,
        ):
            result = platform_workspace.current_snapshot(include_system_transient=False)
        self.assertIs(result, sentinel)
        linux_capture.assert_called_once_with(include_system_transient=False)


if __name__ == "__main__":
    unittest.main()
