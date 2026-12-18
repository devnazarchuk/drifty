from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from app.tracker import idle
from app.tracker.idle import parse_mutter_idle_seconds, parse_screensaver_dbus_idle_seconds


class MutterDbusParsingTests(unittest.TestCase):
    def test_parses_a_gdbus_uint64_reply_as_milliseconds(self) -> None:
        self.assertAlmostEqual(parse_mutter_idle_seconds("(uint64 1234,)\n"), 1.234)

    def test_rejects_unreadable_replies(self) -> None:
        for value in (None, "", "(uint32 5,)", "error: ServiceUnknown", "uint64"):
            self.assertIsNone(parse_mutter_idle_seconds(value), value)


class ScreensaverDbusParsingTests(unittest.TestCase):
    def test_parses_a_gdbus_uint32_reply(self) -> None:
        self.assertAlmostEqual(parse_screensaver_dbus_idle_seconds("(uint32 1234,)\n"), 1.234)

    def test_zero_is_a_valid_reading(self) -> None:
        self.assertEqual(parse_screensaver_dbus_idle_seconds("(uint32 0,)"), 0.0)

    def test_rejects_unreadable_replies(self) -> None:
        for value in (None, "", "(uint64 5,)", "error: ServiceUnknown", "uint32"):
            self.assertIsNone(parse_screensaver_dbus_idle_seconds(value), value)


class LinuxReaderSelectionTests(unittest.TestCase):
    def test_non_linux_has_no_reader(self) -> None:
        with (
            patch.object(idle.sys, "platform", "darwin"),
            patch.object(idle, "_make_x11_idle_reader") as x11,
            patch.object(idle, "_make_screensaver_dbus_reader") as dbus,
        ):
            self.assertIsNone(idle._make_linux_reader())
        x11.assert_not_called()
        dbus.assert_not_called()

    def test_x11_session_prefers_the_x11_reader(self) -> None:
        sentinel = object()
        with (
            patch.object(idle.sys, "platform", "linux"),
            patch.dict(idle.os.environ, {"DISPLAY": ":0"}, clear=True),
            patch.object(idle, "_make_x11_idle_reader", return_value=sentinel) as x11,
            patch.object(idle, "_make_screensaver_dbus_reader") as dbus,
        ):
            self.assertIs(idle._make_linux_reader(), sentinel)
        x11.assert_called_once_with()
        dbus.assert_not_called()

    def test_wayland_skips_the_xwayland_counter(self) -> None:
        sentinel = object()
        with (
            patch.object(idle.sys, "platform", "linux"),
            patch.dict(
                idle.os.environ,
                {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-1"},
                clear=True,
            ),
            patch.object(idle, "_make_x11_idle_reader") as x11,
            patch.object(idle, "_make_mutter_idle_reader", return_value=None),
            patch.object(idle, "_make_screensaver_dbus_reader", return_value=sentinel),
        ):
            self.assertIs(idle._make_linux_reader(), sentinel)
        x11.assert_not_called()

    def test_wayland_prefers_mutter_when_it_exists(self) -> None:
        sentinel = object()
        with (
            patch.object(idle.sys, "platform", "linux"),
            patch.dict(idle.os.environ, {"WAYLAND_DISPLAY": "wayland-1"}, clear=True),
            patch.object(idle, "_make_mutter_idle_reader", return_value=sentinel) as mutter,
            patch.object(idle, "_make_screensaver_dbus_reader") as screensaver,
        ):
            self.assertIs(idle._make_linux_reader(), sentinel)
        mutter.assert_called_once_with()
        screensaver.assert_not_called()

    def test_wayland_without_an_idle_service_is_unavailable(self) -> None:
        with (
            patch.object(idle.sys, "platform", "linux"),
            patch.dict(idle.os.environ, {"WAYLAND_DISPLAY": "wayland-1"}, clear=True),
            patch.object(idle, "_make_mutter_idle_reader", return_value=None),
            patch.object(idle, "_make_screensaver_dbus_reader", return_value=None),
        ):
            self.assertIsNone(idle._make_linux_reader())

    def test_falls_back_to_the_screensaver_service(self) -> None:
        sentinel = object()
        with (
            patch.object(idle.sys, "platform", "linux"),
            patch.dict(idle.os.environ, {"DISPLAY": ":0"}, clear=True),
            patch.object(idle, "_make_x11_idle_reader", return_value=None),
            patch.object(idle, "_make_screensaver_dbus_reader", return_value=sentinel),
        ):
            self.assertIs(idle._make_linux_reader(), sentinel)


class DbusCapabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        idle._DBUS_CAPABILITIES.clear()
        self._which = patch.object(idle.shutil, "which", return_value="/usr/bin/gdbus")
        self._which.start()
        self.addCleanup(self._which.stop)

    def tearDown(self) -> None:
        idle._DBUS_CAPABILITIES.clear()

    @staticmethod
    def _run(stdout: str = "", returncode: int = 0):
        def run(*args, **kwargs):
            import subprocess

            return subprocess.CompletedProcess(args=args[0], returncode=returncode, stdout=stdout, stderr="")

        return run

    def test_a_method_is_found_in_the_introspection(self) -> None:
        output = "interface org.freedesktop.ScreenSaver { methods: GetActive(); GetSessionIdleTime(); }"
        self.assertTrue(idle._dbus_method_available("d", "/p", "GetSessionIdleTime", run=self._run(output)))

    def test_a_missing_method_is_false(self) -> None:
        output = "interface org.freedesktop.ScreenSaver { methods: GetActive(); Inhibit(); }"
        self.assertFalse(idle._dbus_method_available("d", "/p", "GetSessionIdleTime", run=self._run(output)))

    def test_the_answer_is_cached_per_process(self) -> None:
        calls = []

        def run(*args, **kwargs):
            import subprocess

            calls.append(args)
            return subprocess.CompletedProcess(args=args[0], returncode=0, stdout="GetSessionIdleTime", stderr="")

        self.assertTrue(idle._dbus_method_available("d", "/p", "GetSessionIdleTime", run=run))
        self.assertTrue(idle._dbus_method_available("d", "/p", "GetSessionIdleTime", run=run))
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
