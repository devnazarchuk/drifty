from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from app.tracker import linux_identity
from app.tracker.linux_identity import (
    DesktopEntry,
    ProcessIdentity,
    build_app_identity,
    data_dirs,
    desktop_entry_id,
    load_desktop_entries,
    match_desktop_entry,
    parse_desktop_entry,
    read_process_identity,
)
from app.tracker.linux_workspace import LinuxWindow, build_snapshot


def entry(
    desktop_id: str,
    *,
    name: str | None = None,
    icon: str | None = None,
    exec_line: str | None = None,
    startup: str | None = None,
    no_display: bool = False,
) -> DesktopEntry:
    return DesktopEntry(
        desktop_id=desktop_id,
        name=name,
        icon=icon,
        exec_line=exec_line,
        startup_wm_class=startup,
        no_display=no_display,
    )


class DesktopEntryIdTests(unittest.TestCase):
    def test_nested_file_ids_turn_slashes_into_dashes(self) -> None:
        root = Path("/usr/share/applications")
        self.assertEqual(
            desktop_entry_id(root, root / "kde" / "org.kde.dolphin.desktop"),
            "kde-org.kde.dolphin.desktop",
        )


class DesktopEntryParsingTests(unittest.TestCase):
    TEXT = """
[Desktop Entry]
Type=Application
Name=Example Browser
Icon=example-browser
Exec=/usr/bin/example-browser %u
StartupWMClass=ExampleBrowser
NoDisplay=false
"""

    def test_reads_the_application_fields(self) -> None:
        parsed = parse_desktop_entry(self.TEXT, "org.example.Browser.desktop")
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.name, "Example Browser")
        self.assertEqual(parsed.icon, "example-browser")
        self.assertEqual(parsed.startup_wm_class, "ExampleBrowser")
        self.assertEqual(parsed.app_id, "org.example.Browser")

    def test_keys_are_case_insensitive(self) -> None:
        text = "[Desktop Entry]\ntype=Application\nname=Lower\n"
        parsed = parse_desktop_entry(text, "lower.desktop")
        assert parsed is not None
        self.assertEqual(parsed.name, "Lower")

    def test_non_application_entries_are_ignored(self) -> None:
        self.assertIsNone(parse_desktop_entry("[Desktop Entry]\nType=Link\nName=x\n", "x.desktop"))
        self.assertIsNone(parse_desktop_entry("not ini", "x.desktop"))


class DesktopEntryMatchingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.entries = [
            entry("org.mozilla.firefox.desktop", name="Firefox", startup="Navigator",
                  exec_line="/usr/lib/firefox/firefox %u"),
            entry("org.gnome.Nautilus.desktop", name="Files", exec_line="nautilus --new-window"),
        ]

    def test_exact_app_id_wins(self) -> None:
        matched = match_desktop_entry("org.mozilla.firefox", None, None, self.entries)
        assert matched is not None
        self.assertEqual(matched.name, "Firefox")

    def test_startup_wm_class_matches(self) -> None:
        matched = match_desktop_entry(None, "Navigator", None, self.entries)
        assert matched is not None
        self.assertEqual(matched.app_id, "org.mozilla.firefox")

    def test_exec_basename_matches(self) -> None:
        matched = match_desktop_entry(None, None, "/usr/bin/nautilus", self.entries)
        assert matched is not None
        self.assertEqual(matched.name, "Files")

    def test_unknown_class_matches_nothing(self) -> None:
        self.assertIsNone(match_desktop_entry("unknown", "unknown", None, self.entries))

    def test_equally_good_entries_are_ambiguous(self) -> None:
        tied = [
            entry("a.desktop", startup="Same"),
            entry("b.desktop", startup="Same"),
        ]
        self.assertIsNone(match_desktop_entry(None, "Same", None, tied))

    def test_one_visible_entry_breaks_an_otherwise_ambiguous_tie(self) -> None:
        tied = [
            entry("a.desktop", startup="Same", no_display=True),
            entry("b.desktop", startup="Same"),
        ]
        matched = match_desktop_entry(None, "Same", None, tied)
        assert matched is not None
        self.assertEqual(matched.desktop_id, "b.desktop")


class DesktopEntryLoadingTests(unittest.TestCase):
    def test_reads_data_roots_in_precedence_order(self) -> None:
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            for root, name in ((Path(first), "First"), (Path(second), "Second")):
                applications = root / "applications"
                applications.mkdir()
                (applications / "app.desktop").write_text(
                    f"[Desktop Entry]\nType=Application\nName={name}\n", encoding="utf-8"
                )
            entries = load_desktop_entries([Path(first), Path(second)], now=0.0)
            self.assertEqual([item.name for item in entries], ["First"])

    def test_entries_are_cached_for_the_ttl(self) -> None:
        with tempfile.TemporaryDirectory() as root_text:
            root = Path(root_text)
            applications = root / "applications"
            applications.mkdir()
            path = applications / "app.desktop"
            path.write_text("[Desktop Entry]\nType=Application\nName=Before\n", encoding="utf-8")
            self.assertEqual(load_desktop_entries([Path(root)], now=100.0)[0].name, "Before")
            path.write_text("[Desktop Entry]\nType=Application\nName=After\n", encoding="utf-8")
            self.assertEqual(load_desktop_entries([Path(root)], now=101.0)[0].name, "Before")
            self.assertEqual(load_desktop_entries([Path(root)], now=200.0)[0].name, "After")


class ProcessIdentityTests(unittest.TestCase):
    def test_reads_the_current_process(self) -> None:
        identity = read_process_identity(os.getpid())
        assert identity is not None
        self.assertEqual(identity.pid, os.getpid())
        self.assertIsNotNone(identity.comm)
        self.assertIsNotNone(identity.start_time)
        self.assertEqual(identity.uid, os.getuid())

    def test_rejects_invalid_pids(self) -> None:
        for pid in (0, -1, None, True):
            self.assertIsNone(read_process_identity(pid))  # type: ignore[arg-type]


class DataDirectoryTests(unittest.TestCase):
    def test_xdg_order_and_defaults(self) -> None:
        roots = data_dir_names({"HOME": "/home/person", "XDG_DATA_DIRS": "/opt/share:/usr/share"})
        self.assertEqual(
            roots[:3],
            ["/home/person/.local/share", "/opt/share", "/usr/share"],
        )

    def test_relative_xdg_values_are_ignored(self) -> None:
        roots = data_dir_names({"HOME": "/home/person", "XDG_DATA_HOME": "relative",
                                "XDG_DATA_DIRS": "relative:/usr/share"})
        self.assertEqual(roots[0], "/home/person/.local/share")
        self.assertEqual(roots[1], "/usr/share")


def data_dir_names(env: dict[str, str]) -> list[str]:
    return [str(path) for path in data_dirs(env)]


class AppIdentityTests(unittest.TestCase):
    ENTRIES = [entry("org.mozilla.firefox.desktop", name="Firefox", icon="firefox",
                     startup="Navigator", exec_line="/usr/lib/firefox/firefox")]

    def test_desktop_entry_supplies_name_and_stable_id(self) -> None:
        identity = build_app_identity(
            "firefox",
            ProcessIdentity(pid=10, exe_path="/usr/lib/firefox/firefox", comm="firefox"),
            None,
            self.ENTRIES,
        )
        self.assertEqual(identity.app_name, "Firefox")
        self.assertEqual(identity.bundle_id, "org.mozilla.firefox")
        self.assertEqual(identity.icon_name, "firefox")

    def test_container_id_wins_over_desktop_entry(self) -> None:
        identity = build_app_identity(
            "firefox",
            ProcessIdentity(pid=10, exe_path="/app/lib/firefox/firefox", comm="firefox"),
            "org.mozilla.firefox",
            self.ENTRIES,
        )
        self.assertEqual(identity.bundle_id, "org.mozilla.firefox")

    def test_executable_path_is_the_last_resort(self) -> None:
        identity = build_app_identity(
            "mystery-app",
            ProcessIdentity(pid=10, exe_path="/opt/Mystery/mystery", comm="mystery"),
            None,
            (),
        )
        self.assertEqual(identity.bundle_id, "/opt/mystery/mystery")
        self.assertEqual(identity.app_name, "mystery")


class SnapshotIdentityTests(unittest.TestCase):
    def test_snapshot_records_the_resolved_identity(self) -> None:
        identity = linux_identity.LinuxAppIdentity(
            app_name="Firefox", bundle_id="org.mozilla.firefox",
            exe_path="/usr/lib/firefox/firefox", desktop_id="org.mozilla.firefox.desktop",
            icon_name="firefox",
        )
        snapshot = build_snapshot(
            LinuxWindow("firefox", "Docs - Firefox", 42, "hyprland", "0xabc"),
            identity=identity,
        )
        self.assertEqual(snapshot.app_name, "Firefox")
        self.assertEqual(snapshot.bundle_id, "org.mozilla.firefox")
        # Browser detection still uses the raw class, before the display name.
        self.assertEqual(snapshot.browser_name, "Firefox")

    def test_snapshot_without_identity_stays_honest(self) -> None:
        snapshot = build_snapshot(LinuxWindow("unknown-app", "Title", 42, "x11-ewmh", "0x1"))
        self.assertEqual(snapshot.app_name, "unknown-app")
        self.assertIsNone(snapshot.bundle_id)


if __name__ == "__main__":
    unittest.main()
