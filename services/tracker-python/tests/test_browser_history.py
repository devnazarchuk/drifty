import errno
import sqlite3
import tempfile
import subprocess
import sys
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from app.tracker.accessibility_address_bar import AX_ADDRESS_BAR_BROWSER_APPS
from app.tracker.browser_history import (
    _MACOS_BROWSER_ROOTS,
    browser_history_metadata,
    chromium_history_paths_for_root,
    firefox_history_paths_for_root,
    is_browser_history_supported_app,
    is_firefox_family_browser,
    is_safari_family_browser,
)
from tests.support_cleanup import cleanup_temp_dir


class BrowserHistoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = TemporaryDirectory()
        self.root = Path(self.tempdir.name)

    def tearDown(self) -> None:
        cleanup_temp_dir(self.tempdir)

    def test_browser_history_imports_with_system_python(self) -> None:
        system_python = Path("/usr/bin/python3")
        if not system_python.exists():
            self.skipTest("/usr/bin/python3 is not available on this host")

        script = (
            "import sys; "
            f"sys.path.insert(0, {str(SERVICE_ROOT)!r}); "
            "import app.tracker.browser_history"
        )
        result = subprocess.run(
            [str(system_python), "-c", script],
            capture_output=True,
            check=False,
            text=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def _write_chromium_history(self, profile: str, rows: list[tuple[str, str, int]]) -> Path:
        history_path = self.root / profile / "History"
        history_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(history_path)) as conn:
            conn.execute("CREATE TABLE urls(id INTEGER PRIMARY KEY, url TEXT, title TEXT, last_visit_time INTEGER)")
            conn.execute("CREATE TABLE visits(id INTEGER PRIMARY KEY, url INTEGER, visit_time INTEGER)")
            for index, (url, title, visited_at) in enumerate(rows, start=1):
                conn.execute(
                    "INSERT INTO urls(id, url, title, last_visit_time) VALUES (?, ?, ?, ?)",
                    (index, url, title, visited_at),
                )
                conn.execute(
                    "INSERT INTO visits(url, visit_time) VALUES (?, ?)",
                    (index, visited_at),
                )
            conn.commit()
        return history_path

    def _write_firefox_places(self, profile: str, rows: list[tuple[str, str, int]]) -> Path:
        places_path = self.root / profile / "places.sqlite"
        places_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(places_path)) as conn:
            conn.execute("CREATE TABLE moz_places(id INTEGER PRIMARY KEY, url TEXT, title TEXT, last_visit_date INTEGER)")
            conn.execute("CREATE TABLE moz_historyvisits(id INTEGER PRIMARY KEY, place_id INTEGER, visit_date INTEGER)")
            for index, (url, title, visited_at) in enumerate(rows, start=1):
                conn.execute(
                    "INSERT INTO moz_places(id, url, title, last_visit_date) VALUES (?, ?, ?, ?)",
                    (index, url, title, visited_at),
                )
                conn.execute(
                    "INSERT INTO moz_historyvisits(place_id, visit_date) VALUES (?, ?)",
                    (index, visited_at),
                )
            conn.commit()
        return places_path

    def test_chromium_history_paths_for_root_discovers_profiles(self) -> None:
        self._write_chromium_history("Default", [])
        self._write_chromium_history("Profile 1", [])

        paths = chromium_history_paths_for_root(self.root)

        self.assertEqual(paths, [self.root / "Default" / "History", self.root / "Profile 1" / "History"])

    def test_firefox_history_paths_for_root_discovers_profiles(self) -> None:
        self._write_firefox_places("abcd.default-release", [])

        paths = firefox_history_paths_for_root(self.root)

        self.assertEqual(paths, [self.root / "abcd.default-release" / "places.sqlite"])

    def test_browser_history_metadata_reads_chromium_unique_match(self) -> None:
        self._write_chromium_history(
            "Default",
            [("https://www.youtube.com/watch?v=lecture", "Lecture - YouTube", 50)],
        )

        metadata = browser_history_metadata(
            "Google Chrome",
            "Lecture - YouTube - Google Chrome",
            profile_roots={"Google Chrome": self.root},
        )

        self.assertEqual(metadata.site_url, "https://www.youtube.com/watch?v=lecture")
        self.assertEqual(metadata.site_domain, "youtube.com")
        self.assertEqual(metadata.youtube_video_id, "lecture")
        self.assertEqual(metadata.site_title, "Lecture - YouTube")
        self.assertEqual(metadata.match_state, "browser-history-title")
        self.assertEqual(metadata.browser_automation_status, "granted")
        self.assertEqual(metadata.browser_history_status, "matched")
        self.assertEqual(metadata.browser_history_reason, "matched")
        self.assertTrue(metadata.browser_history_database_found)
        self.assertEqual(metadata.browser_history_profile_count, 1)
        self.assertEqual(metadata.browser_history_candidate_count, 1)
        self.assertEqual(metadata.browser_history_error_count, 0)

    def test_browser_history_metadata_reads_aside_chromium_profile(self) -> None:
        # Aside is a macOS-only browser; its profile root exists in the macOS
        # table and deliberately not in the Windows one.
        if sys.platform != "darwin":
            self.skipTest("Aside ships on macOS only")
        self._write_chromium_history(
            "Default",
            [("https://docs.example.test/aside", "Aside Docs", 50)],
        )

        metadata = browser_history_metadata(
            "Aside",
            "Aside Docs - Aside",
            profile_roots={"Aside": self.root},
        )

        self.assertTrue(is_browser_history_supported_app("Aside"))
        self.assertEqual(metadata.site_url, "https://docs.example.test/aside")
        self.assertEqual(metadata.site_domain, "docs.example.test")
        self.assertEqual(metadata.site_title, "Aside Docs")
        self.assertEqual(metadata.match_state, "browser-history-title")
        self.assertEqual(metadata.browser_automation_status, "granted")
        self.assertEqual(metadata.browser_history_status, "matched")

    def test_browser_history_metadata_reads_firefox_unique_match(self) -> None:
        self._write_firefox_places(
            "abcd.default-release",
            [("https://docs.example.test/local", "Local test page", 40)],
        )

        metadata = browser_history_metadata(
            "Firefox",
            "Local test page - Mozilla Firefox",
            profile_roots={"Firefox": self.root},
        )

        self.assertEqual(metadata.site_url, "https://docs.example.test/local")
        self.assertEqual(metadata.site_domain, "docs.example.test")
        self.assertEqual(metadata.match_state, "browser-history-title")

    def test_firefox_developer_edition_shares_the_firefox_profile_root(self) -> None:
        # Developer Edition is a supported capture and close target everywhere
        # else, but it was missing from the profile roots and the family set,
        # so it alone got no browser-history URL fallback when the address bar
        # could not be read, and a root would have been scanned as Chromium.
        self.assertTrue(is_firefox_family_browser("Firefox Developer Edition"))
        self.assertTrue(is_browser_history_supported_app("Firefox Developer Edition"))

        self._write_firefox_places(
            "abcd1234.dev-edition-default",
            [("https://developer.example.test/docs", "Developer docs", 40)],
        )

        metadata = browser_history_metadata(
            "Firefox Developer Edition",
            "Developer docs - Mozilla Firefox",
            profile_roots={"Firefox Developer Edition": self.root},
        )

        self.assertEqual(metadata.site_url, "https://developer.example.test/docs")
        self.assertEqual(metadata.site_domain, "developer.example.test")
        self.assertEqual(metadata.match_state, "browser-history-title")

    def test_chromium_history_paths_discovers_root_level_history(self) -> None:
        # Opera's main profile stores History directly in the user-data root
        # rather than a Default/ subfolder.
        root_history = self.root / "History"
        root_history.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(root_history)) as conn:
            conn.execute("CREATE TABLE urls(id INTEGER PRIMARY KEY)")
            conn.commit()
        self._write_chromium_history("Profile 1", [])

        paths = chromium_history_paths_for_root(self.root)

        self.assertEqual(paths, [root_history, self.root / "Profile 1" / "History"])

    def test_firefox_family_membership_covers_zen_and_floorp(self) -> None:
        self.assertTrue(is_firefox_family_browser("Firefox"))
        self.assertTrue(is_firefox_family_browser("Zen"))
        self.assertTrue(is_firefox_family_browser("Floorp"))
        self.assertFalse(is_firefox_family_browser("Google Chrome"))
        self.assertFalse(is_firefox_family_browser("Whale"))

    def test_new_browsers_are_supported_apps(self) -> None:
        on_linux = sys.platform.startswith("linux")
        for app_name in ("Whale", "Vivaldi", "Opera", "Zen", "Floorp", "Comet", "LibreWolf", "Waterfox"):
            if on_linux and app_name == "Comet":
                # Comet ships for macOS and Windows; the Linux table has no root.
                self.assertFalse(is_browser_history_supported_app(app_name), app_name)
                continue
            self.assertTrue(is_browser_history_supported_app(app_name), app_name)
        # The implemented Dia profile root belongs to the macOS table.
        self.assertEqual(is_browser_history_supported_app("Dia"), sys.platform not in ("win32", "linux"))
        # The Safari family keeps its own live path; its history is read only by the import.
        self.assertFalse(is_browser_history_supported_app("Safari"))
        self.assertFalse(is_browser_history_supported_app("Safari Technology Preview"))

    def test_every_browser_read_live_on_macos_has_a_history_root(self) -> None:
        # The first-day import reads only the browsers listed in the root table. A browser
        # the tracker reads live but cannot import starts its users on an empty first day,
        # as Dia, Comet, LibreWolf, Waterfox and Safari Technology Preview did until
        # 2026-11-27. Dia is read live through its own window script, outside the AX set.
        read_live = set(AX_ADDRESS_BAR_BROWSER_APPS) | {"Dia"}
        self.assertEqual(sorted(read_live - set(_MACOS_BROWSER_ROOTS)), [])

    def test_gecko_and_webkit_forks_use_their_familys_reader(self) -> None:
        self.assertTrue(is_firefox_family_browser("LibreWolf"))
        self.assertTrue(is_firefox_family_browser("Waterfox"))
        self.assertTrue(is_safari_family_browser("Safari Technology Preview"))
        self.assertFalse(is_safari_family_browser("Dia"))

    def test_browser_history_metadata_reads_whale_chromium_profile(self) -> None:
        self._write_chromium_history(
            "Default",
            [("https://mail.example.test/whale", "Whale Mail", 50)],
        )

        metadata = browser_history_metadata(
            "Whale",
            "Whale Mail - NAVER Whale",
            profile_roots={"Whale": self.root},
        )

        self.assertEqual(metadata.site_url, "https://mail.example.test/whale")
        self.assertEqual(metadata.site_domain, "mail.example.test")
        self.assertEqual(metadata.site_title, "Whale Mail")
        self.assertEqual(metadata.match_state, "browser-history-title")
        self.assertEqual(metadata.browser_automation_status, "granted")
        self.assertEqual(metadata.browser_history_status, "matched")

    def test_browser_history_metadata_reads_zen_firefox_profile(self) -> None:
        self._write_firefox_places(
            "abcd.Default (release)",
            [("https://blog.example.test/zen", "Zen Blog", 40)],
        )

        metadata = browser_history_metadata(
            "Zen",
            "Zen Blog - Zen Browser",
            profile_roots={"Zen": self.root},
        )

        self.assertEqual(metadata.site_url, "https://blog.example.test/zen")
        self.assertEqual(metadata.site_domain, "blog.example.test")
        self.assertEqual(metadata.site_title, "Zen Blog")
        self.assertEqual(metadata.match_state, "browser-history-title")
        self.assertEqual(metadata.browser_history_status, "matched")

    def test_browser_history_metadata_rejects_non_url_rows(self) -> None:
        self._write_chromium_history("Default", [("not a url", "Lecture - YouTube", 50)])

        metadata = browser_history_metadata(
            "Google Chrome",
            "Lecture - YouTube - Google Chrome",
            profile_roots={"Google Chrome": self.root},
        )

        self.assertIsNone(metadata.site_url)
        self.assertEqual(metadata.browser_automation_status, "unavailable")
        self.assertIn("no unique browser history title match", metadata.browser_automation_error or "")
        self.assertEqual(metadata.browser_history_status, "no_match")
        self.assertEqual(metadata.browser_history_reason, "no_match")
        self.assertTrue(metadata.browser_history_database_found)
        self.assertEqual(metadata.browser_history_profile_count, 1)
        self.assertEqual(metadata.browser_history_candidate_count, 1)
        self.assertEqual(metadata.browser_history_error_count, 0)

    def test_browser_history_metadata_rejects_internal_browser_urls(self) -> None:
        self._write_chromium_history("Default", [("chrome://settings/privacy", "Privacy", 50)])

        metadata = browser_history_metadata(
            "Google Chrome",
            "Privacy - Google Chrome",
            profile_roots={"Google Chrome": self.root},
        )

        self.assertIsNone(metadata.site_url)
        self.assertEqual(metadata.browser_history_status, "no_match")
        self.assertEqual(metadata.browser_history_reason, "no_match")
        self.assertTrue(metadata.browser_history_database_found)
        self.assertEqual(metadata.browser_history_candidate_count, 1)

    def test_browser_history_metadata_handles_missing_db(self) -> None:
        metadata = browser_history_metadata("Google Chrome", "Docs - Google Chrome", profile_roots={"Google Chrome": self.root})

        self.assertIsNone(metadata.site_url)
        self.assertEqual(metadata.browser_automation_status, "unavailable")
        self.assertIn("no readable browser history database", metadata.browser_automation_error or "")
        self.assertEqual(metadata.browser_history_status, "no_readable_database")
        self.assertEqual(metadata.browser_history_reason, "missing_database")
        self.assertFalse(metadata.browser_history_database_found)
        self.assertEqual(metadata.browser_history_profile_count, 0)
        self.assertEqual(metadata.browser_history_candidate_count, 0)
        self.assertEqual(metadata.browser_history_error_count, 0)

    def test_browser_history_metadata_respects_empty_profile_roots(self) -> None:
        metadata = browser_history_metadata("Google Chrome", "Docs - Google Chrome", profile_roots={})

        self.assertIsNone(metadata.site_url)
        self.assertEqual(metadata.browser_automation_status, "unavailable")
        self.assertIn("no profile root", metadata.browser_automation_error or "")
        self.assertEqual(metadata.browser_history_status, "no_profile_root")
        self.assertEqual(metadata.browser_history_reason, "missing_profile_root")
        self.assertFalse(metadata.browser_history_database_found)

    def test_browser_history_metadata_handles_malformed_db(self) -> None:
        history_path = self.root / "Default" / "History"
        history_path.parent.mkdir(parents=True, exist_ok=True)
        history_path.write_text("not sqlite")

        metadata = browser_history_metadata("Google Chrome", "Docs - Google Chrome", profile_roots={"Google Chrome": self.root})

        self.assertIsNone(metadata.site_url)
        self.assertEqual(metadata.browser_automation_status, "unavailable")
        self.assertEqual(metadata.browser_history_status, "no_readable_database")
        self.assertEqual(metadata.browser_history_reason, "read_error")
        self.assertTrue(metadata.browser_history_database_found)
        self.assertEqual(metadata.browser_history_profile_count, 1)
        self.assertEqual(metadata.browser_history_candidate_count, 0)
        self.assertEqual(metadata.browser_history_error_count, 1)

    def test_browser_history_metadata_survives_an_unlistable_profile_folder(self) -> None:
        # macOS 1.11.23 (DRIFTY-MAC-NATIVE-4G): listing Chrome's profile folder
        # raised PermissionError out of the capture tick about once per sample.
        self._write_chromium_history("Default", [("https://docs.example.test/", "Docs", 10)])
        denied = PermissionError(1, "Operation not permitted", str(self.root))

        with patch("app.tracker.browser_history.Path.iterdir", side_effect=denied):
            metadata = browser_history_metadata(
                "Google Chrome",
                "Docs - Google Chrome",
                profile_roots={"Google Chrome": self.root},
            )

        self.assertIsNone(metadata.site_url)
        self.assertEqual(metadata.browser_name, "Google Chrome")
        self.assertEqual(metadata.browser_automation_status, "unavailable")
        self.assertEqual(metadata.browser_history_status, "no_readable_database")
        self.assertEqual(metadata.browser_history_reason, "unreadable_profile_root")
        self.assertIn("profile folder is not readable (PermissionError)", metadata.browser_automation_error or "")
        self.assertNotIn(str(self.root), metadata.browser_automation_error or "")

    def test_browser_history_metadata_survives_a_temp_cleanup_failure(self) -> None:
        # Windows can refuse to remove the copied history while a scanner holds it
        # ("The directory is not empty"); that used to abort the capture tick.
        self._write_firefox_places(
            "abcd.default-release",
            [("https://docs.example.test/local", "Local test page", 40)],
        )
        real_rmtree = __import__("shutil").rmtree

        def busy_rmtree(path, ignore_errors=False, *args, **kwargs):
            if not ignore_errors:
                raise OSError(66, "The directory is not empty")
            return real_rmtree(path, ignore_errors=True)

        with patch("app.fs_safety.shutil.rmtree", side_effect=busy_rmtree):
            metadata = browser_history_metadata(
                "Firefox",
                "Local test page - Mozilla Firefox",
                profile_roots={"Firefox": self.root},
            )

        self.assertEqual(metadata.site_url, "https://docs.example.test/local")

    def test_browser_history_metadata_survives_temp_creation_failure_and_recovers(self) -> None:
        history_path = self._write_chromium_history(
            "Default", [("https://docs.example.test/", "Docs", 10)]
        )
        original_bytes = history_path.read_bytes()
        # NATIVE-82: mkdtemp fails before the existing copy/read guards run.
        with patch("app.fs_safety.tempfile.mkdtemp", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            metadata = browser_history_metadata(
                "Google Chrome", "Docs - Google Chrome", profile_roots={"Google Chrome": self.root}
            )
        self.assertIsNone(metadata.site_url)
        self.assertEqual(metadata.browser_history_status, "no_readable_database")
        self.assertEqual(metadata.browser_history_reason, "read_error")
        self.assertEqual(metadata.browser_history_profile_count, 1)
        self.assertEqual(metadata.browser_history_error_count, 1)
        self.assertIn("temporary history storage unavailable", metadata.browser_automation_error or "")
        self.assertEqual(history_path.read_bytes(), original_bytes)

        recovered = browser_history_metadata(
            "Google Chrome", "Docs - Google Chrome", profile_roots={"Google Chrome": self.root}
        )
        self.assertEqual(recovered.site_url, "https://docs.example.test/")
        self.assertEqual(recovered.browser_history_error_count, 0)

    def test_browser_history_metadata_reads_other_profiles_after_temp_creation_failure(self) -> None:
        self._write_chromium_history("Default", [("https://unrelated.example.test/", "Other", 10)])
        self._write_chromium_history("Profile 1", [("https://docs.example.test/", "Docs", 20)])
        real_mkdtemp = tempfile.mkdtemp
        attempts = 0

        def fail_first_creation(*args, **kwargs):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise PermissionError(errno.EACCES, "Permission denied")
            return real_mkdtemp(*args, **kwargs)

        with patch("app.fs_safety.tempfile.mkdtemp", side_effect=fail_first_creation):
            metadata = browser_history_metadata(
                "Google Chrome", "Docs - Google Chrome", profile_roots={"Google Chrome": self.root}
            )
        self.assertEqual(metadata.site_url, "https://docs.example.test/")
        self.assertEqual(metadata.browser_history_profile_count, 2)
        self.assertEqual(metadata.browser_history_error_count, 1)

    def test_browser_history_metadata_handles_copy_failure(self) -> None:
        self._write_chromium_history("Default", [("https://docs.example.test/", "Docs", 10)])

        with patch("app.tracker.browser_history.shutil.copy2", side_effect=OSError("database is locked")):
            metadata = browser_history_metadata("Google Chrome", "Docs - Google Chrome", profile_roots={"Google Chrome": self.root})

        self.assertIsNone(metadata.site_url)
        self.assertEqual(metadata.browser_automation_status, "unavailable")
        self.assertIn("copy failed", metadata.browser_automation_error or "")

    def test_browser_history_metadata_copies_wal_sidecar_when_present(self) -> None:
        history_path = self._write_chromium_history("Default", [("https://docs.example.test/", "Docs", 10)])
        history_path.with_name("History-wal").write_bytes(b"")

        with patch("app.tracker.browser_history.shutil.copy2", wraps=__import__("shutil").copy2) as copy_file:
            browser_history_metadata("Google Chrome", "Docs - Google Chrome", profile_roots={"Google Chrome": self.root})

        copied_names = [Path(call.args[0]).name for call in copy_file.call_args_list]
        self.assertIn("History", copied_names)
        self.assertIn("History-wal", copied_names)

    def test_browser_history_metadata_copies_journal_sidecar_when_present(self) -> None:
        history_path = self._write_chromium_history("Default", [("https://docs.example.test/", "Docs", 10)])
        history_path.with_name("History-journal").write_bytes(b"")

        with patch("app.tracker.browser_history.shutil.copy2", wraps=__import__("shutil").copy2) as copy_file:
            browser_history_metadata("Google Chrome", "Docs - Google Chrome", profile_roots={"Google Chrome": self.root})

        copied_names = [Path(call.args[0]).name for call in copy_file.call_args_list]
        self.assertIn("History", copied_names)
        self.assertIn("History-journal", copied_names)

    def test_browser_history_metadata_reports_unsupported_safari(self) -> None:
        metadata = browser_history_metadata("Safari", "Docs - Safari", profile_roots={"Safari": self.root})

        self.assertIsNone(metadata.site_url)
        self.assertIsNone(metadata.browser_name)
        self.assertIsNone(metadata.browser_automation_status)


if __name__ == "__main__":
    unittest.main()
