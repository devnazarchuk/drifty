from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from app.tracker.linux_browser import (
    AssociationCache,
    OsWindow,
    associate_browser,
    bounds_match,
    load_bridge_snapshots,
    parse_bridge_snapshot,
    title_matches,
)
from app.tracker.linux_identity import ProcessIdentity

NOW_MS = 1_800_000_000_000
BROWSER_PID = 100
WINDOW_PID = 200
START_TIME = 500


def snapshot_payload(**overrides):
    payload = {
        "version": 1,
        "sequence": 7,
        "receivedAtEpochMs": NOW_MS,
        "browserPid": BROWSER_PID,
        "browserStartTime": START_TIME,
        "browserFamily": "firefox",
        "product": "firefox",
        "session": "session-1",
        "window": {
            "id": 3, "focused": True, "incognito": False, "state": "normal",
            "left": 0, "top": 0, "width": 1200, "height": 800,
        },
        "tab": {
            "id": 17, "windowId": 3, "url": "https://www.example.com/docs",
            "domain": "example.com", "title": "Docs",
        },
    }
    payload.update(overrides)
    return payload


def parsed(**overrides):
    snapshot = parse_bridge_snapshot(snapshot_payload(**overrides), now_epoch_ms=NOW_MS)
    assert snapshot is not None, overrides
    return snapshot


def identities() -> dict[int, ProcessIdentity]:
    return {
        WINDOW_PID: ProcessIdentity(
            pid=WINDOW_PID, parent_pid=BROWSER_PID, uid=os.getuid(), start_time=900
        ),
        BROWSER_PID: ProcessIdentity(
            pid=BROWSER_PID, exe_path="/usr/bin/firefox", parent_pid=1,
            uid=os.getuid(), start_time=START_TIME,
        ),
    }


def os_windows(*ids: str, width: int = 1200, height: int = 800) -> list[OsWindow]:
    return [
        OsWindow(
            window_id=window_id, title="Docs - Mozilla Firefox", pid=BROWSER_PID,
            width=width, height=height, left=0, top=0,
        )
        for window_id in ids
    ]


class ParseTests(unittest.TestCase):
    def test_parses_a_valid_normal_snapshot(self) -> None:
        snapshot = parsed()
        self.assertEqual(snapshot.browser_pid, BROWSER_PID)
        self.assertEqual(snapshot.tab.title, "Docs")
        self.assertFalse(snapshot.private)
        self.assertTrue(snapshot.window.focused)

    def test_rejects_stale_and_future_snapshots(self) -> None:
        stale = dict(snapshot_payload(), receivedAtEpochMs=NOW_MS - 10_000)
        future = dict(snapshot_payload(), receivedAtEpochMs=NOW_MS + 10_000)
        self.assertIsNone(parse_bridge_snapshot(stale, now_epoch_ms=NOW_MS))
        self.assertIsNone(parse_bridge_snapshot(future, now_epoch_ms=NOW_MS))

    def test_rejects_a_domain_that_disagrees_with_the_url(self) -> None:
        payload = snapshot_payload()
        payload["tab"]["domain"] = "attacker.test"
        self.assertIsNone(parse_bridge_snapshot(payload, now_epoch_ms=NOW_MS))

    def test_rejects_a_tab_from_another_browser_window(self) -> None:
        payload = snapshot_payload()
        payload["tab"]["windowId"] = 99
        self.assertIsNone(parse_bridge_snapshot(payload, now_epoch_ms=NOW_MS))

    def test_rejects_incognito_on_a_normal_message(self) -> None:
        payload = snapshot_payload()
        payload["window"]["incognito"] = True
        self.assertIsNone(parse_bridge_snapshot(payload, now_epoch_ms=NOW_MS))

    def test_parses_a_private_snapshot_without_a_page(self) -> None:
        payload = snapshot_payload(
            tab=None,
            private=True,
            window={
                "id": 3, "focused": True, "incognito": True, "state": "normal",
                "left": None, "top": None, "width": None, "height": None,
            },
        )
        snapshot = parse_bridge_snapshot(payload, now_epoch_ms=NOW_MS)
        assert snapshot is not None
        self.assertTrue(snapshot.private)
        self.assertIsNone(snapshot.tab)

    def test_a_private_message_cannot_carry_a_tab_or_claim_normal(self) -> None:
        payload = snapshot_payload(private=True)
        self.assertIsNone(parse_bridge_snapshot(payload, now_epoch_ms=NOW_MS))
        payload = snapshot_payload(
            tab=None, private=True,
            window={"id": 3, "focused": True, "incognito": False},
        )
        self.assertIsNone(parse_bridge_snapshot(payload, now_epoch_ms=NOW_MS))

    def test_rejects_malformed_types(self) -> None:
        for overrides in (
            {"browserPid": True},
            {"sequence": 0},
            {"receivedAtEpochMs": "now"},
            {"browserFamily": "safari"},
            {"window": {"id": 3, "focused": "yes", "incognito": False}},
        ):
            self.assertIsNone(
                parse_bridge_snapshot(snapshot_payload(**overrides), now_epoch_ms=NOW_MS),
                overrides,
            )

    def test_rejects_a_pid_that_does_not_match_the_file(self) -> None:
        self.assertIsNone(
            parse_bridge_snapshot(snapshot_payload(), now_epoch_ms=NOW_MS, expected_pid=999)
        )


class LoadTests(unittest.TestCase):
    def test_reads_per_browser_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / f"{BROWSER_PID}.json"
            path.write_text(json.dumps(snapshot_payload()), encoding="utf-8")
            path.chmod(0o600)
            snapshots = load_bridge_snapshots(root, now_epoch_ms=NOW_MS)
            self.assertEqual(list(snapshots), [BROWSER_PID])

    def test_ignores_a_mismatched_file_name_and_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            real = root / "real.json"
            real.write_text(json.dumps(snapshot_payload()), encoding="utf-8")
            (root / "999.json").write_text(json.dumps(snapshot_payload()), encoding="utf-8")
            (root / f"{BROWSER_PID}.json").symlink_to(real)
            self.assertEqual(load_bridge_snapshots(root, now_epoch_ms=NOW_MS), {})

    def test_ignores_oversized_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / f"{BROWSER_PID}.json").write_text("x" * (33 * 1024), encoding="utf-8")
            self.assertEqual(load_bridge_snapshots(root, now_epoch_ms=NOW_MS), {})

    def test_keeps_the_highest_sequence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / f"{BROWSER_PID}.json").write_text(
                json.dumps(snapshot_payload(sequence=9)), encoding="utf-8"
            )
            snapshots = load_bridge_snapshots(root, now_epoch_ms=NOW_MS)
            self.assertEqual(snapshots[BROWSER_PID].sequence, 9)


class TitleTests(unittest.TestCase):
    def test_exact_and_product_suffix_titles_match(self) -> None:
        self.assertTrue(title_matches("Docs", "Docs"))
        self.assertTrue(title_matches("Docs - Mozilla Firefox", "Docs", "firefox"))
        self.assertTrue(title_matches("Docs — Zen Browser", "Docs", "zen-browser"))

    def test_a_prefix_of_another_page_does_not_match(self) -> None:
        self.assertFalse(title_matches("Docs - extra - Mozilla Firefox", "Docs", "firefox"))
        self.assertFalse(title_matches("Documentation - Firefox", "Docs", "firefox"))
        self.assertFalse(title_matches("Docs - SomethingElse", "Docs", "firefox"))

    def test_missing_titles_do_not_match(self) -> None:
        self.assertFalse(title_matches(None, "Docs", "firefox"))
        self.assertFalse(title_matches("Docs", "", "firefox"))


class BoundsTests(unittest.TestCase):
    WINDOW = OsWindow("0x1", "Docs", 100, width=1200, height=800, left=10, top=20)

    def test_size_within_tolerance_matches(self) -> None:
        from app.tracker.linux_browser import BrowserWindow

        self.assertTrue(bounds_match(self.WINDOW, BrowserWindow(3, True, False, width=1210, height=790), use_position=False))
        self.assertFalse(bounds_match(self.WINDOW, BrowserWindow(3, True, False, width=1400, height=800), use_position=False))

    def test_position_is_only_compared_when_requested(self) -> None:
        from app.tracker.linux_browser import BrowserWindow

        far = BrowserWindow(3, True, False, left=900, top=900, width=1200, height=800)
        self.assertTrue(bounds_match(self.WINDOW, far, use_position=False))
        self.assertFalse(bounds_match(self.WINDOW, far, use_position=True))

    def test_no_comparable_fields_is_unknown(self) -> None:
        from app.tracker.linux_browser import BrowserWindow

        self.assertIsNone(bounds_match(OsWindow("0x1", "Docs", 100), BrowserWindow(3, True, False), use_position=False))


class AssociationTests(unittest.TestCase):
    def associate(self, snapshot, *, windows=None, cache=None, identities_map=None, title="Docs - Mozilla Firefox", window_id="0x1", bounds=(0, 0, 1200, 800)):
        return associate_browser(
            window_class="firefox",
            window_title=title,
            window_pid=WINDOW_PID,
            window_id=window_id,
            window_bounds=bounds,
            browser_name="Firefox",
            snapshots={BROWSER_PID: snapshot},
            windows_for_pid=lambda _pid: os_windows(*(windows or ["0x1"])),
            cache=cache,
            identities=identities_map or identities(),
            position_is_global=True,
        )

    def test_accepts_a_unique_matching_window(self) -> None:
        association = self.associate(parsed())
        assert association is not None
        self.assertEqual(association.metadata.site_url, "https://www.example.com/docs")
        self.assertEqual(association.metadata.site_domain, "example.com")
        self.assertFalse(association.private)
        self.assertAlmostEqual(association.confidence, 0.8)

    def test_rejects_an_unrelated_process(self) -> None:
        unrelated = {
            WINDOW_PID: ProcessIdentity(pid=WINDOW_PID, parent_pid=1, uid=os.getuid()),
            BROWSER_PID: identities()[BROWSER_PID],
        }
        self.assertIsNone(self.associate(parsed(), identities_map=unrelated))

    def test_rejects_a_title_mismatch(self) -> None:
        self.assertIsNone(self.associate(parsed(), title="Something Else - Firefox"))

    def test_rejects_a_bounds_mismatch(self) -> None:
        self.assertIsNone(self.associate(parsed(), bounds=(0, 0, 400, 300)))

    def test_rejects_a_background_browser_window(self) -> None:
        payload = snapshot_payload()
        payload["window"]["focused"] = False
        snapshot = parse_bridge_snapshot(payload, now_epoch_ms=NOW_MS)
        assert snapshot is not None
        self.assertIsNone(self.associate(snapshot))

    def test_rejects_when_the_window_list_is_unavailable(self) -> None:
        association = associate_browser(
            window_class="firefox", window_title="Docs - Mozilla Firefox",
            window_pid=WINDOW_PID, window_id="0x1", window_bounds=(0, 0, 1200, 800),
            browser_name="Firefox", snapshots={BROWSER_PID: parsed()},
            windows_for_pid=lambda _pid: None, identities=identities(), position_is_global=True,
        )
        self.assertIsNone(association)

    def test_ambiguous_windows_fail_closed_then_use_a_learned_mapping(self) -> None:
        cache = AssociationCache()
        learned = self.associate(parsed(), windows=["0x1"], cache=cache)
        assert learned is not None
        ambiguous = self.associate(parsed(), windows=["0x1", "0x2"], cache=AssociationCache())
        self.assertIsNone(ambiguous)
        recovered = self.associate(parsed(), windows=["0x1", "0x2"], cache=cache)
        assert recovered is not None
        self.assertAlmostEqual(recovered.confidence, 0.7)

    def test_a_private_snapshot_reports_private_without_a_page(self) -> None:
        payload = snapshot_payload(
            tab=None, private=True,
            window={"id": 3, "focused": True, "incognito": True, "state": "normal"},
        )
        snapshot = parse_bridge_snapshot(payload, now_epoch_ms=NOW_MS)
        assert snapshot is not None
        association = self.associate(snapshot)
        assert association is not None
        self.assertTrue(association.private)
        self.assertTrue(association.metadata.private_window)
        self.assertIsNone(association.metadata.site_url)


if __name__ == "__main__":
    unittest.main()
