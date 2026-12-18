"""Tests for the Linux browser-history profile roots.

The history fallback logic is shared with macOS and Windows; only the profile
locations differ. A wrong root does not crash: it reports "no history database
found", which looks identical to a user who genuinely has no history, so these
paths need assertions rather than manual inspection.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from app.tracker import linux_browser_history  # noqa: E402
from app.tracker.linux_browser_history import linux_browser_roots  # noqa: E402
from app.tracker.linux_workspace import browser_display_name  # noqa: E402


class LinuxBrowserRootTests(unittest.TestCase):
    @staticmethod
    def _parts(path) -> list:
        """Path components, independent of the separator the host Path uses."""
        return str(path).replace("\\", "/").split("/")

    def _roots(self, env: dict[str, str] | None = None, home: Path | None = Path("/home/tester")) -> dict:
        with (
            patch.object(linux_browser_history, "_home_dir", return_value=home),
            patch.dict(os.environ, env or {}, clear=True),
        ):
            return linux_browser_roots()

    def test_an_unknown_home_has_no_roots(self) -> None:
        self.assertEqual(self._roots(home=None), {})

    def test_chromium_profiles_live_under_xdg_config_home(self) -> None:
        roots = self._roots({"XDG_CONFIG_HOME": "/custom/config"})
        self.assertEqual(self._parts(roots["Google Chrome"])[-2:], ["config", "google-chrome"])
        self.assertEqual(self._parts(roots["Chromium"])[-2:], ["config", "chromium"])
        self.assertEqual(
            self._parts(roots["Brave Browser"])[-3:],
            ["config", "BraveSoftware", "Brave-Browser"],
        )

    def test_config_home_defaults_to_the_home_directory(self) -> None:
        roots = self._roots()
        self.assertEqual(self._parts(roots["Google Chrome"])[-4:], ["home", "tester", ".config", "google-chrome"])

    def test_firefox_family_profiles_live_in_home_dot_directories(self) -> None:
        roots = self._roots()
        self.assertEqual(self._parts(roots["Firefox"])[-3:], ["tester", ".mozilla", "firefox"])
        self.assertEqual(self._parts(roots["Zen"])[-2:], ["tester", ".zen"])
        self.assertEqual(self._parts(roots["LibreWolf"])[-2:], ["tester", ".librewolf"])

    def test_an_existing_container_root_is_preferred_over_a_missing_native_one(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            flatpak = home / ".var" / "app" / "org.mozilla.firefox" / ".mozilla" / "firefox"
            flatpak.mkdir(parents=True)
            roots = self._roots(home=home)
            self.assertEqual(roots["Firefox"], flatpak)
            # A native install, when present, keeps priority.
            native = home / ".mozilla" / "firefox"
            native.mkdir(parents=True)
            self.assertEqual(self._roots(home=home)["Firefox"], native)

    def test_every_named_browser_has_a_history_root(self) -> None:
        roots = self._roots()
        for window_class in (
            "firefox", "google-chrome", "chromium", "brave-browser", "microsoft-edge",
            "vivaldi-stable", "opera", "zen", "floorp", "librewolf", "waterfox",
        ):
            name = browser_display_name(window_class)
            self.assertIsNotNone(name, window_class)
            self.assertIn(name, roots, window_class)


if __name__ == "__main__":
    unittest.main()
