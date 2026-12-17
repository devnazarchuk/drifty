from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from app.tracker.windows_browser_bridge import (
    browser_bridge_snapshot_path,
    read_browser_bridge_metadata,
)


NOW = datetime(2026, 9, 4, 12, 0, 0, tzinfo=timezone.utc)
FOREGROUND_URL = "https://www.example.com/docs?q=1"


class WindowsBrowserBridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "active-tab.json"

    def tearDown(self) -> None:
        self.directory.cleanup()

    def write(self, **overrides: object) -> None:
        payload: dict[str, object] = {
            "version": 1,
            "sequence": 7,
            "observedAt": "2026-09-04T12:00:00.000Z",
            "receivedAtEpochMs": int(NOW.timestamp() * 1000),
            "browserFamily": "firefox",
            "tab": {
                "id": 17,
                "windowId": 3,
                "url": "https://www.example.com/docs?q=1",
                "domain": "example.com",
                "title": "Example docs",
            },
        }
        payload.update(overrides)
        self.path.write_text(json.dumps(payload), encoding="utf-8")

    def test_reads_a_fresh_exact_firefox_tab(self) -> None:
        self.write()
        metadata = read_browser_bridge_metadata("Firefox", FOREGROUND_URL, self.path, NOW)
        self.assertIsNotNone(metadata)
        self.assertEqual(metadata.site_url, "https://www.example.com/docs?q=1")
        self.assertEqual(metadata.site_domain, "example.com")
        self.assertIsNone(metadata.site_title)
        self.assertEqual(metadata.match_state, "browser-extension")

    def test_rejects_stale_or_wrong_browser_snapshots(self) -> None:
        self.write(receivedAtEpochMs=int(NOW.timestamp() * 1000) - 6_000)
        self.assertIsNone(read_browser_bridge_metadata("Firefox", FOREGROUND_URL, self.path, NOW))

        self.write(browserFamily="chromium")
        self.assertIsNone(read_browser_bridge_metadata("Firefox", FOREGROUND_URL, self.path, NOW))
        self.assertIsNotNone(read_browser_bridge_metadata("Microsoft Edge", FOREGROUND_URL, self.path, NOW))

    def test_generic_chromium_message_needs_the_exact_foreground_url(self) -> None:
        self.write(browserFamily="chromium")
        for app_name in ("Google Chrome", "Microsoft Edge", "Opera"):
            with self.subTest(app_name=app_name):
                self.assertIsNone(read_browser_bridge_metadata(app_name, None, self.path, NOW))
                self.assertIsNone(read_browser_bridge_metadata(
                    app_name, "https://other.example.com/docs?q=1", self.path, NOW
                ))
                self.assertIsNone(read_browser_bridge_metadata(
                    app_name, "https://www.example.com/docs?q=2", self.path, NOW
                ))
                self.assertEqual(
                    read_browser_bridge_metadata(app_name, FOREGROUND_URL, self.path, NOW).site_url,
                    FOREGROUND_URL,
                )

    def test_rejects_domain_mismatch_and_non_http_urls(self) -> None:
        self.write(
            tab={
                "id": 17,
                "windowId": 3,
                "url": "https://example.com/",
                "domain": "attacker.test",
                "title": "Mismatch",
            }
        )
        self.assertIsNone(read_browser_bridge_metadata("Firefox", FOREGROUND_URL, self.path, NOW))

        self.write(
            tab={
                "id": 17,
                "windowId": 3,
                "url": "file:///C:/secret.txt",
                "domain": "",
                "title": "Local",
            }
        )
        self.assertIsNone(read_browser_bridge_metadata("Firefox", FOREGROUND_URL, self.path, NOW))

    @unittest.skipUnless(sys.platform == "win32", "Windows local app data path")
    def test_uses_the_per_user_local_app_data_path(self) -> None:
        self.assertEqual(
            browser_bridge_snapshot_path({"LOCALAPPDATA": r"C:\Users\qa\AppData\Local"}),
            Path(r"C:\Users\qa\AppData\Local")
            / "so.drifty.windows"
            / "browser-bridge"
            / "active-tab.json",
        )


@unittest.skipUnless(sys.platform == "linux", "Linux XDG state path")
class LinuxBrowserBridgePathTests(unittest.TestCase):
    def test_uses_xdg_state_home_when_absolute(self) -> None:
        self.assertEqual(
            browser_bridge_snapshot_path(
                {"XDG_STATE_HOME": "/tmp/drifty-state", "HOME": "/home/qa"}
            ),
            Path("/tmp/drifty-state") / "drifty" / "browser-bridge" / "active-tab.json",
        )

    def test_falls_back_to_home_for_a_relative_xdg_state_home(self) -> None:
        self.assertEqual(
            browser_bridge_snapshot_path(
                {"XDG_STATE_HOME": "relative-state", "HOME": "/home/qa"}
            ),
            Path("/home/qa/.local/state") / "drifty" / "browser-bridge" / "active-tab.json",
        )

    def test_returns_none_without_an_absolute_home(self) -> None:
        self.assertIsNone(browser_bridge_snapshot_path({"HOME": "relative-home"}))

    def test_override_still_wins(self) -> None:
        self.assertEqual(
            browser_bridge_snapshot_path(
                {"DRIFTY_BROWSER_BRIDGE_DIR": "/tmp/custom", "HOME": "/home/qa"}
            ),
            Path("/tmp/custom") / "active-tab.json",
        )


if __name__ == "__main__":
    unittest.main()
