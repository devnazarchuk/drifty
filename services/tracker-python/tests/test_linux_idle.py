from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from app.tracker import idle
from app.tracker.idle import parse_screensaver_dbus_idle_seconds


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
            patch.object(idle, "_make_screensaver_dbus_reader", return_value=sentinel),
        ):
            self.assertIs(idle._make_linux_reader(), sentinel)
        x11.assert_not_called()

    def test_falls_back_to_the_screensaver_service(self) -> None:
        sentinel = object()
        with (
            patch.object(idle.sys, "platform", "linux"),
            patch.dict(idle.os.environ, {"DISPLAY": ":0"}, clear=True),
            patch.object(idle, "_make_x11_idle_reader", return_value=None),
            patch.object(idle, "_make_screensaver_dbus_reader", return_value=sentinel),
        ):
            self.assertIs(idle._make_linux_reader(), sentinel)


if __name__ == "__main__":
    unittest.main()
