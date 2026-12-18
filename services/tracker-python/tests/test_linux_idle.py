from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from app.tracker import idle
from app.tracker.idle import (
    parse_mutter_idle_seconds,
    parse_screensaver_dbus_idle_seconds,
    parse_wayland_idle_state,
    wayland_idle_helper_path,
)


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
            patch.object(idle, "_make_wayland_idle_helper_reader", return_value=None),
        ):
            self.assertIsNone(idle._make_linux_reader())

    def test_the_wayland_idle_helper_is_opt_in(self) -> None:
        sentinel = object()
        base = {"WAYLAND_DISPLAY": "wayland-1"}
        with (
            patch.object(idle.sys, "platform", "linux"),
            patch.dict(idle.os.environ, base, clear=True),
            patch.object(idle, "_make_mutter_idle_reader", return_value=None),
            patch.object(idle, "_make_screensaver_dbus_reader", return_value=None),
            patch.object(idle, "_make_wayland_idle_helper_reader", return_value=sentinel) as helper,
        ):
            self.assertIsNone(idle._make_linux_reader())
        helper.assert_not_called()
        with (
            patch.object(idle.sys, "platform", "linux"),
            patch.dict(
                idle.os.environ,
                {**base, "DRIFTY_ENABLE_WAYLAND_IDLE_HELPER": "1"},
                clear=True,
            ),
            patch.object(idle, "_make_mutter_idle_reader", return_value=None),
            patch.object(idle, "_make_screensaver_dbus_reader", return_value=None),
            patch.object(idle, "_make_wayland_idle_helper_reader", return_value=sentinel),
        ):
            self.assertIs(idle._make_linux_reader(), sentinel)

    def test_falls_back_to_the_screensaver_service(self) -> None:
        sentinel = object()
        with (
            patch.object(idle.sys, "platform", "linux"),
            patch.dict(idle.os.environ, {"DISPLAY": ":0"}, clear=True),
            patch.object(idle, "_make_x11_idle_reader", return_value=None),
            patch.object(idle, "_make_screensaver_dbus_reader", return_value=sentinel),
        ):
            self.assertIs(idle._make_linux_reader(), sentinel)


class WaylandHelperStateTests(unittest.TestCase):
    def test_extrapolates_from_the_last_event(self) -> None:
        self.assertEqual(
            parse_wayland_idle_state(
                '{"available":true,"idle":true,"idleSeconds":1,"updatedAtMs":1000000}',
                now_epoch_ms=1000500,
            ),
            1.5,
        )

    def test_a_resumed_seat_is_zero(self) -> None:
        self.assertEqual(
            parse_wayland_idle_state('{"available":true,"idle":false}', now_epoch_ms=5),
            0.0,
        )

    def test_a_clock_before_the_event_does_not_go_negative(self) -> None:
        self.assertEqual(
            parse_wayland_idle_state(
                '{"available":true,"idle":true,"idleSeconds":1,"updatedAtMs":1000000}',
                now_epoch_ms=999000,
            ),
            1.0,
        )

    def test_rejects_unavailable_or_malformed_state(self) -> None:
        for value in (
            None, "", "not json", '{"available":false,"idle":true}',
            '{"available":true}',
            '{"available":true,"idle":true,"idleSeconds":-1,"updatedAtMs":1}',
            '{"available":true,"idle":true,"idleSeconds":true,"updatedAtMs":1}',
            '{"available":true,"idle":true,"idleSeconds":1}',
        ):
            self.assertIsNone(parse_wayland_idle_state(value, now_epoch_ms=1000), value)

    def test_helper_path_override_must_exist(self) -> None:
        self.assertIsNone(wayland_idle_helper_path({"DRIFTY_LINUX_IDLE_HELPER": "/nonexistent"}))


class WaylandHelperProcessTests(unittest.TestCase):
    def setUp(self) -> None:
        idle._stop_wayland_idle_helper()

    def tearDown(self) -> None:
        idle._stop_wayland_idle_helper()

    def test_reads_the_helper_state_file(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            helper = Path(directory) / "idle-helper"
            state = Path(directory) / "state.json"
            helper.write_text(
                "#!/bin/sh\n"
                "printf '{\"available\":true,\"idle\":true,\"idleSeconds\":1,\"updatedAtMs\":1000000}' > \"$2\"\n"
                "chmod 600 \"$2\"\n"
                "sleep 5\n",
                encoding="utf-8",
            )
            helper.chmod(0o755)
            reader = idle._make_wayland_idle_helper_reader(
                helper=helper, state_path=state, clock=lambda: 1000.5
            )
            assert reader is not None
            self.assertEqual(reader(), 1.5)
            idle._stop_wayland_idle_helper()
            # A dead helper must not keep returning its frozen last value.
            self.assertEqual(reader(), -1.0)

    def test_an_unsafe_state_file_is_refused(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            helper = Path(directory) / "idle-helper"
            state = Path(directory) / "state.json"
            helper.write_text(
                "#!/bin/sh\n"
                "printf '{\"available\":true,\"idle\":true,\"idleSeconds\":1,\"updatedAtMs\":1000000}' > \"$2\"\n"
                "chmod 644 \"$2\"\n"
                "sleep 5\n",
                encoding="utf-8",
            )
            helper.chmod(0o755)
            reader = idle._make_wayland_idle_helper_reader(
                helper=helper, state_path=state, clock=lambda: 1000.5
            )
            assert reader is not None
            self.assertEqual(reader(), -1.0)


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
