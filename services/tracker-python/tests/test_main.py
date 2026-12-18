import hashlib
import io
import json
import os
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import unittest
from contextlib import closing, nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from app import main as tracker_main
from app import process_liveness
from app.storage import db as tracker_storage
from app.storage.db import TrackerDatabase
from app.storage.live_tail import fetch_live_tail
from app.tracker import browser_content_policy, browser_history, windows_workspace
from app.tracker.adaptive_context import developer_diagnostics
from app.tracker.macos_workspace import Snapshot
from app.tracker.macos_audio_activity import ForegroundAudioSample
from app.tracker.power_state import PowerStateSample
from app.tracker.windows_workspace import build_snapshot as build_windows_snapshot
from app.tracker.windows_browser_uia import WindowsBrowserUiaResult
from app.tracker.windows_browser_capture import _UrlWorker
from tests.support_cleanup import temp_dir_closing_databases


class BrowserContentSettingsFailureTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = TrackerDatabase(Path(temp.name) / "tracker.sqlite3", perform_maintenance=False)
        self.addCleanup(self.db.close)
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        binding = patch.object(browser_content_policy, "_settings_path", None)
        binding.start()
        self.addCleanup(binding.stop)
        self.snapshot = Snapshot(
            observed_at="2026-10-19T09:00:05+00:00", app_name="Google Chrome",
            bundle_id="com.google.Chrome", window_title="Course - Chrome", source="windows-uia",
            site_url="https://example.org/course", site_domain="example.org",
            site_source="windows-uia-document",
        )
        # Windows raises this OS error from Path.resolve in Sentry 9H/9J.
        # Other hosts inject the equivalent OSError at the same boundary.
        if os.name == "nt":
            import ctypes
            self.error = ctypes.WinError(1450)
        else:
            self.error = OSError(1450, "synthetic insufficient system resources")

    def capture_without_optional_content(self, **kwargs):
        reader, describer = MagicMock(), MagicMock()
        self.snapshot.browser_content_context = windows_workspace.capture_windows_browser_content(
            self.snapshot, 42, timeout_seconds=0.6, clue_reader=reader, describer=describer,
        )
        self.assertIsNone(self.snapshot.browser_content_context)
        reader.assert_not_called()
        describer.assert_not_called()
        return self.snapshot

    def test_daemon_records_activity_when_optional_settings_path_is_unavailable(self):
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                browser_content_policy.save_content_setting(self.db, enabled)
                with self.db.connect() as conn:
                    before = conn.execute("SELECT COALESCE(SUM(duration_seconds), 0) FROM activity_segments").fetchone()[0]
                with patch.object(Path, "resolve", side_effect=self.error), patch.object(
                    tracker_main, "current_power_state", return_value=PowerStateSample(
                        observed_at=datetime(2026, 10, 19, 9, 0, 5, tzinfo=timezone.utc),
                        should_capture=True, reason="fixture-active",
                    )
                ), patch.object(tracker_main, "seconds_since_last_input", return_value=0.0), patch.object(
                    tracker_main, "current_snapshot", side_effect=self.capture_without_optional_content
                ), patch.object(tracker_main, "backfill_browser_history_context"):
                    self.assertIsNotNone(tracker_main._daemon_tick(self.db, None))
                with self.db.connect() as conn:
                    rows = conn.execute("SELECT * FROM activity_segments").fetchall()
                self.assertGreater(sum(row["duration_seconds"] for row in rows), before)
                self.assertEqual(rows[-1]["app_name"], self.snapshot.app_name)
                self.assertEqual(rows[-1]["window_title"], self.snapshot.window_title)
                self.assertIsNone(json.loads(rows[-1]["raw_context_json"]).get("browser_content_context"))
                self.assertEqual(self.db.get_meta("last_event_at"), self.snapshot.observed_at)
                self.assertEqual(self.db.get_meta("tracker_mode"), "tracking")
                self.assertIsNone(browser_content_policy.policy_snapshot())
                developer_diagnostics.apply_developer_diagnostics_env(self.db)
                self.assertEqual(browser_content_policy.policy_snapshot() is not None, enabled)

    def test_current_snapshot_survives_optional_settings_path_failure(self):
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                browser_content_policy.save_content_setting(self.db, enabled)
                with patch.object(tracker_main, "DB_PATH", self.db.path), patch.object(
                    tracker_main, "database", return_value=self.db
                ), patch.object(Path, "resolve", side_effect=self.error), patch.object(
                    tracker_main, "current_snapshot", side_effect=self.capture_without_optional_content
                ):
                    result = tracker_main.get_current_snapshot()
                self.assertTrue(result["ok"])
                self.assertEqual(result["data"]["appName"], self.snapshot.app_name)
                self.assertEqual(result["data"]["windowTitle"], self.snapshot.window_title)
                self.assertEqual(result["data"]["siteUrl"], self.snapshot.site_url)


class TrackerMainTests(unittest.TestCase):
    def assert_audio_diagnostics_reset(self, db: MagicMock, reason: str) -> None:
        db.set_meta_values.assert_any_call({
            "foreground_audio_detection_available": "false",
            "foreground_audio_active": "false",
            "foreground_audio_reason": reason,
            "passive_lease_remaining_seconds": "",
        })

    @unittest.skipUnless(sys.platform == "win32", "requires the Windows read-only file attribute")
    def test_cold_rule_and_project_reads_work_on_readonly_database(self) -> None:
        with temp_dir_closing_databases() as tmp:
            path = Path(tmp) / "tracker.sqlite3"
            db = TrackerDatabase(path, perform_maintenance=False)
            project = db.save_project({"name": "Fixture project"})
            rule = db.save_classification_rule({
                "targetKind": "app", "targetValue": "fixture.app",
                "category": "Work", "productivity": "focus",
            })
            started_at = "2026-11-30T09:00:00+00:00"
            ended_at = "2026-11-30T09:05:00+00:00"
            db.insert_segment({
                "started_at": started_at, "ended_at": ended_at, "duration_seconds": 300, "app_name": "Fixture editor",
            })
            with db.connect() as connection:
                segment_id = connection.execute("SELECT id FROM activity_segments").fetchone()["id"]
            db.save_project_assignments([{"segmentId": segment_id, "projectId": project["id"]}])
            db.save_project_window_assignments([{
                "windowId": "fixture-window", "windowStartedAt": started_at, "windowEndedAt": ended_at,
                "durationSeconds": 300, "projectId": project["id"],
                "segmentOverlaps": [{"segmentId": str(segment_id), "durationSeconds": 300}],
            }])
            assignments = db.get_project_assignments()
            window_assignments = db.get_project_window_assignments()
            self.assertEqual(len(assignments), 1)
            self.assertEqual(len(window_assignments), 1)
            db.close()
            with closing(sqlite3.connect(path)) as connection:
                self.assertEqual(connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0], "delete")
            original_bytes = path.read_bytes()
            original_inode = path.stat().st_ino
            with patch.object(tracker_main, "DB_PATH", path), patch.object(tracker_main, "_DATABASE_CACHE", None):
                path.chmod(stat.S_IREAD)
                try:
                    self.assertEqual(tracker_main.get_classification_rules({})["data"], [rule])
                    self.assertEqual(tracker_main.get_projects({})["data"], [project])
                    self.assertEqual(tracker_main.get_project_assignments({})["data"], assignments)
                    self.assertEqual(tracker_main.get_project_window_assignments({})["data"], window_assignments)
                    self.assertIsNone(tracker_main._DATABASE_CACHE)
                    with self.assertRaises(sqlite3.OperationalError) as raised:
                        tracker_main.save_project({"name": "Must remain unwritten"})
                    self.assertEqual(raised.exception.sqlite_errorcode, sqlite3.SQLITE_READONLY)
                    self.assertEqual(path.read_bytes(), original_bytes)
                    self.assertEqual(path.stat().st_ino, original_inode)
                finally:
                    path.chmod(stat.S_IREAD | stat.S_IWRITE)
                self.assertTrue(tracker_main.save_project({"name": "Writable again"})["ok"])
                self.assertEqual(path.stat().st_ino, original_inode)

    @unittest.skipUnless(sys.platform == "win32", "requires the Windows read-only file attribute")
    def test_serve_reads_day_timeline_from_a_readonly_database(self) -> None:
        with temp_dir_closing_databases() as tmp:
            path = Path(tmp) / "tracker.sqlite3"
            db = TrackerDatabase(path, perform_maintenance=False)
            start = "2026-11-30T09:00:00+00:00"
            end = "2026-11-30T09:05:00+00:00"
            db.insert_segment({
                "started_at": start, "ended_at": end,
                "duration_seconds": 300, "app_name": "Fixture editor",
            })
            expected = json.loads(db.encoded_timeline(start, end).json)
            self.assertEqual(len(expected), 1)
            db.close()
            with closing(sqlite3.connect(path)) as connection:
                self.assertEqual(connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0], "delete")
            original_bytes = path.read_bytes()
            inode = path.stat().st_ino

            def requests():
                yield json.dumps({"id": 1, "command": "get_timeline", "payload": {"start": start, "end": end}})
                day = datetime.fromisoformat(start).astimezone().date().isoformat()
                yield json.dumps({"id": 2, "command": "get_timeline", "payload": {"day": day}})
                yield json.dumps({"id": 3, "command": "save_project", "payload": {"name": "Rejected fixture"}})
                self.assertIsNone(tracker_main._DATABASE_CACHE)
                self.assertEqual(path.read_bytes(), original_bytes)
                self.assertEqual(path.stat().st_ino, inode)
                path.chmod(stat.S_IREAD | stat.S_IWRITE)
                yield json.dumps({"id": 4, "command": "save_project", "payload": {"name": "Writable fixture"}})

            output = io.StringIO()
            with patch.object(tracker_main, "DB_PATH", path), patch.object(
                tracker_main, "_DATABASE_CACHE", None
            ), patch.object(sys, "stdin", requests()), patch.object(sys, "stdout", output):
                path.chmod(stat.S_IREAD)
                try:
                    tracker_main.serve()
                finally:
                    path.chmod(stat.S_IREAD | stat.S_IWRITE)
            replies = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertEqual([reply["ok"] for reply in replies], [True, True, False, True], replies)
            self.assertIn("readonly database", replies[2]["error"])
            self.assertEqual(replies[0]["data"], expected)
            self.assertEqual(replies[1]["data"], expected)
            self.assertEqual(path.stat().st_ino, inode)

    @unittest.skipUnless(sys.platform == "win32", "requires the Windows read-only file attribute")
    def test_serve_reopens_a_readonly_wal_connection_for_the_next_request(self) -> None:
        with temp_dir_closing_databases() as tmp:
            path = Path(tmp) / "tracker.sqlite3"
            db = TrackerDatabase(path, perform_maintenance=False)
            saved = db.save_project({"name": "Original project"})
            db.close()
            inode = path.stat().st_ino

            def requests():
                yield json.dumps({"id": 1, "command": "get_projects"})
                yield json.dumps({"id": 2, "command": "save_project", "payload": {"name": "Rejected project"}})
                path.chmod(stat.S_IREAD | stat.S_IWRITE)
                yield json.dumps({"id": 3, "command": "save_project", "payload": {"name": "Explicit retry"}})
                yield json.dumps({"id": 4, "command": "get_projects"})

            output = io.StringIO()
            with patch.object(tracker_main, "DB_PATH", path), patch.object(
                tracker_main, "_DATABASE_CACHE", None
            ), patch.object(sys, "stdin", requests()), patch.object(sys, "stdout", output):
                path.chmod(stat.S_IREAD)
                try:
                    tracker_main.serve()
                finally:
                    path.chmod(stat.S_IREAD | stat.S_IWRITE)
            replies = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertEqual([reply["ok"] for reply in replies], [True, False, True, True])
            self.assertEqual(replies[0]["data"], [saved])
            self.assertEqual({project["name"] for project in replies[3]["data"]}, {"Original project", "Explicit retry"})
            self.assertEqual(path.stat().st_ino, inode)

    def test_requests_do_not_bootstrap_another_database_while_capture_is_unconfirmed(self) -> None:
        commands = (
            ("get_live_tail", {"day": "2026-11-08"}),
            ("get_timeline", {"day": "2026-11-08"}),
            ("get_projects", {}),
            ("save_project", {"name": "Synthetic recovery project"}),
        )
        for shape in ("missing", "empty", "legacy"):
            for running in (True, None):
                for command, payload in commands:
                    with self.subTest(shape=shape, running=running, command=command), temp_dir_closing_databases() as tmp:
                        path = Path(tmp) / "tracker.sqlite3"
                        if shape == "empty":
                            path.touch()
                        elif shape == "legacy":
                            with closing(sqlite3.connect(path)) as connection:
                                connection.execute("CREATE TABLE original_evidence (value TEXT)")
                                connection.execute("INSERT INTO original_evidence VALUES ('preserve')")
                                connection.commit()
                        original = path.read_bytes() if path.exists() else None
                        files = sorted(p.name for p in path.parent.iterdir())
                        with patch.object(tracker_main, "DB_PATH", path), patch.object(
                            tracker_main, "_DATABASE_CACHE", None
                        ), patch.object(tracker_main, "_observed_tracker_running", return_value=running):
                            with self.assertRaisesRegex(sqlite3.OperationalError, "database.*unavailable"):
                                tracker_main._dispatch({"command": command, "payload": payload})
                            self.assertIsNone(tracker_main._DATABASE_CACHE)
                        self.assertEqual(path.read_bytes() if path.exists() else None, original)
                        self.assertEqual(sorted(p.name for p in path.parent.iterdir()), files)

    def test_request_bootstrap_keeps_first_use_and_the_writable_cache(self) -> None:
        with temp_dir_closing_databases() as tmp:
            path = Path(tmp) / "tracker.sqlite3"
            with patch.object(tracker_main, "DB_PATH", path), patch.object(
                tracker_main, "_DATABASE_CACHE", None
            ), patch.object(tracker_main, "_observed_tracker_running", return_value=False) as observed:
                self.assertEqual(tracker_main.get_projects({}), {"ok": True, "data": [], "error": None})
                db = tracker_main._DATABASE_CACHE
                self.addCleanup(db.close)
                observed.assert_called_once_with()
                inode = path.stat().st_ino
                project = tracker_main.save_project({"name": "Synthetic first project"})
                self.assertTrue(project["ok"])
                self.assertEqual(tracker_main.get_projects({})["data"][0]["name"], "Synthetic first project")
                self.assertIs(tracker_main._DATABASE_CACHE, db)
                self.assertEqual(path.stat().st_ino, inode)
                observed.assert_called_once_with()

    def test_existing_request_database_does_not_need_a_process_query(self) -> None:
        with temp_dir_closing_databases() as tmp:
            path = Path(tmp) / "tracker.sqlite3"
            original = TrackerDatabase(path, perform_maintenance=False)
            original.set_meta("preserved_generation", "synthetic-existing")
            original.close()
            with patch.object(tracker_main, "DB_PATH", path), patch.object(
                tracker_main, "_DATABASE_CACHE", None
            ), patch.object(tracker_main, "_observed_tracker_running", return_value=None) as observed:
                self.assertTrue(tracker_main.get_projects({})["ok"])
                db = tracker_main._DATABASE_CACHE
                self.addCleanup(db.close)
                self.assertEqual(db.get_meta("preserved_generation"), "synthetic-existing")
                observed.assert_not_called()

    def test_request_database_preserves_verified_recovery_when_no_worker_is_running(self) -> None:
        from app.storage.database_maintenance import create_rotating_backup

        for running in (False, True, None):
            with self.subTest(running=running), temp_dir_closing_databases() as tmp:
                path = Path(tmp) / "tracker.sqlite3"
                original = TrackerDatabase(path, perform_maintenance=False)
                original.set_meta("preserved_generation", "synthetic-verified-backup")
                backup = create_rotating_backup(original.connect(), path, interval_seconds=0)
                self.assertIsNotNone(backup)
                original.close()
                corrupt = b"synthetic confirmed corruption"
                path.write_bytes(corrupt)
                with patch.object(tracker_main, "DB_PATH", path), patch.object(
                    tracker_main, "_DATABASE_CACHE", None
                ), patch.object(tracker_main, "_observed_tracker_running", return_value=running) as observed:
                    if running is False:
                        self.assertTrue(tracker_main.get_projects({})["ok"])
                        db = tracker_main._DATABASE_CACHE
                        self.addCleanup(db.close)
                        self.assertEqual(db.get_meta("preserved_generation"), "synthetic-verified-backup")
                        self.assertEqual(db.maintenance_result.restored_backup_path, backup)
                        self.assertEqual(db.maintenance_result.quarantined_path.read_bytes(), corrupt)
                        self.assertEqual(db.connect().execute("PRAGMA quick_check").fetchone()[0], "ok")
                    else:
                        with self.assertRaisesRegex(sqlite3.OperationalError, "database.*unavailable"):
                            tracker_main.get_projects({})
                        self.assertEqual(path.read_bytes(), corrupt)
                        self.assertIsNone(tracker_main._DATABASE_CACHE)
                    self.assertTrue(backup.exists())
                    observed.assert_called_once_with()

    @patch("app.main.sys.platform", "darwin")
    def test_daemon_first_use_initializes_under_its_existing_exclusive_lock(self) -> None:
        with temp_dir_closing_databases() as tmp:
            path = Path(tmp) / "tracker.sqlite3"
            owner = MagicMock()
            owner.is_alive.return_value = True
            owner.wait_until_exit.return_value = True
            with patch.object(tracker_main, "DB_PATH", path), patch.object(
                tracker_main, "_DATABASE_CACHE", None
            ), patch.object(tracker_main, "_observed_tracker_running", return_value=None) as observed, patch.object(
                tracker_main, "DaemonMaintenance"
            ), patch.object(tracker_main, "_maybe_create_periodic_backup", return_value=0.0), patch.object(
                tracker_main, "_maybe_ingest_dev_signals", return_value=0.0
            ), patch.object(tracker_main, "_daemon_tick", return_value=1.0) as tick, patch.object(
                tracker_main, "_close_loaded_macos_capture"
            ), patch.object(tracker_main, "_close_loaded_windows_capture"):
                tracker_main._daemon_with_owner(owner)
                db = tracker_main._DATABASE_CACHE
                self.addCleanup(db.close)
                self.assertTrue(path.exists())
                self.assertIsNotNone(db.get_meta(tracker_main.TRACKER_RUNTIME_FINGERPRINT_META_KEY))
                self.assertIsNotNone(db.get_meta("tracker_script_path"))
                self.assertEqual(db.connect().execute("PRAGMA quick_check").fetchone()[0], "ok")
                tick.assert_called_once()
                observed.assert_not_called()

    @unittest.skipIf(sys.platform == "win32", "Unix process inspection")
    def test_unix_process_queries_bound_a_real_stalled_helper(self) -> None:
        run = subprocess.run

        def stalled_ps(command, **kwargs):
            self.assertEqual(command[0], "ps")
            return run([sys.executable, "-c", "import time; time.sleep(2)"], **kwargs)

        for query in (
            lambda deadline: tracker_main._process_table(deadline=deadline),
            lambda deadline: tracker_main._process_command(12345, deadline=deadline),
        ):
            with self.subTest(query=query), patch.object(
                tracker_main.subprocess, "run", side_effect=stalled_ps
            ):
                started = time.monotonic()
                self.assertIsNone(query(started + 0.1))
                self.assertLess(time.monotonic() - started, 1.0)

    @unittest.skipIf(sys.platform == "win32", "Unix process inspection")
    def test_unix_exit_wait_bounds_a_stalled_state_query_without_confirming_exit(self) -> None:
        run = subprocess.run

        def stalled_ps(command, **kwargs):
            self.assertEqual(command[-1], "state=")
            return run([sys.executable, "-c", "import time; time.sleep(2)"], **kwargs)

        with patch.object(tracker_main.os, "waitpid", side_effect=ChildProcessError), patch.object(
            tracker_main, "_process_exists", return_value=True
        ), patch.object(tracker_main.subprocess, "run", side_effect=stalled_ps):
            started = time.monotonic()
            self.assertFalse(tracker_main._wait_for_process_exit(12345, timeout_seconds=0.1))
            self.assertLess(time.monotonic() - started, 1.0)

    @unittest.skipIf(sys.platform == "win32", "Unix process inspection")
    def test_unix_expired_process_queries_do_not_spawn_or_confirm_exit(self) -> None:
        with patch.object(tracker_main.subprocess, "run") as run, patch.object(
            tracker_main.os, "waitpid", side_effect=ChildProcessError
        ), patch.object(tracker_main, "_process_exists", return_value=True):
            deadline = time.monotonic() - 1
            self.assertIsNone(tracker_main._process_table(deadline=deadline))
            self.assertIsNone(tracker_main._process_command(12345, deadline=deadline))
            self.assertFalse(tracker_main._process_has_exited(12345, deadline=deadline))
        run.assert_not_called()

    @unittest.skipIf(sys.platform == "win32", "Unix process inspection")
    def test_unix_default_process_query_timeout_preserves_unknown_ownership(self) -> None:
        with patch.object(
            tracker_main.subprocess, "run", side_effect=subprocess.TimeoutExpired("ps", 3)
        ) as run:
            self.assertEqual(tracker_main._tracker_process_ownership(12345), "unknown")
        self.assertEqual(run.call_args.kwargs["timeout"], tracker_main.TRACKER_EXIT_TIMEOUT_SECONDS)

    def test_status_reads_committed_metadata_under_a_real_writer_lock(self) -> None:
        for platform in ("darwin", "win32"):
            for mode in ("tracking", "idle", "suppressed"):
                with self.subTest(platform=platform, mode=mode), temp_dir_closing_databases() as tmp:
                    path = Path(tmp) / "tracker.sqlite3"
                    db = TrackerDatabase(path, perform_maintenance=False)
                    last_event = "2026-10-04T09:00:00+00:00"
                    db.set_meta("last_event_at", last_event)
                    db.set_meta("tracker_mode", mode)
                    db.set_meta("idle_seconds", "210")
                    db.set_meta("idle_detection_available", "true")
                    connect = TrackerDatabase.connect

                    def fast_connect(instance):
                        connection = connect(instance)
                        connection.execute("PRAGMA busy_timeout = 1")
                        return connection

                    with closing(sqlite3.connect(path)) as writer, patch.object(
                        tracker_main, "DB_PATH", path
                    ), patch.object(tracker_main, "_DATABASE_CACHE", None), patch.object(
                        tracker_main.sys, "platform", platform
                    ), patch.object(tracker_main, "_observed_tracker_running", return_value=True), patch.object(
                        tracker_main, "accessibility_granted", return_value=False
                    ), patch.object(TrackerDatabase, "connect", fast_connect):
                        writer.execute("BEGIN IMMEDIATE")
                        writer.execute("UPDATE tracker_meta SET value = 'tracking' WHERE key = 'tracker_mode'")
                        result = tracker_main.get_status()
                        self.assertTrue(result["ok"])
                        self.assertTrue(result["data"]["running"])
                        self.assertEqual(result["data"]["trackerMode"], mode)
                        self.assertEqual(result["data"]["lastEventAt"], last_event)
                        self.assertEqual(result["data"]["idleSeconds"], 210.0)
                        self.assertTrue(result["data"]["idleDetectionAvailable"])
                        self.assertIsNone(tracker_main._DATABASE_CACHE)
                        self.assertTrue(writer.in_transaction)
                        self.assertEqual(db.connect().execute("SELECT COUNT(*) FROM activity_segments").fetchone()[0], 0)
                        writer.rollback()
                        # A status-only read cannot poison the writable cache.
                        writable = tracker_main.database()
                        self.assertFalse(writable.read_only)
                        writable.set_meta("status_read_write_probe", "ok")

    def test_status_preserves_unknown_windows_process_state_under_a_writer_lock(self) -> None:
        with temp_dir_closing_databases() as tmp:
            path = Path(tmp) / "tracker.sqlite3"
            TrackerDatabase(path, perform_maintenance=False).close()
            with closing(sqlite3.connect(path)) as writer, patch.object(
                tracker_main, "DB_PATH", path
            ), patch.object(tracker_main, "_DATABASE_CACHE", None), patch.object(
                tracker_main.sys, "platform", "win32"
            ), patch.object(tracker_main, "_observed_tracker_running", return_value=None):
                writer.execute("BEGIN IMMEDIATE")
                result = tracker_main.get_status()
                self.assertFalse(result["ok"])
                self.assertIsNone(result["data"])
                self.assertIn("running state is unconfirmed", result["error"])

    def test_status_reports_free_space_on_the_database_volume(self) -> None:
        # A full volume stops capture writes while status reads still work, so
        # status carries the free space the app shows (DRIFTY-MAC-NATIVE-81).
        with temp_dir_closing_databases() as tmp:
            target_dir = Path(tmp) / "volume"
            target_dir.mkdir()
            target = target_dir / "tracker.sqlite3"
            TrackerDatabase(target, perform_maintenance=False).close()
            link = Path(tmp) / "linked.sqlite3"
            link.symlink_to(target)
            measured = []

            def disk_usage(path):
                measured.append(Path(path))
                return type("Usage", (), {"total": 1 << 40, "used": 0, "free": 123_456_789})()

            common = (
                patch.object(tracker_main, "DB_PATH", link),
                patch.object(tracker_main, "_DATABASE_CACHE", None),
                patch.object(tracker_main, "_observed_tracker_running", return_value=True),
                patch.object(tracker_main, "accessibility_granted", return_value=True),
            )
            with common[0], common[1], common[2], common[3], patch.object(tracker_main.shutil, "disk_usage", disk_usage):
                result = tracker_main.get_status()
            self.assertTrue(result["ok"])
            self.assertEqual(result["data"]["storageFreeBytes"], 123_456_789)
            self.assertEqual(measured, [target_dir.resolve()])

            with common[0], common[1], common[2], common[3], patch.object(
                tracker_main.shutil, "disk_usage", side_effect=OSError("unreadable volume")
            ):
                result = tracker_main.get_status()
            self.assertTrue(result["ok"])
            self.assertIsNone(result["data"]["storageFreeBytes"])

    def test_status_retains_bootstrap_for_missing_or_uninitialized_databases(self) -> None:
        for exists in (False, True):
            with self.subTest(exists=exists), temp_dir_closing_databases() as tmp:
                path = Path(tmp) / "tracker.sqlite3"
                if exists:
                    sqlite3.connect(path).close()
                with patch.object(tracker_main, "DB_PATH", path), patch.object(
                    tracker_main, "_DATABASE_CACHE", None
                ), patch.object(tracker_main, "_observed_tracker_running", return_value=False), patch.object(
                    tracker_main, "accessibility_granted", return_value=False
                ):
                    result = tracker_main.get_status()
                    self.assertTrue(result["ok"])
                    self.assertFalse(result["data"]["running"])
                    self.assertIsNone(result["data"]["lastEventAt"])
                    self.assertEqual(result["data"]["trackerMode"], "idle")
                    db = tracker_main.database()
                    self.assertFalse(db.read_only)
                    db.set_meta("bootstrap_probe", "ok")

    def test_status_does_not_bootstrap_missing_or_empty_database_with_active_or_unknown_tracker(self) -> None:
        for exists in (False, True):
            for running in (True, None):
                with self.subTest(exists=exists, running=running), temp_dir_closing_databases() as tmp:
                    path = Path(tmp) / "tracker.sqlite3"
                    if exists:
                        sqlite3.connect(path).close()
                    with patch.object(tracker_main, "DB_PATH", path), patch.object(
                        tracker_main, "_DATABASE_CACHE", None
                    ), patch.object(tracker_main, "_observed_tracker_running", return_value=running), patch.object(
                        tracker_main, "accessibility_granted", return_value=False
                    ):
                        with self.assertRaisesRegex(sqlite3.OperationalError, "database.*unavailable"):
                            tracker_main.get_status()
                        self.assertIsNone(tracker_main._DATABASE_CACHE)
                        self.assertEqual(path.exists(), exists)
                        if exists:
                            self.assertEqual(path.stat().st_size, 0)

    @unittest.skipIf(sys.platform == "win32", "POSIX permits moving an open SQLite database directory")
    def test_status_does_not_reopen_a_relocated_live_database_at_its_old_path(self) -> None:
        with temp_dir_closing_databases() as tmp:
            live = Path(tmp) / "live"
            live.mkdir()
            path = live / "tracker.sqlite3"
            original = TrackerDatabase(path, perform_maintenance=False)
            original.set_meta("last_event_at", "2026-11-08T06:40:00+00:00")
            parked = Path(tmp) / "parked"
            live.rename(parked)
            live.mkdir()
            with patch.object(tracker_main, "DB_PATH", path), patch.object(
                tracker_main, "_DATABASE_CACHE", None
            ), patch.object(tracker_main, "_observed_tracker_running", return_value=True), patch.object(
                tracker_main, "accessibility_granted", return_value=False
            ):
                with self.assertRaisesRegex(sqlite3.OperationalError, "database.*unavailable"):
                    tracker_main.get_status()
                self.assertFalse(path.exists())
                self.assertIsNone(tracker_main._DATABASE_CACHE)
                self.assertEqual(original.get_meta("last_event_at"), "2026-11-08T06:40:00+00:00")
            original.close()

    def test_status_bootstrap_process_check_uses_the_callers_deadline(self) -> None:
        with temp_dir_closing_databases() as tmp:
            path = Path(tmp) / "tracker.sqlite3"
            deadline = time.monotonic() + 2
            with patch.object(tracker_main, "DB_PATH", path), patch.object(
                tracker_main, "_DATABASE_CACHE", None
            ), patch.object(tracker_main, "_observed_tracker_running", return_value=None) as observed:
                with self.assertRaisesRegex(sqlite3.OperationalError, "database.*unavailable"):
                    tracker_main.get_status(process_deadline=deadline)
                observed.assert_called_once_with(deadline=deadline)
                self.assertFalse(path.exists())

    def test_status_reads_legacy_metadata_without_migrating_or_inventing_capture(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.sqlite3"
            with closing(sqlite3.connect(path)) as writer:
                writer.execute("CREATE TABLE tracker_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                writer.executemany("INSERT INTO tracker_meta VALUES (?, ?)", [
                    ("tracker_mode", "idle"),
                    ("last_event_at", "2025-01-01T09:00:00+00:00"),
                ])
                writer.commit()
                writer.execute("BEGIN IMMEDIATE")
                with patch.object(tracker_main, "DB_PATH", path), patch.object(
                    tracker_main, "_DATABASE_CACHE", None
                ), patch.object(tracker_main, "_observed_tracker_running", return_value=True), patch.object(
                    tracker_main, "accessibility_granted", return_value=False
                ), patch.object(tracker_main, "database") as initialize:
                    result = tracker_main.get_status()
                    self.assertTrue(result["ok"])
                    self.assertTrue(result["data"]["running"])
                    self.assertEqual(result["data"]["trackerMode"], "idle")
                    self.assertEqual(result["data"]["lastEventAt"], "2025-01-01T09:00:00+00:00")
                    self.assertIsNone(result["data"]["idleSeconds"])
                    self.assertIsNone(result["data"]["idleDetectionAvailable"])
                    initialize.assert_not_called()
                tables = writer.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
                self.assertEqual(tables, [("tracker_meta",)])
                self.assertEqual(writer.execute("PRAGMA user_version").fetchone()[0], 0)

    def test_status_propagates_real_metadata_read_errors(self) -> None:
        with temp_dir_closing_databases() as tmp:
            path = Path(tmp) / "tracker.sqlite3"
            TrackerDatabase(path, perform_maintenance=False).close()
            with patch.object(tracker_main, "DB_PATH", path), patch.object(
                tracker_main, "_DATABASE_CACHE", None
            ), patch.object(
                TrackerDatabase, "get_meta", side_effect=sqlite3.OperationalError("disk I/O error")
            ):
                with self.assertRaisesRegex(sqlite3.OperationalError, "disk I/O error"):
                    tracker_main.get_status()

    def test_status_does_not_replace_an_existing_invalid_metadata_schema(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "tracker.sqlite3"
            with closing(sqlite3.connect(path)) as connection:
                connection.execute("CREATE TABLE tracker_meta (unexpected TEXT)")
                connection.commit()
            with patch.object(tracker_main, "DB_PATH", path), patch.object(
                tracker_main, "_DATABASE_CACHE", None
            ), patch.object(tracker_main, "database") as initialize:
                with self.assertRaisesRegex(sqlite3.OperationalError, "no such column"):
                    tracker_main.get_status()
                initialize.assert_not_called()

    def test_stop_preserves_cleanup_write_error_but_status_confirms_stopped_under_lock(self) -> None:
        with temp_dir_closing_databases() as tmp:
            path = Path(tmp) / "tracker.sqlite3"
            db = TrackerDatabase(path, perform_maintenance=False)
            db.set_meta("tracker_mode", "tracking")
            db.set_meta("last_event_at", "2026-10-04T09:00:00+00:00")
            connect = TrackerDatabase.connect

            def fast_connect(instance):
                connection = connect(instance)
                connection.execute("PRAGMA busy_timeout = 1")
                return connection

            observed_status = []
            get_status = tracker_main.get_status

            def status(**kwargs):
                result = get_status(**kwargs)
                observed_status.append(result)
                return result

            with closing(sqlite3.connect(path)) as writer, patch.object(
                tracker_main, "DB_PATH", path
            ), patch.object(tracker_main, "_DATABASE_CACHE", None), patch.object(
                tracker_main, "_process_table", return_value={}
            ), patch.object(tracker_main, "accessibility_granted", return_value=False), patch.object(
                tracker_main, "get_status", side_effect=status
            ), patch.object(TrackerDatabase, "connect", fast_connect), patch.object(
                tracker_main.subprocess, "Popen"
            ) as spawn, patch.object(
                # Live volume free space changes between the two reads compared below.
                tracker_main, "_tracker_storage_free_bytes", return_value=1 << 30
            ):
                writer.execute("BEGIN IMMEDIATE")
                with self.assertRaisesRegex(sqlite3.OperationalError, "database is locked"):
                    tracker_main.stop_tracking()
                self.assertEqual(len(observed_status), 1)
                self.assertTrue(observed_status[0]["ok"])
                self.assertFalse(observed_status[0]["data"]["running"])
                self.assertEqual(observed_status[0]["data"]["trackerMode"], "idle")
                self.assertEqual(get_status(), observed_status[0])
                self.assertTrue(writer.in_transaction)
                spawn.assert_not_called()
                writer.rollback()
                self.assertEqual(db.connect().execute("SELECT COUNT(*) FROM activity_segments").fetchone()[0], 0)

    def test_windows_status_without_pid_refuses_unreadable_process_table(self) -> None:
        db = MagicMock()
        db.get_meta.return_value = None
        with patch.object(tracker_main.sys, "platform", "win32"), patch.object(
            tracker_main, "database", return_value=db
        ), patch.object(
            tracker_main, "_status_database", return_value=nullcontext(db)
        ), patch.object(tracker_main, "_read_tracker_pid", return_value=None), patch.object(
            tracker_main, "_process_table", return_value=None
        ) as inspect, patch.object(tracker_main, "accessibility_granted", return_value=True):
            status = tracker_main._dispatch({"command": "get_status", "payload": {}})
            self.assertFalse(status["ok"])
            self.assertIsNone(status["data"])
            self.assertIn("Unable to inspect", status["error"])
            inspect.assert_called_once_with()
            # Other boolean callers retain their existing unknown fallback.
            self.assertIs(tracker_main.is_running(), False)

    def test_windows_status_without_pid_accepts_a_readable_empty_process_table(self) -> None:
        db = MagicMock()
        db.get_meta.return_value = None
        with patch.object(tracker_main.sys, "platform", "win32"), patch.object(
            tracker_main, "database", return_value=db
        ), patch.object(tracker_main, "_read_tracker_pid", return_value=None), patch.object(
            tracker_main, "_process_table", return_value={}
        ), patch.object(tracker_main, "accessibility_granted", return_value=True):
            status = tracker_main.get_status()
        self.assertTrue(status["ok"])
        self.assertIs(status["data"]["running"], False)
        self.assertEqual(status["data"]["trackerMode"], "idle")

    def test_windows_status_keeps_a_live_pid_running_when_ownership_is_unknown(self) -> None:
        db = MagicMock()
        db.get_meta.return_value = None
        with patch.object(tracker_main.sys, "platform", "win32"), patch.object(
            tracker_main, "database", return_value=db
        ), patch.object(
            tracker_main, "_status_database", return_value=nullcontext(db)
        ), patch.object(tracker_main, "_read_tracker_pid", return_value=501), patch.object(
            tracker_main, "_process_exists", return_value=True
        ), patch.object(tracker_main, "_process_command", return_value=None), patch.object(
            tracker_main, "_process_table", return_value=None
        ) as inspect, patch.object(tracker_main, "accessibility_granted", return_value=True):
            status = tracker_main.get_status()
        self.assertTrue(status["ok"])
        self.assertIs(status["data"]["running"], True)
        inspect.assert_not_called()

    def test_macos_status_retains_its_unreadable_table_fallback(self) -> None:
        db = MagicMock()
        db.get_meta.return_value = None
        with patch.object(tracker_main.sys, "platform", "darwin"), patch.object(
            tracker_main, "database", return_value=db
        ), patch.object(
            tracker_main, "_status_database", return_value=nullcontext(db)
        ), patch.object(tracker_main, "_read_tracker_pid", return_value=None), patch.object(
            tracker_main, "_process_table", return_value=None
        ), patch.object(tracker_main, "accessibility_granted", return_value=True):
            status = tracker_main.get_status()
        self.assertTrue(status["ok"])
        self.assertIs(status["data"]["running"], False)
        self.assertEqual(status["data"]["trackerMode"], "idle")

    def test_windows_status_expired_budget_does_not_query_or_confirm_stopped(self) -> None:
        from app import windows_process_table as process_table

        db = MagicMock()
        db.get_meta.return_value = None
        process_table.invalidate_process_table_cache()
        try:
            with patch.object(tracker_main.sys, "platform", "win32"), patch.object(
                tracker_main.time, "monotonic", return_value=100.0
            ), patch.object(tracker_main, "database", return_value=db), patch.object(
                tracker_main, "_status_database", return_value=nullcontext(db)
            ), patch.object(
                tracker_main, "_read_tracker_pid", return_value=None
            ), patch.object(tracker_main, "accessibility_granted", return_value=True), patch.object(
                process_table.subprocess, "run"
            ) as query:
                status = tracker_main.get_status(process_deadline=100.0)
            self.assertFalse(status["ok"])
            self.assertIsNone(status["data"])
            query.assert_not_called()
        finally:
            process_table.invalidate_process_table_cache()

    def test_windows_start_preserves_a_status_error_for_an_existing_daemon(self) -> None:
        db = MagicMock()
        db.get_meta.return_value = None
        command = f'"{sys.executable}" "{tracker_main._current_script_path()}" daemon --db "{tracker_main.DB_PATH}"'
        with patch.object(tracker_main.sys, "platform", "win32"), patch.object(
            tracker_main, "database", return_value=db
        ), patch.object(
            tracker_main, "_status_database", return_value=nullcontext(db)
        ), patch.object(tracker_main, "_read_tracker_pid", return_value=None), patch.object(
            tracker_main, "_process_table", side_effect=[{501: command}, None]
        ), patch.object(tracker_main, "_reconcile_pid_record"), patch.object(
            tracker_main, "_running_daemon_matches_current_runtime", return_value=True
        ), patch.object(tracker_main, "accessibility_granted", return_value=True), patch.object(
            tracker_main.subprocess, "Popen"
        ) as spawn:
            status = tracker_main._start_tracking_locked()
        self.assertFalse(status["ok"])
        self.assertIsNone(status["data"])
        self.assertIn("Unable to inspect", status["error"])
        spawn.assert_not_called()

    def test_windows_start_poll_preserves_a_status_error(self) -> None:
        db = MagicMock()
        db.get_meta.return_value = None
        with patch.object(tracker_main.sys, "platform", "win32"), patch.object(
            tracker_main, "database", return_value=db
        ), patch.object(
            tracker_main, "_status_database", return_value=nullcontext(db)
        ), patch.object(tracker_main, "_read_tracker_pid", return_value=None), patch.object(
            tracker_main, "_process_table", side_effect=[{}, {}, None]
        ), patch.object(tracker_main, "_reconcile_pid_record"), patch.object(
            tracker_main, "_invalidate_process_table"
        ), patch.object(tracker_main, "accessibility_granted", return_value=True), patch.object(
            tracker_main.subprocess, "Popen"
        ) as spawn, patch.object(tracker_main.time, "sleep"), patch.object(
            tracker_main, "TRACKER_START_TIMEOUT_SECONDS", 0.0
        ), patch.object(tracker_main, "_detached_spawn_kwargs", return_value={}
        ):
            status = tracker_main._start_tracking_locked()
        self.assertFalse(status["ok"])
        self.assertIsNone(status["data"])
        self.assertIn("Unable to inspect", status["error"])
        spawn.assert_called_once()

    def test_windows_stop_and_follow_up_status_do_not_confirm_an_unreadable_table(self) -> None:
        db = MagicMock()
        db.get_meta.return_value = None
        with patch.object(tracker_main.sys, "platform", "win32"), patch.object(
            tracker_main, "database", return_value=db
        ), patch.object(
            tracker_main, "_status_database", return_value=nullcontext(db)
        ), patch.object(tracker_main, "_read_tracker_pid", return_value=None), patch.object(
            tracker_main, "_process_table", side_effect=[{}, {}, None, None]
        ), patch.object(tracker_main, "_reconcile_pid_record"), patch.object(
            tracker_main, "_invalidate_process_table"
        ), patch.object(tracker_main, "accessibility_granted", return_value=True):
            stopped = tracker_main._stop_tracking_locked()
            follow_up = tracker_main._dispatch({"command": "get_status", "payload": {}})
        for status in (stopped, follow_up):
            self.assertFalse(status["ok"])
            self.assertIsNone(status["data"])
            self.assertIn("Unable to inspect", status["error"])
        db.set_meta.assert_not_called()

    def test_status_skips_only_explicit_mac_native_permission_probe(self) -> None:
        for platform_name, payload, should_probe in (
            ("darwin", {}, True),
            ("darwin", {"skipAccessibilityProbe": True}, False),
            ("darwin", {"skipAccessibilityProbe": "true"}, True),
            ("win32", {"skipAccessibilityProbe": True}, True),
        ):
            with self.subTest(platform=platform_name, payload=payload):
                with patch.object(tracker_main, "database"), patch.object(
                    tracker_main, "is_running", return_value=False
                ), patch.object(tracker_main, "_read_tracker_pid", return_value=None), patch.object(
                    tracker_main, "_process_table", return_value={}
                ), patch.object(tracker_main.sys, "platform", platform_name), patch.object(
                    tracker_main, "accessibility_granted", return_value=True
                ) as probe:
                    result = tracker_main.COMMANDS["get_status"](payload)
                self.assertTrue(result["ok"])
                self.assertEqual(result["data"]["accessibilityGranted"], should_probe)
                self.assertEqual(probe.call_count, int(should_probe))

    def test_windows_stop_uses_cooperative_shutdown_instead_of_sigterm(self) -> None:
        command = f'"{sys.executable}" "{tracker_main._current_script_path()}" daemon --db "{tracker_main.DB_PATH}"'
        windows_stop = MagicMock(return_value="cooperative")
        with patch.object(tracker_main.sys, "platform", "win32"), patch.object(
            tracker_main, "_process_exists", return_value=True
        ), patch.object(tracker_main, "_process_command", return_value=command), patch.object(
            tracker_main, "_wait_for_process_exit", return_value=True
        ), patch.object(tracker_main, "_remove_pid_record_if_owned") as remove_pid, patch(
            "app.main.os.kill"
        ) as kill, patch.dict(sys.modules, {
            "app.windows_daemon_shutdown": SimpleNamespace(stop_windows_tracker_daemon=windows_stop)
        }):
            ownership = tracker_main._stop_verified_tracker_daemon(501)

        self.assertEqual(ownership, "tracker")
        kill.assert_not_called()
        windows_stop.assert_called_once()
        self.assertEqual(windows_stop.call_args.args[:2], (501, tracker_main.DB_PATH))
        remove_pid.assert_called_once_with(501)

    def test_windows_stop_fresh_database_recheck_refuses_changed_command(self) -> None:
        owned = f'"{sys.executable}" "{tracker_main._current_script_path()}" daemon --db "{tracker_main.DB_PATH}"'
        other = f'"{sys.executable}" "{tracker_main._current_script_path()}" daemon --db "{tracker_main.DB_PATH}.other"'
        def stop(pid, db, executable, verify, timeout, **kwargs):
            self.assertFalse(verify())
            raise PermissionError("changed database")
        windows_stop = MagicMock(side_effect=stop)
        with patch.object(tracker_main.sys, "platform", "win32"), patch.object(
            tracker_main, "_process_exists", return_value=True
        ), patch.object(tracker_main, "_process_command", side_effect=[owned, owned, other]), patch.object(
            tracker_main, "_invalidate_process_table"
        ) as invalidate, patch.object(tracker_main, "_remove_pid_record_if_owned") as remove_pid, patch(
            "app.main.os.kill"
        ) as kill, patch.dict(sys.modules, {
            "app.windows_daemon_shutdown": SimpleNamespace(stop_windows_tracker_daemon=windows_stop)
        }):
            with self.assertRaises(PermissionError):
                tracker_main._stop_verified_tracker_daemon(501)
        invalidate.assert_called_once(); kill.assert_not_called(); remove_pid.assert_not_called()

    def test_windows_stop_failure_preserves_pid_and_returns_observed_running_status(self) -> None:
        with TemporaryDirectory() as tmp, patch.object(tracker_main, "DB_PATH", Path(tmp) / "owned.sqlite3"):
            tracker_main._write_tracker_pid(501)
            command = f'"{sys.executable}" "{tracker_main._current_script_path()}" daemon --db "{tracker_main.DB_PATH}"'
            windows_stop = MagicMock(side_effect=TimeoutError("verified daemon did not exit"))
            with patch.object(tracker_main.sys, "platform", "win32"), patch.object(
                tracker_main, "_process_table", return_value={501: command}
            ), patch.object(tracker_main, "_process_command", return_value=command), patch.object(
                tracker_main, "_process_exists", return_value=True
            ), patch.object(tracker_main, "get_status", return_value={"data": {"running": True}}), patch(
                "app.main.os.kill"
            ) as kill, patch.dict(sys.modules, {
                "app.windows_daemon_shutdown": SimpleNamespace(stop_windows_tracker_daemon=windows_stop)
            }):
                result = tracker_main.stop_tracking()
            self.assertFalse(result["ok"])
            self.assertTrue(result["data"]["running"])
            self.assertIn("did not exit", result["error"])
            self.assertEqual(tracker_main._read_tracker_pid(), 501)
            kill.assert_not_called()

    def test_windows_stop_refreshes_cached_source_command_and_confirms_cooperative_exit(self) -> None:
        from app import windows_process_table as process_table

        with TemporaryDirectory() as tmp, patch.object(tracker_main, "DB_PATH", Path(tmp) / "owned.sqlite3"):
            tracker_main.state_dir().mkdir(parents=True)
            tracker_main._write_tracker_pid(501)
            command = f'"{sys.executable}" "{tracker_main._current_script_path()}" daemon --db "{tracker_main.DB_PATH}"'
            stopped = False
            queried_states = []

            def query(*args, **kwargs):
                queried_states.append(stopped)
                rows = [] if stopped else [{"ProcessId": 501, "CommandLine": command}]
                return subprocess.CompletedProcess(args[0], 0, stdout=json.dumps(rows).encode("utf-16le"))

            def cooperative_stop(pid, db_path, executable, verify, timeout, **kwargs):
                nonlocal stopped
                queries_before_recheck = len(queried_states)
                self.assertTrue(verify())
                self.assertGreater(len(queried_states), queries_before_recheck)
                stopped = True
                return "cooperative"

            windows_stop = MagicMock(side_effect=cooperative_stop)
            with patch.object(tracker_main.sys, "platform", "win32"), patch.object(
                process_table, "_cached_table", {501: command}
            ), patch.object(process_table, "_cached_at", 10.0), patch.object(
                process_table.time, "monotonic", return_value=10.0
            ), patch.object(process_table.subprocess, "run", side_effect=query), patch.object(
                tracker_main, "_process_exists", return_value=True
            ), patch.object(tracker_main, "database", return_value=MagicMock()), patch.object(
                tracker_main, "get_status", return_value={"data": {"running": False}}
            ), patch("app.main.os.kill") as kill, patch.dict(sys.modules, {
                "app.windows_daemon_shutdown": SimpleNamespace(stop_windows_tracker_daemon=windows_stop)
            }):
                result = tracker_main.stop_tracking()

            self.assertTrue(result["ok"], result)
            windows_stop.assert_called_once()
            self.assertEqual(windows_stop.call_args.args[:3],
                             (501, tracker_main.DB_PATH, Path(sys.executable).expanduser().resolve()))
            self.assertEqual(windows_stop.call_args.kwargs, {"source_runtime": True, "deadline": 19.0})
            self.assertTrue(queried_states[-1], "stop confirmation must query after cooperative exit")
            self.assertFalse(tracker_main.pid_path().exists())
            kill.assert_not_called()

    def test_windows_stop_initial_query_and_failure_status_share_one_wall_budget(self) -> None:
        from app import windows_process_table as process_table

        run = subprocess.run

        def slow_query(*args, **kwargs):
            return run([sys.executable, "-c", "import time; time.sleep(2); print('[]')"], **kwargs)

        db = MagicMock()
        db.get_meta.return_value = None
        process_table.invalidate_process_table_cache()
        try:
            with TemporaryDirectory() as tmp, patch.object(
                tracker_main, "DB_PATH", Path(tmp) / "owned.sqlite3"
            ):
                tracker_main._write_tracker_pid(501)
                with patch.object(tracker_main.sys, "platform", "win32"), patch.object(
                    tracker_main, "TRACKER_EXIT_TIMEOUT_SECONDS", 0.2
                ), patch.object(tracker_main, "database", return_value=db), patch.object(
                    tracker_main, "_status_database", return_value=nullcontext(db)
                ), patch.object(
                    tracker_main, "accessibility_granted", return_value=True
                ), patch.object(tracker_main, "_process_exists", return_value=True), patch.object(
                    tracker_main, "_stop_verified_tracker_daemon"
                ) as stop, patch.object(process_table.subprocess, "run", side_effect=slow_query) as query:
                    started = time.monotonic()
                    result = tracker_main.stop_tracking()
                    elapsed = time.monotonic() - started

                self.assertGreaterEqual(elapsed, 0.15)
                self.assertLess(elapsed, 1.25)
                self.assertFalse(result["ok"])
                self.assertIn("Unable to inspect", result["error"])
                self.assertTrue(result["data"]["running"])
                self.assertEqual(tracker_main._read_tracker_pid(), 501)
                query.assert_called_once()  # No fresh 20s status query after expiry.
                stop.assert_not_called()
        finally:
            process_table.invalidate_process_table_cache()

    def test_windows_stop_expired_unknown_snapshot_without_pid_is_not_confirmed(self) -> None:
        from app import windows_process_table as process_table

        now = 0.0

        def late_query(*args, **kwargs):
            nonlocal now
            now = tracker_main.TRACKER_EXIT_TIMEOUT_SECONDS
            return MagicMock(returncode=0, stdout="[]".encode("utf-16le"))

        db = MagicMock()
        db.get_meta.return_value = None
        process_table.invalidate_process_table_cache()
        try:
            with TemporaryDirectory() as tmp, patch.object(
                tracker_main, "DB_PATH", Path(tmp) / "owned.sqlite3"
            ), patch.object(tracker_main.sys, "platform", "win32"), patch.object(
                tracker_main.time, "monotonic", side_effect=lambda: now
            ), patch.object(tracker_main, "database", return_value=db), patch.object(
                tracker_main, "_status_database", return_value=nullcontext(db)
            ), patch.object(
                tracker_main, "accessibility_granted", return_value=True
            ), patch.object(tracker_main, "_read_tracker_pid", return_value=None), patch.object(
                tracker_main, "_stop_verified_tracker_daemon"
            ) as stop, patch.object(process_table.subprocess, "run", side_effect=late_query) as query:
                result = tracker_main.stop_tracking()

            self.assertFalse(result["ok"])
            self.assertIn("Unable to inspect", result["error"])
            self.assertIsNone(result["data"])
            self.assertIsNone(process_table._cached_table)
            query.assert_called_once()
            stop.assert_not_called()
        finally:
            process_table.invalidate_process_table_cache()

    def test_windows_stop_confirmation_and_status_share_one_wall_budget(self) -> None:
        from app import windows_process_table as process_table

        run = subprocess.run
        calls = 0

        def query(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return subprocess.CompletedProcess(args[0], 0, stdout="[]".encode("utf-16le"))
            return run([sys.executable, "-c", "import time; time.sleep(2); print('[]')"], **kwargs)

        db = MagicMock()
        db.get_meta.return_value = None
        process_table.invalidate_process_table_cache()
        try:
            with patch.object(tracker_main.sys, "platform", "win32"), patch.object(
                tracker_main, "TRACKER_EXIT_TIMEOUT_SECONDS", 0.2
            ), patch.object(tracker_main, "database", return_value=db), patch.object(
                tracker_main, "_status_database", return_value=nullcontext(db)
            ), patch.object(
                tracker_main, "accessibility_granted", return_value=True
            ), patch.object(tracker_main, "_read_tracker_pid", return_value=None), patch.object(
                tracker_main, "_reconcile_pid_record"
            ), patch.object(process_table.subprocess, "run", side_effect=query) as cim:
                started = time.monotonic()
                result = tracker_main.stop_tracking()
                elapsed = time.monotonic() - started
            self.assertGreaterEqual(elapsed, 0.15)
            self.assertLess(elapsed, 1.25)
            self.assertFalse(result["ok"])
            self.assertIn("Unable to confirm", result["error"])
            self.assertEqual(cim.call_count, 2)  # No third status CIM after expiry.
        finally:
            process_table.invalidate_process_table_cache()

    def _stop_simulated_windows_legacy_daemons(self, count: int):
        from app import windows_daemon_shutdown as shutdown
        from app import windows_process_table as process_table

        # Exercise public Stop, real command parsing/cache and the native Stop
        # algorithm. Only CIM transport, native handles and the clock are fake.
        now = 100.0
        active = set(range(501, 501 + count))
        handles = {pid: object() for pid in active}
        owners = {handle: pid for pid, handle in handles.items()}
        bound_at = []
        forced = []
        closed = []
        queries = []
        process_deadlines = []
        read_process_table = tracker_main._process_table

        def inspect_process_table(**kwargs):
            process_deadlines.append(kwargs.get("deadline"))
            return read_process_table(**kwargs)

        def open_process(pid):
            bound_at.append((pid, now))
            return handles[pid] if pid in active else None

        def wait(handle, seconds):
            nonlocal now
            self.assertIn(handle, owners)
            if owners[handle] not in active:
                return True
            now += seconds
            return False

        def terminate(handle):
            self.assertIn(handle, owners)
            forced.append(owners[handle])
            active.remove(owners[handle])

        api = SimpleNamespace(
            open_process=open_process,
            validate_process=lambda handle, executable, source: 1000 + owners[handle],
            wait=wait,
            open_event=lambda name: None,  # A legacy daemon has no Stop event.
            terminate=terminate,
            close=closed.append,
        )
        process_table.invalidate_process_table_cache()
        try:
            with TemporaryDirectory() as tmp, patch.object(
                tracker_main, "DB_PATH", Path(tmp) / "owned.sqlite3"
            ):
                command = f'"{sys.executable}" "{tracker_main._current_script_path()}" daemon --db "{tracker_main.DB_PATH}"'
                foreign = command.replace(str(tracker_main.DB_PATH), str(tracker_main.DB_PATH) + ".other")

                def query(*args, **kwargs):
                    nonlocal now
                    queries.append((now, kwargs["timeout"]))
                    if kwargs["timeout"] <= 0.25:
                        now += kwargs["timeout"]
                        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])
                    now += 0.25
                    rows = [{"ProcessId": pid, "CommandLine": command} for pid in active]
                    # Unrelated namespaces cannot buy a larger Stop budget.
                    rows.extend({"ProcessId": pid, "CommandLine": foreign} for pid in range(900, 920))
                    return subprocess.CompletedProcess(args[0], 0, stdout=json.dumps(rows).encode("utf-16le"))

                db = MagicMock()
                db.get_meta.return_value = None
                with patch.object(tracker_main.sys, "platform", "win32"), patch.object(
                    tracker_main.time, "monotonic", side_effect=lambda: now
                ), patch.object(process_table.subprocess, "run", side_effect=query), patch.object(
                    tracker_main, "_process_exists", side_effect=lambda pid: pid in active
                ), patch.object(shutdown, "_NativeApi", return_value=api), patch.object(
                    tracker_main, "database", return_value=db
                ), patch.object(
                    tracker_main, "_status_database", return_value=nullcontext(db)
                ), patch.object(tracker_main, "_process_table", side_effect=inspect_process_table), patch.object(
                    tracker_main, "accessibility_granted", return_value=True
                ), patch(
                    "app.main.os.kill"
                ) as kill, patch.object(shutdown.sys, "stderr", MagicMock()):
                    result = tracker_main.stop_tracking()
                kill.assert_not_called()
                self.assertEqual(len(closed), len(bound_at))
                return result, now - 100.0, active, forced, bound_at, queries, process_deadlines[-1]
        finally:
            process_table.invalidate_process_table_cache()

    def test_windows_stop_preserves_each_legacy_daemons_cooperative_wait(self) -> None:
        result, elapsed, active, forced, bound_at, queries, status = self._stop_simulated_windows_legacy_daemons(4)
        self.assertTrue(result["ok"], result)
        self.assertFalse(active)
        self.assertEqual(forced, [501, 502, 503, 504])
        self.assertEqual(len(bound_at), 4)
        self.assertGreater(elapsed, 8.0)  # Four full 2s windows on the fake clock.
        self.assertLessEqual(elapsed, 18.0)
        self.assertTrue(all(timeout <= 118.0 - started for started, timeout in queries))
        self.assertLessEqual(status, 118.0)
        self.assertLessEqual(status - (100.0 + elapsed), 3.0)

    def test_windows_stop_many_legacy_daemons_share_a_fixed_operation_cap(self) -> None:
        result, elapsed, active, forced, bound_at, queries, status = self._stop_simulated_windows_legacy_daemons(12)
        self.assertFalse(result["ok"])
        self.assertIsNone(result["data"])
        self.assertIn("deadline", result["error"])
        self.assertTrue(active)
        self.assertGreater(len(forced), 1)
        self.assertLess(len(forced), 12)
        self.assertAlmostEqual(elapsed, 24.0)
        self.assertTrue(all(started < 124.0 for _, started in bound_at))
        self.assertTrue(all(started < 124.0 and timeout <= 124.0 - started for started, timeout in queries))
        self.assertEqual(status, 124.0)

    def test_windows_stop_prebinding_queries_keep_the_overall_budget(self) -> None:
        now = 100.0
        command = f'"{sys.executable}" "{tracker_main._current_script_path()}" daemon --db "{tracker_main.DB_PATH}"'
        deadlines = []

        def inspect(pid, *, deadline):
            nonlocal now
            deadlines.append(deadline)
            if len(deadlines) == 1:
                now += 3.1  # Still inside overall, before native Stop starts.
            return command

        windows_stop = MagicMock(return_value="cooperative")
        with patch.object(tracker_main.sys, "platform", "win32"), patch.object(
            tracker_main.time, "monotonic", side_effect=lambda: now
        ), patch.object(tracker_main, "_process_exists", return_value=True), patch.object(
            tracker_main, "_process_command", side_effect=inspect
        ), patch.object(tracker_main, "_remove_pid_record_if_owned"), patch.dict(sys.modules, {
            "app.windows_daemon_shutdown": SimpleNamespace(stop_windows_tracker_daemon=windows_stop)
        }):
            self.assertEqual(tracker_main._stop_verified_tracker_daemon(501, deadline=118.0), "tracker")
        self.assertEqual(deadlines, [118.0, 118.0])
        self.assertEqual(windows_stop.call_args.args[4], 3.0)
        self.assertEqual(windows_stop.call_args.kwargs["deadline"], 118.0)

    def test_public_cli_dispatch_does_not_match_internal_argument_values(self) -> None:
        self.assertFalse(
            tracker_main._is_public_cli_invocation(
                ["--db", "status", "--request-json", '{"command":"get_status"}']
            )
        )

    def test_public_cli_dispatch_accepts_commands_overrides_and_unknown_commands(self) -> None:
        self.assertTrue(
            tracker_main._is_public_cli_invocation(
                ["--db", "/tmp/status", "summary", "--day", "2026-08-05"]
            )
        )
        self.assertTrue(tracker_main._is_public_cli_invocation(["unknown-command"]))
        self.assertFalse(tracker_main._is_public_cli_invocation(["serve", "--db", "/tmp/status"]))

    def test_public_cli_dispatch_preserves_legacy_modes_after_global_options(self) -> None:
        self.assertFalse(tracker_main._is_public_cli_invocation(["--db", "/tmp/db", "daemon"]))
        self.assertFalse(tracker_main._is_public_cli_invocation(["--db=/tmp/db", "serve"]))
        self.assertFalse(
            tracker_main._is_public_cli_invocation(
                ["--smoke-id", "drifty-sentry-smoke-abcdef", tracker_main.SENTRY_SMOKE_MODE]
            )
        )
        self.assertTrue(
            tracker_main._is_public_cli_invocation(
                ["--db", "/tmp/db", "summary", "--day", "2026-08-05"]
            )
        )

    def test_sentry_smoke_test_requires_initialized_sdk(self) -> None:
        result = tracker_main.sentry_smoke_test("drifty-sentry-smoke-abcdef", False)

        self.assertFalse(result["ok"])
        self.assertFalse(result["data"]["captureRequested"])
        self.assertFalse(result["data"]["deliveryConfirmed"])

    def test_sentry_smoke_test_rejects_unsafe_identifier(self) -> None:
        with patch.object(tracker_main, "capture_tracker_exception") as capture:
            result = tracker_main.sentry_smoke_test("person@example.com", True)

        self.assertFalse(result["ok"])
        self.assertIsNone(result["data"]["smokeId"])
        capture.assert_not_called()

    def test_sentry_smoke_test_requests_capture_without_claiming_delivery(self) -> None:
        with patch.object(tracker_main, "capture_tracker_exception", return_value=True) as capture:
            result = tracker_main.sentry_smoke_test("drifty-sentry-smoke-abcdef", True)

        self.assertTrue(result["ok"])
        self.assertTrue(result["data"]["captureRequested"])
        self.assertFalse(result["data"]["deliveryConfirmed"])
        error = capture.call_args.args[0]
        context = capture.call_args.args[1]
        self.assertEqual(str(error), "drifty-sentry-smoke-abcdef")
        self.assertEqual(context, {"phase": "sentry-smoke-test", "smokeId": "drifty-sentry-smoke-abcdef"})
        # A smoke test is an explicit request; repeated-failure limiting must not swallow it.
        self.assertEqual(capture.call_args.kwargs, {"limit_repeats": False})

    def test_sentry_smoke_test_generates_safe_identifier(self) -> None:
        with patch.object(tracker_main.secrets, "token_hex", return_value="0123456789abcdef"), patch.object(
            tracker_main, "capture_tracker_exception", return_value=True
        ):
            result = tracker_main.sentry_smoke_test(None, True)

        self.assertEqual(result["data"]["smokeId"], "drifty-sentry-smoke-0123456789abcdef")

    def test_sentry_sdk_check_is_a_legacy_mode(self) -> None:
        self.assertFalse(
            tracker_main._is_public_cli_invocation(["--db", "/tmp/db", tracker_main.SENTRY_SDK_CHECK_MODE])
        )

    def test_sentry_sdk_check_initializes_through_the_tracker_path_with_a_discard_dsn(self) -> None:
        fake_consts = MagicMock(VERSION="9.9.9")
        seen_dsn = []

        def fake_init(mode: str) -> bool:
            seen_dsn.append((mode, os.environ.get("DRIFTY_TRACKER_SENTRY_DSN")))
            return True

        with patch.dict(sys.modules, {"sentry_sdk": MagicMock(), "sentry_sdk.consts": fake_consts}), patch.dict(
            os.environ, {"DRIFTY_TRACKER_SENTRY_DSN": "https://real@example.invalid/1"}
        ), patch.object(tracker_main, "silence_urllib3_libressl_warning") as silence, patch.object(
            tracker_main, "init_tracker_sentry", side_effect=fake_init
        ):
            result = tracker_main.sentry_sdk_check()

        self.assertEqual(result, {"ok": True, "data": {"sentrySdkVersion": "9.9.9", "initialized": True}, "error": None})
        self.assertEqual(seen_dsn, [(tracker_main.SENTRY_SDK_CHECK_MODE, tracker_main.SENTRY_SDK_CHECK_DSN)])
        silence.assert_called_once_with()

    def test_sentry_sdk_check_fails_when_the_sdk_cannot_initialize(self) -> None:
        with patch.dict(sys.modules, {"sentry_sdk": MagicMock(), "sentry_sdk.consts": MagicMock(VERSION="9.9.9")}), patch.dict(
            os.environ, {}
        ), patch.object(tracker_main, "init_tracker_sentry", return_value=False):
            result = tracker_main.sentry_sdk_check()

        self.assertFalse(result["ok"])
        self.assertEqual(result["data"], {"sentrySdkVersion": "9.9.9", "initialized": False})
        self.assertIn("could not initialize", result["error"])

    def test_sentry_sdk_check_fails_when_the_sdk_is_missing(self) -> None:
        # SDK-enabled test discovery can already cache the imported child module.
        with patch.dict(sys.modules, {"sentry_sdk": None, "sentry_sdk.consts": None}):
            result = tracker_main.sentry_sdk_check()

        self.assertFalse(result["ok"])
        self.assertIsNone(result["data"]["sentrySdkVersion"])
        self.assertFalse(result["data"]["initialized"])
        self.assertIn("Sentry SDK is not bundled", result["error"])

    def test_sentry_sdk_check_mode_returns_before_the_real_sentry_init(self) -> None:
        with patch.object(sys, "argv", ["drifty-tracker", "--db", "/tmp/unused.sqlite3", "sentry-sdk-check"]), patch.object(
            tracker_main, "init_tracker_sentry"
        ) as init, patch.object(
            tracker_main, "sentry_sdk_check", return_value={"ok": False, "data": None, "error": "x"}
        ), patch("builtins.print"):
            with self.assertRaises(SystemExit) as exit_info:
                tracker_main.main()

        self.assertEqual(exit_info.exception.code, 1)
        init.assert_not_called()

    def test_one_shot_requests_defer_the_sentry_import(self) -> None:
        with patch.object(sys, "argv", ["drifty-tracker", "--db", "/tmp/unused.sqlite3", "--request-json", "{}"]), patch.object(
            tracker_main, "init_tracker_sentry", return_value=True
        ) as init, patch.object(tracker_main, "handle_request") as handle:
            tracker_main.main()

        init.assert_called_once_with("request", defer_sdk_import=True, database_path=Path("/tmp/unused.sqlite3"))
        handle.assert_called_once_with("{}")

    def test_long_lived_modes_initialize_sentry_eagerly(self) -> None:
        with patch.object(sys, "argv", ["drifty-tracker", "--db", "/tmp/unused.sqlite3", "serve"]), patch.object(
            tracker_main, "init_tracker_sentry", return_value=True
        ) as init, patch.object(tracker_main, "serve") as serve:
            tracker_main.main()

        init.assert_called_once_with("serve", defer_sdk_import=False, database_path=Path("/tmp/unused.sqlite3"))
        serve.assert_called_once_with()

    def test_day_bounds_supports_day_payload(self) -> None:
        start, end = tracker_main.day_bounds({"day": "2026-04-06"})
        self.assertEqual(start, "2026-04-06T00:00:00")
        self.assertEqual(end, "2026-04-06T23:59:59")

    def test_day_bounds_supports_start_end_payload(self) -> None:
        start, end = tracker_main.day_bounds({"start": "2026-04-01T00:00:00", "end": "2026-04-07T23:59:59"})
        self.assertEqual(start, "2026-04-01T00:00:00")
        self.assertEqual(end, "2026-04-07T23:59:59")

    def test_database_reuses_instance_for_same_db_path(self) -> None:
        with temp_dir_closing_databases() as tmp:
            with patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"):
                first = tracker_main.database()
                second = tracker_main.database()

        self.assertIs(first, second)

    def test_database_rebuilds_instance_when_db_path_changes(self) -> None:
        with temp_dir_closing_databases() as tmp:
            with patch.object(tracker_main, "DB_PATH", Path(tmp) / "first.sqlite3"):
                first = tracker_main.database()
            with patch.object(tracker_main, "DB_PATH", Path(tmp) / "second.sqlite3"):
                second = tracker_main.database()

        self.assertIsNot(first, second)
        self.assertEqual(first.db_path.name, "first.sqlite3")
        self.assertEqual(second.db_path.name, "second.sqlite3")

    def test_start_tracking_forwards_db_path_to_daemon(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"
            with patch.object(tracker_main, "_process_table", side_effect=[{}, {}]), patch.object(
                tracker_main, "get_status", return_value={"data": {"running": False}}
            ), patch("app.main.time.sleep"), patch("app.main.subprocess.Popen") as popen:
                tracker_main.start_tracking()
                args = popen.call_args.args[0]
                self.assertIn("--db", args)
                self.assertIn(str(tracker_main.DB_PATH), args)

    def test_start_tracking_builds_source_daemon_command(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"

            with patch.object(sys, "executable", "/usr/bin/python3"), patch.object(
                sys, "frozen", False, create=True
            ), patch.object(tracker_main, "_process_table", side_effect=[{}, {}]), patch.object(
                tracker_main, "get_status", return_value={"data": {"running": True}}
            ), patch("app.main.time.sleep"), patch("app.main.subprocess.Popen") as popen:
                tracker_main.start_tracking()

        self.assertEqual(
            popen.call_args.args[0],
            [
                "/usr/bin/python3",
                tracker_main._current_script_path(),
                "daemon",
                "--db",
                str(tracker_main.DB_PATH),
            ],
        )

    def test_start_tracking_builds_frozen_daemon_command(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"

            with patch.object(sys, "executable", "/Applications/Drifty.app/Contents/MacOS/drifty-tracker"), patch.object(
                sys, "frozen", True, create=True
            ), patch.object(tracker_main, "_process_table", side_effect=[{}, {}]), patch.object(
                tracker_main, "get_status", return_value={"data": {"running": True}}
            ), patch("app.main.time.sleep"), patch("app.main.subprocess.Popen") as popen, patch.object(tracker_main, "_write_pending_mac_start"):
                tracker_main.start_tracking()

        self.assertEqual(
            popen.call_args.args[0],
            [
                "/Applications/Drifty.app/Contents/MacOS/drifty-tracker",
                "daemon",
                "--db",
                str(tracker_main.DB_PATH),
            ],
        )

    def test_start_tracking_reports_failure_when_daemon_does_not_start(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"
            with patch.object(tracker_main, "_process_table", side_effect=[{}, {}]), patch.object(
                tracker_main, "get_status", return_value={"data": {"running": False}}
            ), patch.object(
                tracker_main, "TRACKER_START_TIMEOUT_SECONDS", 0
            ), patch("app.main.time.sleep"), patch("app.main.subprocess.Popen"):
                result = tracker_main.start_tracking()

        self.assertFalse(result["ok"])
        self.assertIs(result["data"]["running"], False)
        self.assertIn("did not start", result["error"])

    def test_tracker_process_ownership_is_unknown_when_ps_fails(self) -> None:
        with patch("app.main.subprocess.run", side_effect=OSError("ps failed")):
            ownership = tracker_main._tracker_process_ownership(12345)

        self.assertEqual(ownership, "unknown")

    def test_tracker_process_ownership_is_unknown_when_ps_returns_empty_output(self) -> None:
        ps_result = MagicMock(returncode=0, stdout=" \n")
        with patch("app.main.subprocess.run", return_value=ps_result):
            ownership = tracker_main._tracker_process_ownership(12345)

        self.assertEqual(ownership, "unknown")

    def test_tracker_process_ownership_preserves_unquoted_database_paths_with_spaces(self) -> None:
        with temp_dir_closing_databases() as tmp:
            db_path = Path(tmp) / "Application Support" / "tracker.sqlite3"
            command = f"{sys.executable} {tracker_main._current_script_path()} daemon --db {db_path}"
            with patch.object(tracker_main, "DB_PATH", db_path), patch.object(
                tracker_main, "_process_command", return_value=command
            ):
                ownership = tracker_main._tracker_process_ownership(12345)

        self.assertEqual(ownership, "tracker")

    def test_cross_runtime_frozen_sidecars_are_recognized_only_for_exact_daemon_db(self) -> None:
        with TemporaryDirectory() as tmp, patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"):
            current = f"/Applications/Drifty.app/Contents/MacOS/drifty-tracker daemon --db {tracker_main.DB_PATH}"
            updater = (
                f"/Applications/Drifty.app/Contents/Resources/_up_/drifty-tracker "
                f"daemon --db {tracker_main.DB_PATH}"
            )
            serve = f"/Applications/Drifty.app/Contents/MacOS/drifty-tracker serve --db {tracker_main.DB_PATH}"
            other_db = f"/Applications/Drifty.app/Contents/MacOS/drifty-tracker daemon --db {Path(tmp) / 'other.sqlite3'}"

            matches = tracker_main._matching_tracker_daemon_pids(
                {101: current, 102: updater, 103: serve, 104: other_db, 105: "/usr/bin/sleep 60"}
            )

        self.assertEqual(matches, [101, 102])

    def test_tracker_executable_name_covers_windows_and_macos_packaged_names(self) -> None:
        recognized = [
            "drifty-tracker",
            "drifty-tracker.exe",
            "drifty-tracker-aarch64-apple-darwin",
            "drifty-tracker-x86_64-apple-darwin",
            "drifty-tracker-x86_64-pc-windows-msvc.exe",
            "drifty-tracker-aarch64-pc-windows-msvc.exe",
        ]
        rejected = [
            "drifty-tracker.exe.bak",
            "drifty-trackerx",
            "my-drifty-tracker",
            "drifty-tracker.exe.exe",
        ]
        for name in recognized:
            with self.subTest(name=name):
                self.assertIsNotNone(tracker_main._TRACKER_EXECUTABLE_NAME.fullmatch(name))
        for name in rejected:
            with self.subTest(name=name):
                self.assertIsNone(tracker_main._TRACKER_EXECUTABLE_NAME.fullmatch(name))

    def test_windows_frozen_daemon_command_is_recognized(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows path semantics")
        with TemporaryDirectory() as tmp, patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"):
            onedir = f"C:\\Users\\alex\\drifty\\drifty-tracker.exe daemon --db {tracker_main.DB_PATH}"
            triple = (
                "C:\\Users\\alex\\drifty\\drifty-tracker-x86_64-pc-windows-msvc.exe "
                f"daemon --db {tracker_main.DB_PATH}"
            )
            matches = tracker_main._matching_tracker_daemon_pids({101: onedir, 102: triple})

        self.assertEqual(matches, [101, 102])

    def test_pid_record_removal_does_not_delete_new_daemon_ownership(self) -> None:
        with TemporaryDirectory() as tmp, patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"):
            tracker_main.state_dir().mkdir(parents=True)
            tracker_main.pid_path().write_text("202")

            removed = tracker_main._remove_pid_record_if_owned(101)

            self.assertFalse(removed)
            self.assertEqual(tracker_main.pid_path().read_text(), "202")
            self.assertTrue(tracker_main._remove_pid_record_if_owned(202))
            self.assertFalse(tracker_main.pid_path().exists())

    def test_daemon_lock_allows_only_one_owner_per_tracker_state_directory(self) -> None:
        with TemporaryDirectory() as tmp, patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"):
            with tracker_main.tracker_daemon_lock() as first_owner:
                with tracker_main.tracker_daemon_lock() as second_owner:
                    self.assertTrue(first_owner)
                    self.assertFalse(second_owner)

    def test_duplicate_daemon_exits_before_overwriting_pid_record(self) -> None:
        with TemporaryDirectory() as tmp, patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"):
            with tracker_main.tracker_daemon_lock() as first_owner, patch.object(
                tracker_main, "database"
            ) as open_database:
                self.assertTrue(first_owner)
                tracker_main.daemon()

            open_database.assert_not_called()
            self.assertFalse(tracker_main.pid_path().exists())

    def test_start_tracking_cleans_unrelated_pid_without_signaling(self) -> None:
        with TemporaryDirectory() as tmp, patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"):
            tracker_main.state_dir().mkdir(parents=True)
            pid_file = tracker_main.pid_path()
            pid_file.write_text("12345")

            with patch.object(
                tracker_main, "_process_table", side_effect=[{12345: "/usr/bin/sleep 60"}, {}]
            ), patch("app.main.os.kill") as kill, patch.object(tracker_main, "_process_exists", return_value=True), patch("app.main.time.sleep"), patch(
                "app.main.subprocess.Popen"
            ) as popen, patch.object(
                tracker_main, "get_status", return_value={"data": {"running": True}}
            ):
                result = tracker_main.start_tracking()

            self.assertTrue(result["ok"])
            kill.assert_not_called()
            self.assertFalse(pid_file.exists())
            popen.assert_called_once()

    def test_stop_tracking_preserves_pid_when_process_inspection_fails(self) -> None:
        with TemporaryDirectory() as tmp, patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"):
            tracker_main.state_dir().mkdir(parents=True)
            pid_file = tracker_main.pid_path()
            pid_file.write_text("12345")

            with patch.object(tracker_main, "_process_table", return_value=None), patch(
                "app.main.os.kill"
            ) as kill, patch.object(tracker_main, "_process_exists", return_value=True), patch.object(tracker_main, "get_status", return_value={"data": {"running": False}}):
                result = tracker_main.stop_tracking()

            self.assertFalse(result["ok"])
            self.assertIn("Unable to inspect", result["error"])
            kill.assert_not_called()
            self.assertTrue(pid_file.exists())

    def test_start_tracking_preserves_pid_when_process_inspection_fails(self) -> None:
        with TemporaryDirectory() as tmp, patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"):
            tracker_main.state_dir().mkdir(parents=True)
            pid_file = tracker_main.pid_path()
            pid_file.write_text("12345")

            with patch.object(tracker_main, "_process_table", return_value=None), patch.object(
                tracker_main, "get_status", return_value={"data": {"running": True}}
            ), patch("app.main.subprocess.Popen") as popen, patch("app.main.os.kill") as kill, patch.object(tracker_main, "_process_exists", return_value=True):
                result = tracker_main.start_tracking()

            self.assertFalse(result["ok"])
            self.assertIn("refusing to start a second daemon", result["error"])
            self.assertTrue(pid_file.exists())
            popen.assert_not_called()
            kill.assert_not_called()

    def test_stop_tracking_does_not_signal_tracker_for_another_database(self) -> None:
        with temp_dir_closing_databases() as tmp, patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"):
            tracker_main.state_dir().mkdir(parents=True)
            pid_file = tracker_main.pid_path()
            pid_file.write_text("12345")
            other_db = Path(tmp) / "other.sqlite3"
            command = f"{sys.executable} {tracker_main._current_script_path()} daemon --db {other_db}"

            TrackerDatabase(tracker_main.DB_PATH, perform_maintenance=False).close()
            with patch.object(tracker_main, "_process_table", side_effect=[{12345: command}, {}]), patch(
                "app.main.os.kill"
            ) as kill, patch.object(tracker_main, "_process_exists", return_value=True), patch.object(
                tracker_main, "get_status", return_value={"data": {"running": False}}
            ):
                result = tracker_main.stop_tracking()

            self.assertTrue(result["ok"])
            kill.assert_not_called()
            self.assertFalse(pid_file.exists())

    @patch("app.main.sys.platform", "darwin")
    def test_stop_tracking_signals_verified_tracker_daemon(self) -> None:
        with temp_dir_closing_databases() as tmp, patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"):
            tracker_main.state_dir().mkdir(parents=True)
            pid_file = tracker_main.pid_path()
            pid_file.write_text("12345")
            command = f"{sys.executable} {tracker_main._current_script_path()} daemon --db {tracker_main.DB_PATH}"

            TrackerDatabase(tracker_main.DB_PATH, perform_maintenance=False).close()
            with patch.object(tracker_main, "_process_table", side_effect=[{12345: command}, {}]), patch.object(
                tracker_main, "_process_command", return_value=command
            ), patch.object(tracker_main, "_wait_for_process_exit", return_value=True), patch(
                "app.main.os.kill"
            ) as kill, patch.object(tracker_main, "_process_exists", return_value=True), patch.object(tracker_main, "get_status", return_value={"data": {"running": False}}):
                result = tracker_main.stop_tracking()

            self.assertTrue(result["ok"])
            # os.kill(pid, 0) is the POSIX liveness probe and is not used on
            # Windows, so only the termination signal is asserted here.
            self.assertIn(call(12345, tracker_main.signal.SIGTERM), kill.call_args_list)
            self.assertFalse(pid_file.exists())

    @patch("app.main.sys.platform", "darwin")
    def test_stop_tracking_refreshes_a_process_table_cached_before_daemon_start(self) -> None:
        with temp_dir_closing_databases() as tmp, patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"):
            tracker_main.state_dir().mkdir(parents=True)
            pid_file = tracker_main.pid_path()
            pid_file.write_text("12345")
            command = f"{sys.executable} {tracker_main._current_script_path()} daemon --db {tracker_main.DB_PATH}"
            # Start has just returned running from the pid/liveness probe, but
            # CIM still holds the empty pre-spawn process table for 0.75s.
            cached_table: dict[int, str] = {}
            fresh_tables = iter([{12345: command}, {}])

            def invalidate_cache() -> None:
                nonlocal cached_table
                cached_table = next(fresh_tables)

            with patch.object(tracker_main, "_process_table", side_effect=lambda: cached_table), patch.object(
                tracker_main, "_invalidate_process_table", side_effect=invalidate_cache
            ) as invalidate, patch.object(
                tracker_main, "_process_command", return_value=command
            ), patch.object(tracker_main, "_process_exists", return_value=True), patch.object(
                tracker_main, "_wait_for_process_exit", return_value=True
            ), patch("app.main.os.kill") as kill, patch.object(
                tracker_main, "get_status", return_value={"data": {"running": False}}
            ):
                result = tracker_main.stop_tracking()

            self.assertTrue(result["ok"])
            self.assertEqual(invalidate.call_count, 2)
            kill.assert_called_once_with(12345, tracker_main.signal.SIGTERM)
            self.assertFalse(pid_file.exists())

    def test_stop_tracking_clears_active_passive_diagnostics_after_confirmed_exit(self) -> None:
        with temp_dir_closing_databases() as tmp:
            db_path = Path(tmp) / "tracker.sqlite3"
            db = TrackerDatabase(db_path)
            db.set_meta(tracker_main.PASSIVE_AUDIO_LAST_SUPPORTED_AT_META_KEY, "2026-04-06T09:05:00+00:00")
            db.set_meta("foreground_audio_detection_available", "true")
            db.set_meta("foreground_audio_active", "true")
            db.set_meta("foreground_audio_reason", "active_output_owned_by_frontmost")
            db.set_meta("passive_lease_remaining_seconds", "1200")

            with patch.object(tracker_main, "DB_PATH", db_path), patch.object(
                tracker_main, "database", return_value=db
            ), patch.object(
                tracker_main, "_process_table", side_effect=[{}, {}]
            ), patch.object(
                tracker_main, "get_status", return_value={"data": {"running": False}}
            ):
                result = tracker_main.stop_tracking()

            self.assertTrue(result["ok"])
            self.assertEqual(db.get_meta(tracker_main.PASSIVE_AUDIO_LAST_SUPPORTED_AT_META_KEY), "")
            self.assertEqual(db.get_meta("foreground_audio_detection_available"), "false")
            self.assertEqual(db.get_meta("foreground_audio_active"), "false")
            self.assertEqual(db.get_meta("foreground_audio_reason"), "tracking_stopped")
            self.assertEqual(db.get_meta("passive_lease_remaining_seconds"), "")

    @patch("app.main.sys.platform", "darwin")
    def test_stop_tracking_finds_live_same_db_daemon_without_pid_record(self) -> None:
        with temp_dir_closing_databases() as tmp, patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"):
            command = f"{sys.executable} {tracker_main._current_script_path()} daemon --db {tracker_main.DB_PATH}"
            TrackerDatabase(tracker_main.DB_PATH, perform_maintenance=False).close()
            with patch.object(tracker_main, "_process_table", side_effect=[{301: command}, {}]), patch.object(
                tracker_main, "_process_command", return_value=command
            ), patch.object(tracker_main, "_wait_for_process_exit", return_value=True), patch(
                "app.main.os.kill"
            ) as kill, patch.object(tracker_main, "_process_exists", return_value=True), patch.object(tracker_main, "get_status", return_value={"data": {"running": False}}):
                result = tracker_main.stop_tracking()

            self.assertTrue(result["ok"])
            # os.kill(pid, 0) is the POSIX liveness probe and is not used
            # on Windows, so only the termination signal is asserted.
            self.assertIn(call(301, tracker_main.signal.SIGTERM), kill.call_args_list)

    @patch("app.main.sys.platform", "darwin")
    def test_stop_tracking_stops_every_duplicate_same_db_daemon(self) -> None:
        with temp_dir_closing_databases() as tmp, patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"):
            first = f"/Applications/Drifty.app/Contents/MacOS/drifty-tracker daemon --db {tracker_main.DB_PATH}"
            second = f"/tmp/old/Drifty.app/Contents/MacOS/drifty-tracker daemon --db {tracker_main.DB_PATH}"
            commands = {401: first, 402: second}
            TrackerDatabase(tracker_main.DB_PATH, perform_maintenance=False).close()
            with patch.object(tracker_main, "_process_table", side_effect=[commands, {}]), patch.object(
                tracker_main, "_process_command", side_effect=lambda pid: commands[pid]
            ), patch.object(tracker_main, "_wait_for_process_exit", return_value=True), patch(
                "app.main.os.kill"
            ) as kill, patch.object(tracker_main, "_process_exists", return_value=True), patch.object(tracker_main, "get_status", return_value={"data": {"running": False}}):
                result = tracker_main.stop_tracking()

            self.assertTrue(result["ok"])
            # os.kill(pid, 0) is the POSIX liveness probe and is not used on
            # Windows; every duplicate must still be signalled, in order.
            self.assertEqual(
                [c for c in kill.call_args_list if c.args[1] == tracker_main.signal.SIGTERM],
                [
                    call(401, tracker_main.signal.SIGTERM),
                    call(402, tracker_main.signal.SIGTERM),
                ],
            )

    @patch("app.main.sys.platform", "darwin")
    def test_stop_tracking_reports_failure_when_daemon_does_not_exit(self) -> None:
        with TemporaryDirectory() as tmp, patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"):
            tracker_main.state_dir().mkdir(parents=True)
            tracker_main.pid_path().write_text("501")
            command = f"{sys.executable} {tracker_main._current_script_path()} daemon --db {tracker_main.DB_PATH}"
            with patch.object(tracker_main, "_process_table", return_value={501: command}), patch.object(
                tracker_main, "_process_command", return_value=command
            ), patch.object(tracker_main, "_wait_for_process_exit", return_value=False), patch(
                "app.main.os.kill"
            ) as kill, patch.object(tracker_main, "_process_exists", return_value=True), patch.object(tracker_main, "get_status", return_value={"data": {"running": True}}):
                result = tracker_main.stop_tracking()

            self.assertFalse(result["ok"])
            self.assertIn("did not exit after SIGTERM", result["error"])
            self.assertTrue(tracker_main.pid_path().exists())
            # os.kill(pid, 0) is the POSIX liveness probe and is not used
            # on Windows, so only the termination signal is asserted.
            self.assertIn(call(501, tracker_main.signal.SIGTERM), kill.call_args_list)

    @patch("app.main.sys.platform", "darwin")
    def test_stop_verified_daemon_accepts_kill_race_only_after_confirmed_exit(self) -> None:
        with TemporaryDirectory() as tmp, patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"):
            tracker_main.state_dir().mkdir(parents=True)
            tracker_main.pid_path().write_text("501")
            command = f"{sys.executable} {tracker_main._current_script_path()} daemon --db {tracker_main.DB_PATH}"
            with patch.object(tracker_main, "_process_exists", side_effect=[True, False]), patch.object(
                tracker_main, "_process_command", return_value=command
            ), patch("app.main.os.kill", side_effect=PermissionError("process exited during kill")):
                ownership = tracker_main._stop_verified_tracker_daemon(501)

            self.assertEqual(ownership, "tracker")
            self.assertFalse(tracker_main.pid_path().exists())

    @patch("app.main.sys.platform", "darwin")
    def test_stop_verified_daemon_preserves_live_process_permission_failure(self) -> None:
        with TemporaryDirectory() as tmp, patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"):
            tracker_main.state_dir().mkdir(parents=True)
            tracker_main.pid_path().write_text("501")
            command = f"{sys.executable} {tracker_main._current_script_path()} daemon --db {tracker_main.DB_PATH}"
            with patch.object(tracker_main, "_process_exists", side_effect=[True, True]), patch.object(
                tracker_main, "_process_command", return_value=command
            ), patch("app.main.os.kill", side_effect=PermissionError("access denied")):
                with self.assertRaises(PermissionError):
                    tracker_main._stop_verified_tracker_daemon(501)

            self.assertTrue(tracker_main.pid_path().exists())

    def test_stop_tracking_reaps_actual_duplicate_temp_daemons_without_pid_record(self) -> None:
        processes: list[subprocess.Popen] = []
        with temp_dir_closing_databases() as tmp:
            root = Path(tmp)
            db_path = root / "tracker.sqlite3"
            for runtime_name in ("runtime-a", "runtime-b"):
                script = root / runtime_name / "services" / "tracker-python" / "app" / "main.py"
                script.parent.mkdir(parents=True)
                script.write_text("import time\nwhile True:\n    time.sleep(60)\n")
                processes.append(
                    subprocess.Popen(
                        [sys.executable, str(script), "daemon", "--db", str(db_path)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                )

            try:
                deadline = time.monotonic() + 3
                discovered: list[int] = []
                with patch.object(tracker_main, "DB_PATH", db_path):
                    while time.monotonic() < deadline:
                        process_table = tracker_main._process_table()
                        if process_table is not None:
                            discovered = tracker_main._matching_tracker_daemon_pids(process_table)
                        if {process.pid for process in processes}.issubset(discovered):
                            break
                        time.sleep(0.02)

                    spawned_pids = {process.pid for process in processes}
                    # A Windows venv executable can remain as a launcher while
                    # the base interpreter runs the same command line. CIM then
                    # reports two matching PIDs for one Popen handle. The
                    # lifecycle contract is that every daemon we spawned is
                    # discovered and every same-DB runtime is reaped, not that
                    # one command line always maps to exactly one process.
                    self.assertTrue(spawned_pids.issubset(discovered))
                    self.assertFalse(tracker_main.pid_path().exists())
                    with patch.object(tracker_main, "get_status", return_value={"data": {"running": False}}):
                        result = tracker_main.stop_tracking()

                    self.assertTrue(result["ok"], result)
                    self.assertFalse(tracker_main.pid_path().exists())
                    remaining_table = tracker_main._process_table()
                    self.assertIsNotNone(remaining_table)
                    self.assertEqual(tracker_main._matching_tracker_daemon_pids(remaining_table or {}), [])
            finally:
                for process in processes:
                    if process.poll() is None:
                        process.terminate()
                        process.wait(timeout=3)

    def test_start_tracking_cleans_missing_pid_record_without_signaling(self) -> None:
        with TemporaryDirectory() as tmp, patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"):
            tracker_main.state_dir().mkdir(parents=True)
            pid_file = tracker_main.pid_path()
            pid_file.write_text("12345")

            with patch.object(tracker_main, "_process_table", side_effect=[{}, {}]), patch(
                "app.main.os.kill"
            ) as kill, patch.object(tracker_main, "_process_exists", return_value=True), patch("app.main.time.sleep"), patch("app.main.subprocess.Popen") as popen, patch.object(
                tracker_main, "get_status", return_value={"data": {"running": True}}
            ):
                result = tracker_main.start_tracking()

            self.assertTrue(result["ok"])
            kill.assert_not_called()
            self.assertFalse(pid_file.exists())
            popen.assert_called_once()

    @patch("app.main.sys.platform", "darwin")
    def test_start_tracking_replaces_source_daemon_when_current_runtime_is_frozen(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"
            tracker_main.state_dir().mkdir(parents=True)
            tracker_main.pid_path().write_text("12345")
            source_command = f"/usr/bin/python3 {tracker_main._current_script_path()} daemon --db {tracker_main.DB_PATH}"

            TrackerDatabase(tracker_main.DB_PATH, perform_maintenance=False).close()
            with patch.object(sys, "frozen", True, create=True), patch.object(
                sys, "executable", "/Applications/Drifty.app/Contents/MacOS/drifty-tracker"
            ), patch.object(tracker_main, "_process_table", side_effect=[{12345: source_command}, {}]), patch.object(
                tracker_main, "_process_command", return_value=source_command
            ), patch.object(tracker_main, "_wait_for_process_exit", return_value=True), patch(
                "app.main.os.kill"
            ) as kill, patch.object(tracker_main, "_process_exists", return_value=True), patch("app.main.time.sleep"), patch(
                "app.main.subprocess.Popen"
            ) as popen, patch.object(
                tracker_main, "get_status", return_value={"data": {"running": True}}
            ), patch.object(tracker_main, "_write_pending_mac_start"):
                tracker_main.start_tracking()

        # os.kill(pid, 0) is the POSIX liveness probe and is not used
        # on Windows, so only the termination signal is asserted.
        self.assertIn(call(12345, tracker_main.signal.SIGTERM), kill.call_args_list)
        self.assertEqual(
            popen.call_args.args[0],
            [
                "/Applications/Drifty.app/Contents/MacOS/drifty-tracker",
                "daemon",
                "--db",
                str(tracker_main.DB_PATH),
            ],
        )

    @patch("app.main.sys.platform", "darwin")
    def test_start_tracking_replaces_cross_runtime_daemon_without_pid_record(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"
            old_command = f"/tmp/old/Drifty.app/Contents/MacOS/drifty-tracker daemon --db {tracker_main.DB_PATH}"
            new_command = f"/Applications/Drifty.app/Contents/MacOS/drifty-tracker daemon --db {tracker_main.DB_PATH}"

            def launch_ready_worker(*args, **kwargs):
                tracker_main._write_tracker_pid(32345)
                return SimpleNamespace(pid=32345)

            TrackerDatabase(tracker_main.DB_PATH, perform_maintenance=False).close()
            original_file = tracker_main.DB_PATH.stat()
            ready = {
                "pid": 32345,
                "databasePath": str(tracker_main.DB_PATH.resolve()),
                "databaseDevice": original_file.st_dev,
                "databaseInode": original_file.st_ino,
            }
            with patch.object(sys, "frozen", True, create=True), patch.object(
                sys, "executable", "/Applications/Drifty.app/Contents/MacOS/drifty-tracker"
            ), patch.object(tracker_main, "_process_table", side_effect=[{22345: old_command}, {}]), patch.object(
                tracker_main, "_process_command", side_effect=lambda pid: new_command if pid == 32345 else old_command
            ), patch.object(tracker_main, "_wait_for_process_exit", return_value=True), patch(
                "app.main.os.kill"
            ) as kill, patch.object(tracker_main, "_process_exists", return_value=True), patch("app.main.time.sleep"), patch("app.main.subprocess.Popen", side_effect=launch_ready_worker) as popen, patch.object(
                tracker_main, "get_status", return_value={"data": {"running": True}}
            ), patch.object(tracker_main, "_write_pending_mac_start"), patch.object(
                tracker_main, "_ready_mac_worker", return_value=ready
            ), patch.object(tracker_main, "_running_daemon_matches_current_runtime", side_effect=lambda pid, db: pid == 32345) as verify_runtime:
                result = tracker_main.start_tracking()

            self.assertTrue(result["ok"])
            # os.kill(pid, 0) is the POSIX liveness probe and is not used
            # on Windows, so only the termination signal is asserted.
            self.assertIn(call(22345, tracker_main.signal.SIGTERM), kill.call_args_list)
            popen.assert_called_once()
            self.assertEqual([c.args[0] for c in verify_runtime.call_args_list], [32345])

    def test_start_tracking_recognizes_current_frozen_sidecar_daemon(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"
            tracker_main.state_dir().mkdir(parents=True)
            tracker_main.pid_path().write_text("12345")
            mock_db = MagicMock()
            mock_db.get_meta.return_value = "same-runtime"
            sidecar_command = f"/Applications/Drifty.app/Contents/MacOS/drifty-tracker daemon --db {tracker_main.DB_PATH}"

            with patch.object(sys, "frozen", True, create=True), patch.object(
                sys, "executable", "/Applications/Drifty.app/Contents/MacOS/drifty-tracker"
            ), patch.object(tracker_main, "_process_table", return_value={12345: sidecar_command}), patch.object(
                tracker_main, "_process_command", return_value=sidecar_command
            ), patch.object(tracker_main, "database", return_value=mock_db), patch.object(
                tracker_main, "_tracker_runtime_fingerprint", return_value="same-runtime"
            ), patch.object(tracker_main, "_ready_mac_worker", return_value={"pid": 12345, "parentPid": 12344}
            ), patch("app.main.os.kill") as kill, patch.object(tracker_main, "_process_exists", return_value=True), patch("app.main.subprocess.Popen") as popen, patch.object(
                tracker_main, "get_status", return_value={"data": {"running": True}}
            ):
                result = tracker_main.start_tracking()

        self.assertTrue(result["ok"])
        mock_db.get_meta.assert_called_once_with(tracker_main.TRACKER_RUNTIME_FINGERPRINT_META_KEY)
        kill.assert_not_called()
        popen.assert_not_called()

    @patch("app.main.sys.platform", "darwin")
    def test_start_tracking_replaces_stale_packaged_daemon(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"
            state_dir = tracker_main.state_dir()
            state_dir.mkdir(parents=True)
            tracker_main.pid_path().write_text("12345")
            stale_command = f"/Applications/Drifty.app/Contents/Resources/_up_/services/tracker-python/app/main.py daemon --db {tracker_main.DB_PATH}"
            TrackerDatabase(tracker_main.DB_PATH, perform_maintenance=False).close()
            with patch.object(tracker_main, "_process_table", side_effect=[{12345: stale_command}, {}]), patch.object(
                tracker_main, "_process_command", return_value=stale_command
            ), patch.object(tracker_main, "_wait_for_process_exit", return_value=True), patch(
                "app.main.os.kill"
            ) as kill, patch.object(tracker_main, "_process_exists", return_value=True), patch("app.main.time.sleep"), patch(
                "app.main.subprocess.Popen"
            ) as popen, patch.object(tracker_main, "get_status", return_value={"data": {"running": True}}):
                tracker_main.start_tracking()

        # os.kill(pid, 0) is the POSIX liveness probe and is not used
        # on Windows, so only the termination signal is asserted.
        self.assertIn(call(12345, tracker_main.signal.SIGTERM), kill.call_args_list)
        popen.assert_called_once()

    @patch("app.main.sys.platform", "darwin")
    def test_start_tracking_replaces_same_path_daemon_when_runtime_fingerprint_differs(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"
            tracker_main.state_dir().mkdir(parents=True)
            tracker_main.pid_path().write_text("12345")
            mock_db = MagicMock()
            mock_db.get_meta.return_value = "old-runtime"
            current_command = f"{sys.executable} {tracker_main._current_script_path()} daemon --db {tracker_main.DB_PATH}"

            with patch.object(tracker_main, "_process_table", side_effect=[{12345: current_command}, {}]), patch.object(
                tracker_main, "_process_command", return_value=current_command
            ), patch.object(
                tracker_main, "database", return_value=mock_db
            ), patch.object(
                tracker_main, "_tracker_runtime_fingerprint", return_value="new-runtime"
            ), patch.object(tracker_main, "_wait_for_process_exit", return_value=True), patch(
                "app.main.os.kill"
            ) as kill, patch.object(tracker_main, "_process_exists", return_value=True), patch("app.main.time.sleep"), patch(
                "app.main.subprocess.Popen"
            ) as popen, patch.object(tracker_main, "get_status", return_value={"data": {"running": True}}):
                tracker_main.start_tracking()

        mock_db.get_meta.assert_called_once_with(tracker_main.TRACKER_RUNTIME_FINGERPRINT_META_KEY)
        # os.kill(pid, 0) is the POSIX liveness probe and is not used
        # on Windows, so only the termination signal is asserted.
        self.assertIn(call(12345, tracker_main.signal.SIGTERM), kill.call_args_list)
        popen.assert_called_once()

    def test_start_recovery_rejects_a_same_path_daemon_from_an_old_runtime(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"
            tracker_main.DB_PATH.touch()
            command = f"{sys.executable} {tracker_main._current_script_path()} daemon --db {tracker_main.DB_PATH}"
            mock_db = MagicMock()
            with patch.object(tracker_main, "_process_table", return_value={12345: command}), patch.object(
                tracker_main, "_process_command", return_value=command
            ), patch.object(tracker_main, "TrackerDatabase", return_value=mock_db), patch.object(
                tracker_main, "_tracker_runtime_fingerprint", return_value="new-runtime"
            ):
                mock_db.get_meta.return_value = "old-runtime"
                self.assertFalse(tracker_main.verify_current_runtime_running()["data"])
                mock_db.get_meta.return_value = "new-runtime"
                self.assertTrue(tracker_main.verify_current_runtime_running()["data"])

                with patch.object(tracker_main, "_process_table", return_value={12345: command, 12346: command}):
                    self.assertFalse(tracker_main.verify_current_runtime_running()["data"])

    def test_start_recovery_requires_a_live_daemon_for_the_current_database(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"
            tracker_main.DB_PATH.touch()
            other_db = Path(tmp) / "other.sqlite3"
            current_command = f"{sys.executable} {tracker_main._current_script_path()} daemon --db {tracker_main.DB_PATH}"
            other_db_command = f"{sys.executable} {tracker_main._current_script_path()} daemon --db {other_db}"
            old_script = Path(tmp) / "old" / "services" / "tracker-python" / "app" / "main.py"
            old_script_command = f"{sys.executable} {old_script} daemon --db {tracker_main.DB_PATH}"
            mock_db = MagicMock()
            mock_db.get_meta.return_value = "current-runtime"

            for processes in (None, {}, {12345: other_db_command}, {12345: old_script_command}):
                with self.subTest(processes=processes), patch.object(
                    tracker_main, "_process_table", return_value=processes
                ), patch.object(tracker_main, "_process_command", side_effect=lambda pid: processes[pid] if processes else None), patch.object(
                    tracker_main, "database", return_value=mock_db
                ), patch.object(tracker_main, "_tracker_runtime_fingerprint", return_value="current-runtime"):
                    self.assertFalse(tracker_main.verify_current_runtime_running()["data"])

            with patch.object(tracker_main, "_process_table", return_value={12345: current_command}), patch.object(
                tracker_main, "_process_command", return_value=current_command
            ), patch.object(tracker_main, "TrackerDatabase", return_value=mock_db), patch.object(
                tracker_main, "_tracker_runtime_fingerprint", return_value="current-runtime"
            ):
                self.assertTrue(tracker_main.verify_current_runtime_running()["data"])

    def test_start_tracking_keeps_same_path_daemon_when_runtime_fingerprint_matches(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"
            tracker_main.state_dir().mkdir(parents=True)
            tracker_main.pid_path().write_text("12345")
            mock_db = MagicMock()
            mock_db.get_meta.return_value = "same-runtime"
            current_command = f"{sys.executable} {tracker_main._current_script_path()} daemon --db {tracker_main.DB_PATH}"

            with patch.object(tracker_main, "_process_table", return_value={12345: current_command}), patch.object(
                tracker_main, "_process_command", return_value=current_command
            ), patch.object(tracker_main, "database", return_value=mock_db), patch.object(
                tracker_main, "_tracker_runtime_fingerprint", return_value="same-runtime"
            ), patch("app.main.os.kill") as kill, patch.object(tracker_main, "_process_exists", return_value=True), patch("app.main.subprocess.Popen") as popen, patch.object(
                tracker_main, "get_status", return_value={"data": {"running": True}}
            ):
                result = tracker_main.start_tracking()

        self.assertTrue(result["ok"])
        mock_db.get_meta.assert_called_once_with(tracker_main.TRACKER_RUNTIME_FINGERPRINT_META_KEY)
        kill.assert_not_called()
        popen.assert_not_called()

    def test_frozen_runtime_fingerprint_changes_with_executable_bytes(self) -> None:
        with temp_dir_closing_databases() as tmp:
            executable = Path(tmp) / "drifty-tracker"
            executable.write_bytes(b"sidecar-v1")

            with patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(executable)):
                first = tracker_main._tracker_runtime_fingerprint()
                expected = hashlib.sha256(
                    b"frozen\0" + str(executable).encode("utf-8") + b"\0" + b"sidecar-v1"
                ).hexdigest()
                executable.write_bytes(b"sidecar-v2")
                second = tracker_main._tracker_runtime_fingerprint()

        self.assertEqual(first, expected)
        self.assertNotEqual(first, second)

    def test_frozen_runtime_fingerprint_uses_stat_fallback_when_executable_read_fails(self) -> None:
        with temp_dir_closing_databases() as tmp:
            executable = Path(tmp) / "drifty-tracker"
            executable.write_bytes(b"sidecar")

            with patch.object(sys, "frozen", True, create=True), patch.object(
                sys, "executable", str(executable)
            ), patch("pathlib.Path.read_bytes", side_effect=OSError("denied")):
                fingerprint = tracker_main._tracker_runtime_fingerprint()
                executable_stat = executable.stat()
                expected = hashlib.sha256(
                    b"frozen\0"
                    + str(executable).encode("utf-8")
                    + b"\0"
                    + b"read-error:OSError\0"
                    + f"{executable_stat.st_size}:{executable_stat.st_mtime_ns}".encode("utf-8")
                ).hexdigest()

        self.assertEqual(fingerprint, expected)

    def test_source_runtime_fingerprint_hashes_python_sources(self) -> None:
        with temp_dir_closing_databases() as tmp:
            app_dir = Path(tmp)
            source_file = app_dir / "main.py"
            nested_source = app_dir / "tracker" / "monitor.py"
            ignored_source = app_dir / "__pycache__" / "main.py"
            nested_source.parent.mkdir()
            ignored_source.parent.mkdir()
            source_file.write_bytes(b"print('main')\n")
            nested_source.write_bytes(b"print('monitor')\n")
            ignored_source.write_bytes(b"print('ignored')\n")
            non_python = app_dir / "README.md"
            non_python.write_text("ignored")

            expected_digest = hashlib.sha256()
            expected_digest.update(b"source\0")
            for path in [source_file, nested_source]:
                expected_digest.update(str(path.relative_to(app_dir)).encode("utf-8"))
                expected_digest.update(b"\0")
                expected_digest.update(path.read_bytes())
                expected_digest.update(b"\0")

            with patch.object(sys, "frozen", False, create=True), patch.object(tracker_main, "APP_DIR", app_dir):
                first = tracker_main._tracker_runtime_fingerprint()
                ignored_source.write_bytes(b"ignored change")
                second = tracker_main._tracker_runtime_fingerprint()
                nested_source.write_bytes(b"print('changed')\n")
                third = tracker_main._tracker_runtime_fingerprint()

        self.assertEqual(first, expected_digest.hexdigest())
        self.assertEqual(first, second)
        self.assertNotEqual(first, third)

    def test_get_current_snapshot_returns_camel_case_payload_without_recording(self) -> None:
        snapshot = Snapshot(
            observed_at="2026-04-06T09:00:00+00:00",
            app_name="cmux",
            bundle_id="dev.cmux",
            window_title="workspace",
            source="accessibility",
            browser_automation_status="not_applicable",
            browser_history_status="no_readable_database",
            browser_history_reason="missing_database",
            browser_history_database_found=False,
            browser_history_profile_count=0,
            browser_history_candidate_count=0,
            browser_history_error_count=0,
        )

        with patch.object(tracker_main, "current_snapshot", return_value=snapshot):
            result = tracker_main.get_current_snapshot()

        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["observedAt"], snapshot.observed_at)
        self.assertEqual(result["data"]["appName"], "cmux")
        self.assertEqual(result["data"]["bundleId"], "dev.cmux")
        self.assertEqual(result["data"]["browserAutomationStatus"], "not_applicable")
        self.assertIsNone(result["data"]["browserAutomationError"])
        self.assertEqual(result["data"]["browserHistoryStatus"], "no_readable_database")
        self.assertEqual(result["data"]["browserHistoryReason"], "missing_database")
        self.assertFalse(result["data"]["browserHistoryDatabaseFound"])
        self.assertEqual(result["data"]["browserHistoryProfileCount"], 0)
        self.assertEqual(result["data"]["browserHistoryCandidateCount"], 0)
        self.assertEqual(result["data"]["browserHistoryErrorCount"], 0)

    def test_get_current_snapshot_treats_failed_windows_capture_as_a_gap(self) -> None:
        failed = build_windows_snapshot(None, None, "2026-04-06T09:00:00+00:00")
        with temp_dir_closing_databases() as tmp:
            db_path = Path(tmp) / "tracker.sqlite3"
            with patch.object(tracker_main, "DB_PATH", db_path), patch.object(
                tracker_main, "current_snapshot", return_value=failed
            ):
                result = tracker_main.get_current_snapshot()

            self.assertTrue(result["ok"])
            self.assertIsNone(result["data"])
            self.assertFalse(db_path.exists())

    def test_get_current_snapshot_preserves_macos_failed_capture_response(self) -> None:
        captured = Snapshot(
            observed_at="2026-04-06T09:00:00+00:00",
            app_name="Unavailable",
            bundle_id=None,
            window_title=None,
            source="nsworkspace",
            frontmost_capture_source="unavailable",
        )
        with temp_dir_closing_databases() as tmp:
            with patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"), patch.object(
                tracker_main, "current_snapshot", return_value=captured
            ):
                result = tracker_main.get_current_snapshot()

        self.assertEqual(result["data"]["appName"], "Unavailable")
        self.assertEqual(result["data"]["source"], "nsworkspace")

    def test_get_current_snapshot_keeps_a_real_unavailable_named_app(self) -> None:
        for capture_source in (None, "win32-foreground"):
            with self.subTest(capture_source=capture_source):
                captured = Snapshot(
                    observed_at="2026-04-06T09:00:00+00:00",
                    app_name="Unavailable",
                    bundle_id=None,
                    window_title=None,
                    source="win32-foreground-untitled",
                    frontmost_capture_source=capture_source,
                )
                with temp_dir_closing_databases() as tmp:
                    with patch.object(tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"), patch.object(
                        tracker_main, "current_snapshot", return_value=captured
                    ):
                        result = tracker_main.get_current_snapshot()

                self.assertEqual(result["data"]["appName"], "Unavailable")
                self.assertEqual(result["data"]["frontmostCaptureSource"], capture_source)

    def test_get_current_snapshot_omits_a_private_window_without_a_database(self) -> None:
        snapshot = Snapshot(
            observed_at="2026-04-06T09:00:00+00:00", app_name="Fixture Browser",
            bundle_id="test.browser", window_title="Private fixture",
            source="accessibility", private_window=True,
        )
        with temp_dir_closing_databases() as tmp:
            db_path = Path(tmp) / "tracker.sqlite3"
            with patch.object(tracker_main, "DB_PATH", db_path), patch.object(
                tracker_main, "current_snapshot", return_value=snapshot
            ):
                self.assertIsNone(tracker_main.get_current_snapshot()["data"])
            self.assertFalse(db_path.exists())

    @unittest.skipIf(sys.platform == "win32", "requires rename of an open database")
    def test_get_current_snapshot_rejects_a_database_moved_during_capture(self) -> None:
        snapshot = Snapshot(
            observed_at="2026-04-06T09:00:00+00:00", app_name="Fixture Editor",
            bundle_id="test.editor", window_title="Fixture project", source="nsworkspace",
        )
        with temp_dir_closing_databases() as tmp:
            db_path = Path(tmp) / "tracker.sqlite3"
            with closing(TrackerDatabase(db_path, perform_maintenance=False, pin_request_file=True)) as db:
                moved = db_path.with_name("moved.sqlite3")

                def capture():
                    db_path.rename(moved)
                    return snapshot

                with patch.object(tracker_main, "DB_PATH", db_path), patch.object(
                    tracker_main, "database", return_value=db
                ), patch.object(tracker_main, "current_snapshot", side_effect=capture):
                    with self.assertRaises(tracker_main.TrackerRequestFileUnavailable):
                        tracker_main.get_current_snapshot()
                self.assertTrue(moved.exists())
                self.assertFalse(db_path.exists())

    def test_get_current_snapshot_does_not_initialize_missing_database(self) -> None:
        snapshot = Snapshot(
            observed_at="2026-04-06T09:00:00+00:00",
            app_name="cmux",
            bundle_id="dev.cmux",
            window_title="workspace",
            source="accessibility",
            browser_automation_status="not_applicable",
        )

        with temp_dir_closing_databases() as tmp:
            db_path = Path(tmp) / "tracker.sqlite3"
            with patch.object(tracker_main, "DB_PATH", db_path), patch.object(
                tracker_main, "current_snapshot", return_value=snapshot
            ), patch.dict(tracker_main.os.environ, {}, clear=True):
                result = tracker_main.get_current_snapshot()

                self.assertTrue(result["ok"])
                self.assertFalse(db_path.exists())
                self.assertEqual(tracker_main.os.environ[tracker_main.FORCE_CHROMIUM_AX_CAPTURE_ENV], "0")
                self.assertEqual(tracker_main.os.environ[tracker_main.FORCE_FRONTMOST_FALLBACK_CAPTURE_ENV], "0")
                self.assertEqual(tracker_main.os.environ[tracker_main.FORCE_BROWSER_HISTORY_URL_FALLBACK_ENV], "0")

    def test_get_timeline_uses_day_filter(self) -> None:
        mock_db = MagicMock()
        mock_db.encoded_timeline.return_value = []
        with patch.object(tracker_main, "database", return_value=mock_db):
            tracker_main.get_timeline({"day": "2026-04-06"})
        mock_db.encoded_timeline.assert_called_once_with(day="2026-04-06")

    def test_get_timeline_uses_range_filter(self) -> None:
        mock_db = MagicMock()
        mock_db.encoded_timeline.return_value = []
        with patch.object(tracker_main, "database", return_value=mock_db):
            tracker_main.get_timeline({"start": "2026-04-01T00:00:00", "end": "2026-04-07T23:59:59"})
        mock_db.encoded_timeline.assert_called_once_with("2026-04-01T00:00:00", "2026-04-07T23:59:59")

    def test_get_timeline_page_forwards_range_cursor_and_limit(self) -> None:
        mock_db = MagicMock()
        mock_db.timeline_page.return_value = {
            "items": [{"id": "42"}],
            "hasMore": True,
            "nextCursor": {
                "beforeEndedAt": "2026-04-06T09:05:00+00:00",
                "beforeSegmentId": "42",
            },
        }

        with patch.object(tracker_main, "database", return_value=mock_db):
            result = tracker_main.get_timeline_page({
                "start": "2026-04-01T00:00:00",
                "end": "2026-04-07T23:59:59",
                "beforeEndedAt": "2026-04-06T09:05:00+00:00",
                "beforeSegmentId": "42",
                "limit": 200,
            })

        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["items"], [{"id": "42"}])
        mock_db.timeline_page.assert_called_once_with(
            start="2026-04-01T00:00:00",
            end="2026-04-07T23:59:59",
            before_ended_at="2026-04-06T09:05:00+00:00",
            before_segment_id="42",
            limit=200,
        )

    def test_search_timeline_forwards_query_range_cursor_and_limit(self) -> None:
        mock_db = MagicMock()
        mock_db.search_timeline_page.return_value = {
            "items": [{"id": "42"}],
            "hasMore": True,
            "nextCursor": {
                "beforeEndedAt": "2026-04-06T09:05:00+00:00",
                "beforeSegmentId": "42",
            },
        }

        with patch.object(tracker_main, "database", return_value=mock_db):
            result = tracker_main.search_timeline({
                "query": "arc project",
                "start": "2026-04-01T00:00:00",
                "end": "2026-04-07T23:59:59",
                "beforeEndedAt": "2026-04-06T09:05:00+00:00",
                "beforeSegmentId": "42",
                "limit": 200,
            })

        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["items"], [{"id": "42"}])
        mock_db.search_timeline_page.assert_called_once_with(
            query="arc project",
            start="2026-04-01T00:00:00",
            end="2026-04-07T23:59:59",
            before_ended_at="2026-04-06T09:05:00+00:00",
            before_segment_id="42",
            limit=200,
        )

    def test_search_timeline_rejects_non_dict_selector(self) -> None:
        mock_db = MagicMock()

        with patch.object(tracker_main, "database", return_value=mock_db):
            result = tracker_main.search_timeline("not a payload")

        self.assertFalse(result["ok"])
        self.assertIsNone(result["data"])
        mock_db.search_timeline_page.assert_not_called()

    def test_timeline_page_accepts_day_selector(self) -> None:
        mock_db = MagicMock()
        mock_db.timeline_page.return_value = {"items": [], "hasMore": False, "nextCursor": None}

        with patch.object(tracker_main, "database", return_value=mock_db):
            result = tracker_main.get_timeline_page({"day": "2026-04-06"})

        self.assertTrue(result["ok"])
        mock_db.timeline_page.assert_called_once_with(
            start="2026-04-06T00:00:00",
            end="2026-04-06T23:59:59",
            before_ended_at=None,
            before_segment_id=None,
            limit=None,
        )

    def test_search_timeline_accepts_day_selector(self) -> None:
        mock_db = MagicMock()
        mock_db.search_timeline_page.return_value = {"items": [], "hasMore": False, "nextCursor": None}

        with patch.object(tracker_main, "database", return_value=mock_db):
            result = tracker_main.search_timeline({"query": "arc project", "day": "2026-04-06"})

        self.assertTrue(result["ok"])
        mock_db.search_timeline_page.assert_called_once_with(
            query="arc project",
            start="2026-04-06T00:00:00",
            end="2026-04-06T23:59:59",
            before_ended_at=None,
            before_segment_id=None,
            limit=None,
        )

    def test_timeline_page_rejects_empty_partial_and_mixed_selectors(self) -> None:
        for payload in (
            {},
            {"start": "2026-04-01T00:00:00"},
            {"end": "2026-04-07T23:59:59"},
            {
                "day": "2026-04-06",
                "start": "2026-04-01T00:00:00",
                "end": "2026-04-07T23:59:59",
            },
        ):
            with self.subTest(payload=payload):
                mock_db = MagicMock()
                with patch.object(tracker_main, "database", return_value=mock_db):
                    result = tracker_main.get_timeline_page(payload)

                self.assertFalse(result["ok"])
                self.assertIsNone(result["data"])
                mock_db.timeline_page.assert_not_called()

    def test_get_unclassified_segments_omitting_segment_ids_preserves_existing_behavior(self) -> None:
        mock_db = MagicMock()
        segments = [{"id": "segment-1"}, {"id": "segment-2"}]
        mock_db.fetch_unclassified_segments.return_value = segments

        with patch.object(tracker_main, "database", return_value=mock_db):
            result = tracker_main.get_unclassified_segments({})

        self.assertTrue(result["ok"])
        self.assertEqual(result["data"], segments)
        mock_db.fetch_unclassified_segments.assert_called_once_with(None, None, 50, None)

    def test_get_unclassified_segments_filters_to_requested_segment_ids(self) -> None:
        mock_db = MagicMock()
        mock_db.fetch_unclassified_segments.return_value = [{"id": "segment-2"}]

        with patch.object(tracker_main, "database", return_value=mock_db):
            result = tracker_main.get_unclassified_segments({
                "limit": 20,
                "segmentIds": ["segment-2", "unknown-segment"],
            })

        self.assertTrue(result["ok"])
        self.assertEqual(result["data"], [{"id": "segment-2"}])
        mock_db.fetch_unclassified_segments.assert_called_once_with(
            None,
            None,
            20,
            {"segment-2", "unknown-segment"},
        )

    def test_get_unclassified_segments_asks_for_the_longest_first_only_when_requested(self) -> None:
        mock_db = MagicMock()
        mock_db.fetch_unclassified_segments.return_value = []

        with patch.object(tracker_main, "database", return_value=mock_db):
            tracker_main.get_unclassified_segments({"limit": 10, "order": "longest_first"})
            tracker_main.get_unclassified_segments({"limit": 10, "order": "random"})

        self.assertEqual(
            mock_db.fetch_unclassified_segments.call_args_list[0],
            call(None, None, 10, None, longest_first=True),
        )
        self.assertEqual(mock_db.fetch_unclassified_segments.call_args_list[1], call(None, None, 10, None))

    def test_get_unclassified_segments_returns_no_segments_for_empty_segment_ids(self) -> None:
        mock_db = MagicMock()

        with patch.object(tracker_main, "database", return_value=mock_db):
            result = tracker_main.get_unclassified_segments({"segmentIds": []})

        self.assertTrue(result["ok"])
        self.assertEqual(result["data"], [])
        mock_db.fetch_unclassified_segments.assert_not_called()

    def test_get_unclassified_segments_rejects_invalid_segment_ids(self) -> None:
        for payload in (
            {"segmentIds": "segment-1"},
            {"segmentIds": ["segment-1", 2]},
        ):
            with self.subTest(payload=payload):
                mock_db = MagicMock()
                with patch.object(tracker_main, "database", return_value=mock_db):
                    result = tracker_main.get_unclassified_segments(payload)

                self.assertFalse(result["ok"])
                self.assertIsNone(result["data"])
                mock_db.fetch_unclassified_segments.assert_not_called()

    def test_get_dashboard_week_timeline_uses_compact_range_filter(self) -> None:
        mock_db = MagicMock()
        mock_db.dashboard_week_timeline.return_value = []
        mock_db.timeline.side_effect = AssertionError("dashboard week should use compact timeline")

        with patch.object(tracker_main, "database", return_value=mock_db):
            result = tracker_main.get_dashboard_week_timeline({
                "start": "2026-04-01T00:00:00",
                "end": "2026-04-07T23:59:59",
            })

        self.assertTrue(result["ok"])
        mock_db.dashboard_week_timeline.assert_called_once_with("2026-04-01T00:00:00", "2026-04-07T23:59:59")
        mock_db.timeline.assert_not_called()

    def test_get_project_trend_timeline_uses_slim_query(self) -> None:
        mock_db = MagicMock()
        mock_db.project_trend_timeline.return_value = []
        mock_db.timeline.side_effect = AssertionError("project trend should use the slim timeline")

        with patch.object(tracker_main, "database", return_value=mock_db):
            result = tracker_main.get_project_trend_timeline({
                "start": "2026-04-01T00:00:00",
                "end": "2026-04-07T23:59:59",
            })

        self.assertTrue(result["ok"])
        mock_db.project_trend_timeline.assert_called_once_with("2026-04-01T00:00:00", "2026-04-07T23:59:59")
        mock_db.timeline.assert_not_called()

    def test_get_live_tail_reads_database_tail_without_snapshot_capture(self) -> None:
        mock_db = MagicMock()
        mock_db.get_meta.side_effect = lambda key, default=None: {
            "tracker_mode": "tracking",
            "last_event_at": "2026-04-06T09:10:00+00:00",
        }.get(key, default)

        with patch.object(tracker_main, "database", return_value=mock_db), patch.object(
            tracker_main, "fetch_live_tail", return_value=[{"id": "42"}]
        ) as fetch, patch.object(tracker_main, "is_running", return_value=True), patch.object(
            tracker_main, "_tracker_storage_free_bytes", return_value=0
        ), patch.object(
            tracker_main, "current_snapshot"
        ) as snapshot:
            result = tracker_main.get_live_tail({
                "start": "2026-04-06T00:00:00",
                "end": "2026-04-06T23:59:59",
                "afterSegmentId": "42",
                "afterEndedAt": "2026-04-06T09:05:00+00:00",
                "limit": 8,
            })

        self.assertTrue(result["ok"])
        self.assertTrue(result["data"]["running"])
        self.assertEqual(result["data"]["trackerMode"], "tracking")
        self.assertEqual(result["data"]["lastEventAt"], "2026-04-06T09:10:00+00:00")
        self.assertEqual(result["data"]["storageFreeBytes"], 0)
        self.assertEqual(result["data"]["segments"], [{"id": "42"}])
        fetch.assert_called_once_with(
            mock_db,
            "2026-04-06T00:00:00",
            "2026-04-06T23:59:59",
            "42",
            "2026-04-06T09:05:00+00:00",
            8,
        )
        snapshot.assert_not_called()

    def test_fetch_live_tail_returns_updated_cursor_segment(self) -> None:
        with temp_dir_closing_databases() as tmp:
            db = TrackerDatabase(Path(tmp) / "tracker.sqlite3")
            with db.connect() as conn:
                conn.execute(
                    """
                    INSERT INTO activity_segments(
                      started_at, ended_at, duration_seconds, app_name, platform, source
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    ("2026-04-06T09:00:00+00:00", "2026-04-06T09:05:00+00:00", 300, "Mail", "macos", "accessibility"),
                )
                conn.execute(
                    """
                    INSERT INTO activity_segments(
                      started_at, ended_at, duration_seconds, app_name, platform, source
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    ("2026-04-06T09:05:00+00:00", "2026-04-06T09:10:00+00:00", 300, "Drifty", "macos", "accessibility"),
                )

            rows = fetch_live_tail(
                db,
                "2026-04-06T00:00:00+00:00",
                "2026-04-06T23:59:59+00:00",
                "2",
                "2026-04-06T09:09:00+00:00",
                8,
            )

        self.assertEqual([row["id"] for row in rows], ["2"])
        self.assertEqual(rows[0]["appName"], "Drifty")

    def test_get_top_sites_uses_range_aggregate(self) -> None:
        mock_db = MagicMock()
        mock_db.top_sites.return_value = []
        mock_db.timeline.side_effect = AssertionError("range top sites should aggregate in SQL")

        with patch.object(tracker_main, "database", return_value=mock_db):
            result = tracker_main.get_top_sites({
                "start": "2026-04-01T00:00:00",
                "end": "2026-04-07T23:59:59",
                "limit": 8,
            })

        self.assertTrue(result["ok"])
        mock_db.top_sites.assert_called_once_with("2026-04-01T00:00:00", "2026-04-07T23:59:59", 8)
        mock_db.timeline.assert_not_called()

    def test_get_reusable_ai_classifications_returns_json_serializable_mapping(self) -> None:
        mock_db = MagicMock()
        mock_db.get_reusable_ai_classifications.return_value = {
            "fp-one": {
                "segmentId": "1",
                "inputFingerprint": "fp-one",
                "category": "workspace",
                "productivity": "focus",
                "source": "llm",
                "confidence": 0.9,
                "reason": "Prior result",
                "aiResult": True,
                "stale": False,
            }
        }

        with patch.object(tracker_main, "database", return_value=mock_db):
            result = tracker_main.get_reusable_ai_classifications({"inputFingerprints": ["fp-one", 3, "fp-two"]})

        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["fp-one"]["segmentId"], "1")
        mock_db.get_reusable_ai_classifications.assert_called_once_with(["fp-one", "fp-two"])

    def test_save_classifications_command_reports_late_automatic_write_as_not_saved(self) -> None:
        with temp_dir_closing_databases() as tmp:
            db = TrackerDatabase(Path(tmp) / "tracker.sqlite3")
            db.record_snapshot(
                Snapshot(
                    observed_at="2026-04-06T09:00:00+00:00",
                    app_name="QA Activity",
                    bundle_id="so.drifty.qa",
                    window_title="Manual classification race",
                    source="accessibility",
                ),
                5,
            )
            segment_id = db.fetch_timeline("2026-04-06")[0]["id"]

            with patch.object(tracker_main, "database", return_value=db):
                manual_result = tracker_main.save_classifications({
                    "classifications": [{
                        "segmentId": segment_id,
                        "category": "learning",
                        "productivity": "focus",
                        "source": "manual",
                        "confidence": 1,
                    }]
                })
                late_result = tracker_main.save_classifications({
                    "classifications": [{
                        "segmentId": segment_id,
                        "category": "utility",
                        "productivity": "drift",
                        "source": "llm",
                        "confidence": 0.9,
                        "aiResult": True,
                    }]
                })

            self.assertEqual(manual_result["data"]["saved"], 1)
            self.assertEqual(late_result["data"]["saved"], 0)
            classification = db.fetch_timeline("2026-04-06")[0]["classification"]
            self.assertEqual(classification["category"], "learning")
            self.assertEqual(classification["productivity"], "focus")
            self.assertEqual(classification["source"], "manual")

    def test_classification_rule_handlers_forward_to_database(self) -> None:
        mock_db = MagicMock()
        mock_db.get_classification_rules.return_value = []
        mock_db.save_classification_rule.return_value = {"id": "rule-1"}
        mock_db.delete_classification_rule.return_value = 1
        mock_db.search_classification_rule_candidates.return_value = [{"id": "app:Linear"}]
        mock_db.apply_classification_rules.return_value = {"matchedCount": 1, "appliedCount": 1, "skippedCount": 0}

        with patch.object(tracker_main, "database", return_value=mock_db):
            rules = tracker_main.get_classification_rules({})
            saved = tracker_main.save_classification_rule({"input": {"targetKind": "app", "targetValue": "Linear"}})
            deleted = tracker_main.delete_classification_rule({"id": "rule-1"})
            candidates = tracker_main.search_classification_rule_candidates({"query": "lin", "targetKind": "app"})
            applied = tracker_main.apply_classification_rules({"start": "2026-04-06T00:00:00", "end": "2026-04-07T00:00:00"})

        self.assertTrue(rules["ok"])
        self.assertEqual(saved["data"]["id"], "rule-1")
        self.assertEqual(deleted["data"]["deleted"], 1)
        self.assertEqual(candidates["data"][0]["id"], "app:Linear")
        self.assertEqual(applied["data"]["appliedCount"], 1)
        mock_db.save_classification_rule.assert_called_once_with({"targetKind": "app", "targetValue": "Linear"})
        mock_db.delete_classification_rule.assert_called_once_with("rule-1")
        mock_db.search_classification_rule_candidates.assert_called_once_with("lin", target_kind="app")
        mock_db.apply_classification_rules.assert_called_once_with("2026-04-06T00:00:00", "2026-04-07T00:00:00")

    def test_set_developer_diagnostics_persists_frontmost_fallback_capture_flag(self) -> None:
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        db = TrackerDatabase(Path(temp.name) / "tracker.sqlite3", perform_maintenance=False)
        self.addCleanup(db.close)

        with patch.object(tracker_main, "database", return_value=db), patch.object(
            developer_diagnostics, "apply_developer_diagnostics_env"
        ) as apply_env:
            result = tracker_main.set_developer_diagnostics({
                "forceChromiumAxCapture": True,
                "forceFrontmostFallbackCapture": True,
                "forceBrowserHistoryUrlFallback": True,
                "enhancedContextEnabled": True,
                "enhancedContextCaptureLocal": False,
                "enhancedContextSourceFamilies": ["document_knowledge", "calendar_meeting"],
            })

        self.assertTrue(result["ok"])
        self.assertEqual(
            result["data"],
            {
                "forceChromiumAxCapture": True,
                "forceFrontmostFallbackCapture": True,
                "forceBrowserHistoryUrlFallback": True,
                "enhancedContextEnabled": True,
                "enhancedContextCaptureLocal": False,
                "enhancedContextSourceFamilies": ["document_knowledge", "calendar_meeting"],
            },
        )
        self.assertEqual(db.get_meta(tracker_main.FORCE_CHROMIUM_AX_CAPTURE_META_KEY), "true")
        self.assertEqual(db.get_meta(tracker_main.FORCE_FRONTMOST_FALLBACK_CAPTURE_META_KEY), "true")
        self.assertEqual(db.get_meta(tracker_main.FORCE_BROWSER_HISTORY_URL_FALLBACK_META_KEY), "true")
        self.assertEqual(db.get_meta(tracker_main.ENHANCED_CONTEXT_ENABLED_META_KEY), "true")
        self.assertEqual(db.get_meta(tracker_main.ENHANCED_CONTEXT_CAPTURE_LOCAL_META_KEY), "false")
        self.assertEqual(db.get_meta(tracker_main.ENHANCED_CONTEXT_SOURCE_FAMILIES_META_KEY),
                         "document_knowledge,calendar_meeting")
        apply_env.assert_called_once_with(db)

    def test_apply_developer_diagnostics_env_sets_frontmost_fallback_capture_env(self) -> None:
        mock_db = MagicMock()
        mock_db.get_meta.side_effect = lambda key, default=None: {
            tracker_main.FORCE_CHROMIUM_AX_CAPTURE_META_KEY: "false",
            tracker_main.FORCE_FRONTMOST_FALLBACK_CAPTURE_META_KEY: "true",
            tracker_main.FORCE_BROWSER_HISTORY_URL_FALLBACK_META_KEY: "true",
        }.get(key, default)

        with patch.dict(tracker_main.os.environ, {}, clear=True):
            tracker_main._apply_developer_diagnostics_env(mock_db)

            self.assertEqual(tracker_main.os.environ[tracker_main.FORCE_CHROMIUM_AX_CAPTURE_ENV], "0")
            self.assertEqual(tracker_main.os.environ[tracker_main.FORCE_FRONTMOST_FALLBACK_CAPTURE_ENV], "1")
            self.assertEqual(tracker_main.os.environ[tracker_main.FORCE_BROWSER_HISTORY_URL_FALLBACK_ENV], "1")
            self.assertEqual(tracker_main.os.environ[tracker_main.ENABLE_ADAPTIVE_CONTEXT_CAPTURE_ENV], "0")
            self.assertEqual(tracker_main.os.environ[tracker_main.ADAPTIVE_CONTEXT_SOURCE_FAMILIES_ENV], "")

    def test_apply_developer_diagnostics_env_sets_enhanced_context_capture_env(self) -> None:
        mock_db = MagicMock()
        mock_db.get_meta.side_effect = lambda key, default=None: {
            tracker_main.ENHANCED_CONTEXT_ENABLED_META_KEY: "true",
            tracker_main.ENHANCED_CONTEXT_CAPTURE_LOCAL_META_KEY: "true",
            tracker_main.ENHANCED_CONTEXT_SOURCE_FAMILIES_META_KEY: "document_knowledge,unknown,calendar_meeting",
        }.get(key, default)

        with patch.dict(tracker_main.os.environ, {}, clear=True):
            tracker_main._apply_developer_diagnostics_env(mock_db)

            self.assertEqual(tracker_main.os.environ[tracker_main.ENABLE_ADAPTIVE_CONTEXT_CAPTURE_ENV], "1")
            self.assertEqual(
                tracker_main.os.environ[tracker_main.ADAPTIVE_CONTEXT_SOURCE_FAMILIES_ENV],
                "document_knowledge,calendar_meeting",
            )

    def test_delete_activity_segments_forwards_string_ids_to_database(self) -> None:
        mock_db = MagicMock()
        mock_db.delete_activity_segments.return_value = 2

        with patch.object(tracker_main, "database", return_value=mock_db):
            result = tracker_main.delete_activity_segments({"ids": ["1", 2, "3", None]})

        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["deleted"], 2)
        mock_db.delete_activity_segments.assert_called_once_with(["1", "3"])

    def test_delete_history_range_forwards_payload_to_database(self) -> None:
        mock_db = MagicMock()
        mock_db.delete_history_range.return_value = {
            "activitySegments": 3,
            "classifications": 2,
            "youtubeMetadata": 1,
            "dryRun": True,
        }

        with patch.object(tracker_main, "database", return_value=mock_db):
            result = tracker_main.delete_history_range(
                {
                    "start": "2026-04-01",
                    "end": "2026-04-06",
                    "scopes": {"activity": True, "aiClassifications": False, "youtubeMetadata": True},
                    "dryRun": True,
                }
            )

        self.assertTrue(result["ok"])
        self.assertEqual(
            result["data"],
            {"activitySegments": 3, "classifications": 2, "youtubeMetadata": 1, "dryRun": True},
        )
        mock_db.delete_history_range.assert_called_once_with(
            start="2026-04-01",
            end="2026-04-06",
            scopes={"activity": True, "aiClassifications": False, "youtubeMetadata": True},
            dry_run=True,
        )

    def test_delete_history_range_defaults_to_all_time_real_delete(self) -> None:
        mock_db = MagicMock()
        mock_db.delete_history_range.return_value = {
            "activitySegments": 0,
            "classifications": 0,
            "youtubeMetadata": 0,
            "dryRun": False,
        }

        with patch.object(tracker_main, "database", return_value=mock_db):
            result = tracker_main.delete_history_range(
                {"scopes": {"activity": True, "aiClassifications": True, "youtubeMetadata": True}}
            )

        self.assertTrue(result["ok"])
        mock_db.delete_history_range.assert_called_once_with(
            start=None,
            end=None,
            scopes={"activity": True, "aiClassifications": True, "youtubeMetadata": True},
            dry_run=False,
        )

    def test_delete_history_range_requires_scopes_object(self) -> None:
        mock_db = MagicMock()

        with patch.object(tracker_main, "database", return_value=mock_db):
            result = tracker_main.delete_history_range({"start": "2026-04-01"})

        self.assertFalse(result["ok"])
        mock_db.delete_history_range.assert_not_called()

    def test_handle_power_state_sample_trims_and_skips_when_suppressed(self) -> None:
        mock_db = MagicMock()
        observed_at = datetime(2026, 4, 6, 9, 5, tzinfo=timezone.utc)
        power_state = PowerStateSample(
            observed_at=observed_at,
            should_capture=False,
            reason="non_user_visible_wake_type:darkwake",
        )

        should_skip = tracker_main.handle_power_state_sample(mock_db, power_state)

        self.assertTrue(should_skip)
        mock_db.trim_latest_segment.assert_called_once_with(observed_at.isoformat())
        mock_db.set_meta.assert_any_call(tracker_main.PASSIVE_AUDIO_LAST_SUPPORTED_AT_META_KEY, "")
        self.assert_audio_diagnostics_reset(mock_db, "power_suppressed")
        mock_db.set_meta.assert_any_call("tracker_mode", "suppressed")
        mock_db.set_meta.assert_any_call("capture_suppressed_reason", "non_user_visible_wake_type:darkwake")
        mock_db.set_meta.assert_any_call("last_capture_suppressed_at", observed_at.isoformat())

    def test_handle_power_state_sample_keeps_tracking_when_capture_allowed(self) -> None:
        mock_db = MagicMock()
        power_state = PowerStateSample(
            observed_at=datetime(2026, 4, 6, 9, 5, tzinfo=timezone.utc),
            should_capture=True,
            reason="active_power_state",
        )

        should_skip = tracker_main.handle_power_state_sample(mock_db, power_state)

        self.assertFalse(should_skip)
        mock_db.trim_latest_segment.assert_not_called()
        mock_db.set_meta.assert_not_called()

    def test_sample_seconds_since_previous_uses_default_for_first_capture(self) -> None:
        self.assertEqual(tracker_main.sample_seconds_since_previous(None, 12.0, default_seconds=5), 5)

    def test_sample_seconds_since_previous_accounts_for_delayed_loop(self) -> None:
        self.assertEqual(tracker_main.sample_seconds_since_previous(10.0, 17.4, default_seconds=5), 7)

    def test_sample_seconds_since_previous_keeps_minimum_interval(self) -> None:
        self.assertEqual(tracker_main.sample_seconds_since_previous(10.0, 12.0, default_seconds=5), 5)

    def test_daemon_fractional_capture_intervals_do_not_drift_in_stored_duration(self) -> None:
        for platform in ("darwin", "win32"):
            for passive in (False, True):
                for interval in (16 / 3, 17 / 3):
                    with self.subTest(platform=platform, passive=passive, interval=interval):
                        offsets = [i * interval for i in range(301)]
                        rows = self._stored_fractional_capture_sequence(platform, passive, offsets)
                        self.assertEqual(len(rows), 2, "the foreground changes halfway through")
                        self.assertEqual(
                            sum(row["duration_seconds"] for row in rows),
                            5 + round(offsets[-1]),
                            "continuous elapsed time must not be rounded away at every tick",
                        )
                        self.assertTrue(all(isinstance(row["duration_seconds"], int) for row in rows))

    def test_daemon_fractional_credit_resets_after_unavailable_foreground(self) -> None:
        for platform in ("darwin", "win32"):
            with self.subTest(platform=platform):
                rows = self._stored_fractional_capture_sequence(
                    platform, False, [0.0, 5.4, 10.8, 100.0, 105.4], unavailable_at=2,
                )
                self.assertEqual(sum(row["duration_seconds"] for row in rows), 20)

    def test_daemon_fractional_credit_resets_after_windows_sampling_gap(self) -> None:
        rows = self._stored_fractional_capture_sequence("win32", False, [0.0, 5.4, 15.5, 20.9])
        self.assertEqual(sum(row["duration_seconds"] for row in rows), 20)

    def _stored_fractional_capture_sequence(
        self, platform: str, passive: bool, offsets: list[float], *, unavailable_at=None,
    ):
        started = datetime(2026, 4, 6, 9, 0, tzinfo=timezone.utc)
        with temp_dir_closing_databases() as tmp:
            database = TrackerDatabase(Path(tmp) / "tracker.sqlite3", perform_maintenance=False)
            with patch.object(tracker_main.sys, "platform", platform), patch.object(
                tracker_main, "current_power_state", return_value=PowerStateSample(started, True, "owned fixture"),
            ), patch.object(tracker_main, "seconds_since_last_input", return_value=0.0), patch.object(
                tracker_main, "engagement_decision_for_tick",
                return_value=SimpleNamespace(should_capture=True, is_passive=passive),
            ), patch.object(tracker_main, "_apply_developer_diagnostics_env"), patch.object(
                tracker_main, "current_snapshot",
            ) as foreground, patch.object(tracker_main.time, "monotonic") as clock, patch("urllib.request.urlopen"), patch.object(tracker_main, "backfill_browser_history_context"), patch.object(
                tracker_main, "SAMPLE_SECONDS", 5,
            ):
                previous = None
                for i, offset in enumerate(offsets):
                    clock.return_value = 100.0 + offset
                    missing = i == unavailable_at
                    foreground.return_value = Snapshot(
                        observed_at=(started + timedelta(seconds=offset)).isoformat(),
                        app_name="Unavailable" if missing else "Synthetic timing app",
                        bundle_id=None if missing else "synthetic.timing.app",
                        window_title=None if missing else ("Before" if i < 150 else "After"),
                        source="unknown", frontmost_capture_source="unavailable" if missing else "win32-foreground",
                    )
                    previous = tracker_main._daemon_tick(database, previous)
                return database.connect().execute(
                    "SELECT duration_seconds FROM activity_segments ORDER BY id"
                ).fetchall()

    def test_audio_grace_is_bounded_and_rejects_future_or_invalid_timestamps(self) -> None:
        now = datetime(2026, 4, 6, 9, 5, tzinfo=timezone.utc)
        offset_timestamp = (now - timedelta(seconds=10)).astimezone(
            timezone(timedelta(hours=9))
        ).isoformat()

        self.assertTrue(tracker_main.audio_grace_is_active((now - timedelta(seconds=15)).isoformat(), now))
        self.assertTrue(tracker_main.audio_grace_is_active(offset_timestamp, now))
        self.assertFalse(tracker_main.audio_grace_is_active((now - timedelta(seconds=15.001)).isoformat(), now))
        self.assertFalse(tracker_main.audio_grace_is_active((now + timedelta(seconds=1)).isoformat(), now))
        self.assertFalse(tracker_main.audio_grace_is_active("2026-04-06T09:04:50", now))
        self.assertFalse(tracker_main.audio_grace_is_active("invalid", now))

    def test_engagement_decision_uses_foreground_audio_inside_lease(self) -> None:
        mock_db = MagicMock()
        mock_db.latest_local_engagement_evidence.return_value = None
        sample = ForegroundAudioSample(True, True, "active_output_owned_by_frontmost")
        now = datetime(2026, 4, 6, 9, 5, tzinfo=timezone.utc)

        with patch.object(tracker_main, "current_foreground_audio_sample", return_value=sample):
            decision = tracker_main.engagement_decision_for_tick(mock_db, 300, now=now)

        self.assertEqual(decision.kind, "capture_passive")
        mock_db.set_meta.assert_any_call("passive_lease_remaining_seconds", "1500")
        mock_db.set_meta.assert_any_call("foreground_audio_active", "true")
        mock_db.set_meta.assert_any_call(
            tracker_main.PASSIVE_AUDIO_LAST_SUPPORTED_AT_META_KEY,
            now.isoformat(),
        )

    def test_engagement_decision_does_not_probe_during_interactive_input_window(self) -> None:
        mock_db = MagicMock()

        with patch.object(tracker_main, "current_foreground_audio_sample") as audio_probe:
            decision = tracker_main.engagement_decision_for_tick(mock_db, 179.999)

        self.assertEqual(decision.kind, "capture_interactive")
        audio_probe.assert_not_called()
        mock_db.latest_local_engagement_evidence.assert_not_called()
        mock_db.set_meta.assert_any_call("idle_detection_available", "true")
        mock_db.set_meta.assert_any_call("idle_seconds", "179.999")
        mock_db.set_meta.assert_any_call(tracker_main.PASSIVE_AUDIO_LAST_SUPPORTED_AT_META_KEY, "")
        self.assert_audio_diagnostics_reset(mock_db, "interactive_input")

    def test_engagement_decision_preserves_capture_when_idle_detection_is_unavailable(self) -> None:
        mock_db = MagicMock()

        with patch.object(tracker_main, "current_foreground_audio_sample") as audio_probe:
            decision = tracker_main.engagement_decision_for_tick(mock_db, None)

        self.assertEqual(decision.kind, "capture_interactive")
        audio_probe.assert_not_called()
        mock_db.latest_local_engagement_evidence.assert_not_called()
        mock_db.set_meta.assert_any_call("idle_detection_available", "false")
        mock_db.set_meta.assert_any_call(tracker_main.PASSIVE_AUDIO_LAST_SUPPORTED_AT_META_KEY, "")
        self.assert_audio_diagnostics_reset(mock_db, "idle_detection_unavailable")

    def test_engagement_decision_contains_unexpected_audio_probe_failure(self) -> None:
        mock_db = MagicMock()
        mock_db.latest_local_engagement_evidence.return_value = None
        mock_db.get_meta.return_value = None

        with patch.object(
            tracker_main,
            "current_foreground_audio_sample",
            side_effect=ImportError("missing packaged module"),
        ):
            decision = tracker_main.engagement_decision_for_tick(mock_db, 300)

        self.assertEqual(decision.kind, "stop_and_trim_to_input")
        mock_db.set_meta.assert_any_call("foreground_audio_detection_available", "false")
        mock_db.set_meta.assert_any_call("foreground_audio_active", "false")
        mock_db.set_meta.assert_any_call("foreground_audio_reason", "probe_failed")

    def test_unexpected_audio_probe_failure_does_not_use_dropout_grace(self) -> None:
        mock_db = MagicMock()
        mock_db.latest_local_engagement_evidence.return_value = "foreground-audio"
        now = datetime(2026, 4, 6, 9, 5, tzinfo=timezone.utc)
        mock_db.get_meta.return_value = (now - timedelta(seconds=5)).isoformat()

        with patch.object(
            tracker_main,
            "current_foreground_audio_sample",
            side_effect=RuntimeError("unexpected HAL failure"),
        ):
            decision = tracker_main.engagement_decision_for_tick(mock_db, 300, now=now)

        self.assertEqual(decision.kind, "stop_and_keep_recorded")
        mock_db.get_meta.assert_not_called()

    def test_engagement_decision_limits_audio_dropout_grace_to_fifteen_seconds(self) -> None:
        mock_db = MagicMock()
        mock_db.latest_local_engagement_evidence.return_value = "foreground-audio"
        now = datetime(2026, 4, 6, 9, 5, tzinfo=timezone.utc)
        mock_db.get_meta.return_value = (now - timedelta(seconds=15)).isoformat()
        sample = ForegroundAudioSample(True, False, "no_active_output")

        with patch.object(tracker_main, "current_foreground_audio_sample", return_value=sample):
            within_grace = tracker_main.engagement_decision_for_tick(mock_db, 300, now=now)
            after_grace = tracker_main.engagement_decision_for_tick(
                mock_db,
                300,
                now=now + timedelta(milliseconds=1),
            )

        self.assertEqual(within_grace.kind, "capture_passive")
        self.assertEqual(after_grace.kind, "stop_and_keep_recorded")

    def test_engagement_decision_refuses_audio_grace_without_recorded_passive_time(self) -> None:
        mock_db = MagicMock()
        mock_db.latest_local_engagement_evidence.return_value = None
        now = datetime(2026, 4, 6, 9, 5, tzinfo=timezone.utc)
        mock_db.get_meta.return_value = (now - timedelta(seconds=5)).isoformat()
        sample = ForegroundAudioSample(True, False, "no_active_output")

        with patch.object(tracker_main, "current_foreground_audio_sample", return_value=sample):
            decision = tracker_main.engagement_decision_for_tick(mock_db, 300, now=now)

        self.assertEqual(decision.kind, "stop_and_trim_to_input")

    def test_engagement_decision_refuses_grace_when_output_belongs_to_another_app(self) -> None:
        mock_db = MagicMock()
        mock_db.latest_local_engagement_evidence.return_value = "foreground-audio"
        now = datetime(2026, 4, 6, 9, 5, tzinfo=timezone.utc)
        mock_db.get_meta.return_value = (now - timedelta(seconds=5)).isoformat()
        sample = ForegroundAudioSample(True, False, "active_output_not_owned_by_frontmost")

        with patch.object(tracker_main, "current_foreground_audio_sample", return_value=sample):
            decision = tracker_main.engagement_decision_for_tick(mock_db, 300, now=now)

        self.assertEqual(decision.kind, "stop_and_keep_recorded")
        mock_db.get_meta.assert_not_called()

    def test_power_suppression_prevents_grace_from_reopening_capture(self) -> None:
        now = datetime(2026, 4, 6, 9, 5, tzinfo=timezone.utc)
        with temp_dir_closing_databases() as tmp:
            db = TrackerDatabase(Path(tmp) / "tracker.sqlite3")
            db.record_snapshot(
                Snapshot(
                    observed_at=(now - timedelta(seconds=10)).isoformat(),
                    app_name="Audio Review",
                    bundle_id="com.example.audio-review",
                    window_title="Review",
                    source="accessibility",
                    engagement_evidence="foreground-audio",
                ),
                5,
            )
            db.set_meta(
                tracker_main.PASSIVE_AUDIO_LAST_SUPPORTED_AT_META_KEY,
                (now - timedelta(seconds=5)).isoformat(),
            )
            tracker_main.handle_power_state_sample(
                db,
                PowerStateSample(
                    observed_at=now - timedelta(seconds=4),
                    should_capture=False,
                    reason="clamshell_sleep_state",
                ),
            )
            sample = ForegroundAudioSample(True, False, "no_active_output")

            with patch.object(tracker_main, "current_foreground_audio_sample", return_value=sample):
                decision = tracker_main.engagement_decision_for_tick(db, 300, now=now)

            self.assertEqual(decision.kind, "stop_and_keep_recorded")
            self.assertEqual(db.get_meta(tracker_main.PASSIVE_AUDIO_LAST_SUPPORTED_AT_META_KEY), "")

    def test_engagement_decision_does_not_probe_or_extend_expired_lease(self) -> None:
        mock_db = MagicMock()
        mock_db.latest_local_engagement_evidence.return_value = "foreground-audio"

        with patch.object(tracker_main, "current_foreground_audio_sample") as audio_probe:
            decision = tracker_main.engagement_decision_for_tick(mock_db, 1800)

        self.assertEqual(decision.kind, "stop_and_keep_recorded")
        audio_probe.assert_not_called()
        mock_db.set_meta.assert_any_call("passive_lease_remaining_seconds", "0")

    def test_engagement_decision_rounds_remaining_lease_up_while_capture_is_valid(self) -> None:
        mock_db = MagicMock()
        mock_db.latest_local_engagement_evidence.return_value = None
        sample = ForegroundAudioSample(True, True, "active_output_owned_by_frontmost")

        with patch.object(tracker_main, "current_foreground_audio_sample", return_value=sample):
            decision = tracker_main.engagement_decision_for_tick(mock_db, 1799.5)

        self.assertEqual(decision.kind, "capture_passive")
        mock_db.set_meta.assert_any_call("passive_lease_remaining_seconds", "1")

    def test_apply_engagement_stop_preserves_supported_time_but_trims_unsupported_idle(self) -> None:
        now = datetime(2026, 4, 6, 9, 5, tzinfo=timezone.utc)
        keep_db = MagicMock()
        trim_db = MagicMock()

        tracker_main.apply_engagement_stop(
            keep_db,
            tracker_main.EngagementDecision("stop_and_keep_recorded"),
            300,
            now=now,
        )
        tracker_main.apply_engagement_stop(
            trim_db,
            tracker_main.EngagementDecision("stop_and_trim_to_input"),
            300,
            now=now,
        )

        keep_db.trim_latest_segment.assert_not_called()
        trim_db.trim_latest_segment.assert_called_once_with((now - timedelta(seconds=300)).isoformat())
        keep_db.set_meta.assert_any_call(tracker_main.PASSIVE_AUDIO_LAST_SUPPORTED_AT_META_KEY, "")
        self.assert_audio_diagnostics_reset(keep_db, "engagement_stopped")
        keep_db.set_meta.assert_any_call("tracker_mode", "idle")
        trim_db.set_meta.assert_any_call(tracker_main.PASSIVE_AUDIO_LAST_SUPPORTED_AT_META_KEY, "")
        self.assert_audio_diagnostics_reset(trim_db, "engagement_stopped")
        trim_db.set_meta.assert_any_call("tracker_mode", "idle")

    @patch("app.main.sys.platform", "darwin")
    def test_daemon_skips_idle_and_snapshot_when_power_state_suppressed(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"
            mock_db = MagicMock()
            power_state = PowerStateSample(
                observed_at=datetime(2026, 4, 6, 9, 5, tzinfo=timezone.utc),
                should_capture=False,
                reason="non_user_visible_wake_type:darkwake",
            )
            with patch.object(tracker_main, "database", return_value=mock_db), patch.object(
                tracker_main, "current_power_state", return_value=power_state
            ), patch.object(tracker_main, "seconds_since_last_input") as idle, patch.object(
                tracker_main, "current_snapshot"
            ) as snapshot, patch.object(
                tracker_main, "current_foreground_audio_sample"
            ) as audio_probe, patch.object(
                tracker_main.time, "sleep", side_effect=KeyboardInterrupt
            ):
                with self.assertRaises(KeyboardInterrupt):
                    tracker_main.daemon()

        idle.assert_not_called()
        snapshot.assert_not_called()
        audio_probe.assert_not_called()
        mock_db.trim_latest_segment.assert_called_once_with(power_state.observed_at.isoformat())
        mock_db.set_meta.assert_any_call(tracker_main.PASSIVE_AUDIO_LAST_SUPPORTED_AT_META_KEY, "")
        mock_db.set_meta.assert_any_call("tracker_mode", "suppressed")

    @patch("app.main.sys.platform", "darwin")
    def test_daemon_resumes_with_default_sample_after_power_suppression(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"
            mock_db = MagicMock()
            suppressed = PowerStateSample(
                observed_at=datetime(2026, 4, 6, 9, 5, tzinfo=timezone.utc),
                should_capture=False,
                reason="clamshell_sleep_state",
            )
            active = PowerStateSample(
                observed_at=datetime(2026, 4, 6, 9, 6, tzinfo=timezone.utc),
                should_capture=True,
                reason="active_power_state",
            )
            snapshot = Snapshot(
                observed_at="2026-04-06T09:06:00+00:00",
                app_name="cmux",
                bundle_id="dev.cmux",
                window_title="workspace",
                source="accessibility",
            )
            with patch.object(tracker_main, "database", return_value=mock_db), patch.object(
                tracker_main, "current_power_state", side_effect=[suppressed, active]
            ), patch.object(tracker_main, "seconds_since_last_input", return_value=0.0), patch.object(
                tracker_main, "_apply_developer_diagnostics_env"
            ), patch.object(
                tracker_main, "current_snapshot", return_value=snapshot
            ), patch.object(
                tracker_main.time, "monotonic", return_value=190.0
            ), patch("urllib.request.urlopen"), patch.object(
                tracker_main, "backfill_browser_history_context"
            ), patch.object(
                tracker_main.time, "sleep", side_effect=[None, KeyboardInterrupt]
            ):
                with self.assertRaises(KeyboardInterrupt):
                    tracker_main.daemon()

        mock_db.record_snapshot.assert_called_once()
        self.assertEqual(mock_db.record_snapshot.call_args.args[1], tracker_main.SAMPLE_SECONDS)
        mock_db.set_meta.assert_any_call("tracker_mode", "suppressed")
        mock_db.set_meta.assert_any_call("tracker_mode", "tracking")

    def test_daemon_stops_sampling_when_owning_app_exits(self) -> None:
        for platform in ("darwin", "win32"):
            with self.subTest(platform=platform):
                owner = MagicMock()
                owner.is_alive.return_value = True
                owner.wait_until_exit.return_value = True
                owner_context = MagicMock()
                owner_context.__enter__.return_value = owner
                stop_event = MagicMock()
                stop_event.requested.return_value = False
                stop_event.wait.return_value = True
                create_stop_event = MagicMock(return_value=stop_event)
                lock_file = MagicMock()
                with patch.object(tracker_main.sys, "platform", platform), patch.dict(sys.modules, {
                    "app.windows_daemon_shutdown": SimpleNamespace(WindowsDaemonStopEvent=create_stop_event)
                }), patch.object(
                    process_liveness, "tracker_app_owner", return_value=owner_context, create=True
                ), patch.object(tracker_main, "_acquire_tracker_daemon_lock", return_value=lock_file), patch.object(
                    tracker_main, "_release_tracker_daemon_lock"
                ) as release_lock, patch.object(tracker_main, "_write_tracker_pid"), patch.object(
                    tracker_main, "_remove_pid_record_if_owned"
                ) as remove_pid, patch.object(tracker_main, "database", return_value=MagicMock()), patch.object(
                    tracker_main, "_maybe_create_periodic_backup", return_value=0.0
                ), patch.object(tracker_main, "_maybe_ingest_dev_signals", return_value=0.0), patch.object(
                    tracker_main, "_daemon_tick", return_value=1.0
                ) as tick, patch.object(tracker_main, "_close_loaded_windows_capture") as close_capture, patch.object(
                    tracker_main.time, "sleep", side_effect=[None, KeyboardInterrupt]
                ):
                    try:
                        tracker_main.daemon()
                    except KeyboardInterrupt:
                        # Bound the old unowned loop so the regression fails by count,
                        # rather than leaving a real sampling process behind.
                        pass

                tick.assert_called_once()
                if platform == "win32":
                    create_stop_event.assert_called_once_with(tracker_main.DB_PATH)
                    stop_event.wait.assert_called_once_with(tracker_main.SAMPLE_SECONDS, owner=owner)
                    stop_event.close.assert_called_once()
                    owner.wait_until_exit.assert_not_called()
                else:
                    create_stop_event.assert_not_called()
                    owner.wait_until_exit.assert_called_once_with(tracker_main.SAMPLE_SECONDS)
                close_capture.assert_called_once()
                remove_pid.assert_called_once_with(os.getpid())
                release_lock.assert_called_once_with(lock_file)
                owner_context.__exit__.assert_called_once()

    def test_daemon_does_not_start_after_owning_app_has_already_exited(self) -> None:
        owner = MagicMock()
        owner.is_alive.return_value = False
        owner_context = MagicMock()
        owner_context.__enter__.return_value = owner
        with patch.object(
            process_liveness, "tracker_app_owner", return_value=owner_context, create=True
        ), patch.object(tracker_main, "_acquire_tracker_daemon_lock") as acquire_lock, patch.object(
            tracker_main, "_release_tracker_daemon_lock"
        ), patch.object(tracker_main, "_remove_pid_record_if_owned"), patch.object(
            tracker_main, "_write_tracker_pid"
        ) as write_pid, patch.object(tracker_main, "database", return_value=MagicMock()) as open_db, patch.object(
            tracker_main, "_maybe_create_periodic_backup", return_value=0.0
        ), patch.object(tracker_main, "_maybe_ingest_dev_signals", return_value=0.0), patch.object(
            tracker_main, "_daemon_tick"
        ) as tick, patch.object(tracker_main.time, "sleep", side_effect=KeyboardInterrupt):
            try:
                tracker_main.daemon()
            except KeyboardInterrupt:
                pass

        acquire_lock.assert_not_called()
        write_pid.assert_not_called()
        open_db.assert_not_called()
        tick.assert_not_called()
        owner_context.__exit__.assert_called_once()

    def test_daemon_releases_lock_if_owner_exits_during_lock_acquisition(self) -> None:
        owner = MagicMock()
        owner.is_alive.side_effect = [True, False]
        owner_context = MagicMock()
        owner_context.__enter__.return_value = owner
        lock_file = MagicMock()
        with patch.object(
            process_liveness, "tracker_app_owner", return_value=owner_context
        ), patch.object(tracker_main, "_acquire_tracker_daemon_lock", return_value=lock_file), patch.object(
            tracker_main, "_release_tracker_daemon_lock"
        ) as release_lock, patch.object(tracker_main, "database") as open_db:
            tracker_main.daemon()

        release_lock.assert_called_once_with(lock_file)
        open_db.assert_not_called()

    def test_daemon_windows_owner_gone_before_binding_skips_startup(self) -> None:
        from app import windows_process_liveness as windows_owner

        kernel32 = MagicMock()
        kernel32.OpenProcess.return_value = None
        with patch.object(windows_owner.sys, "platform", "win32"), patch.dict(os.environ, {
            windows_owner.TRACKER_APP_PID_ENV: "42",
            windows_owner.TRACKER_APP_CREATION_TIME_ENV: "77",
        }), patch.object(windows_owner.ctypes, "WinDLL", return_value=kernel32, create=True), patch.object(
            windows_owner.ctypes, "get_last_error", return_value=87, create=True
        ), patch.object(tracker_main, "_daemon_with_owner") as startup:
            tracker_main.daemon()
        startup.assert_not_called()  # No daemon locks, database, workers or capture.

    @patch("app.main.sys.platform", "darwin")
    def test_daemon_recovers_from_sqlite_lock_during_startup(self) -> None:
        for phase in ("database_initialization", "startup_metadata"):
            with self.subTest(phase=phase), temp_dir_closing_databases() as tmp:
                path = Path(tmp) / "tracker.sqlite3"
                db = TrackerDatabase(path, perform_maintenance=False)
                db.set_meta(tracker_main.PASSIVE_AUDIO_LAST_SUPPORTED_AT_META_KEY, "stale")
                connect = TrackerDatabase.connect

                def fast_connect(instance):
                    connection = connect(instance)
                    # Exercise real SQLite contention without a five-second
                    # busy wait on each test attempt; production is unchanged.
                    connection.execute("PRAGMA busy_timeout = 1")
                    return connection

                snapshot = Snapshot(
                    observed_at="2026-10-04T09:00:05+00:00",
                    app_name="Synthetic Editor",
                    bundle_id="test.synthetic.editor",
                    window_title="Synthetic startup recovery",
                    source="accessibility",
                )
                power = PowerStateSample(
                    observed_at=datetime(2026, 10, 4, 9, tzinfo=timezone.utc),
                    should_capture=True,
                    reason="ok",
                )
                with closing(sqlite3.connect(path)) as blocker:
                    blocker.execute("BEGIN IMMEDIATE")
                    waits = []

                    def wait(seconds):
                        waits.append(seconds)
                        if len(waits) <= 2:
                            self.assertEqual(tracker_main._read_tracker_pid(), os.getpid())
                            self.assertEqual(db.connect().execute("SELECT COUNT(*) FROM activity_segments").fetchone()[0], 0)
                            if len(waits) == 2:
                                blocker.rollback()
                        else:
                            raise KeyboardInterrupt

                    with patch.object(tracker_main, "DB_PATH", path), patch.object(
                        tracker_main, "_DATABASE_CACHE", db if phase == "startup_metadata" else None
                    ), patch.object(TrackerDatabase, "connect", fast_connect), patch.object(
                        tracker_main, "current_power_state", return_value=power
                    ), patch.object(tracker_main, "seconds_since_last_input", return_value=0.0), patch.object(
                        tracker_main, "current_snapshot", return_value=snapshot
                    ), patch.object(tracker_main, "_apply_developer_diagnostics_env"), patch("urllib.request.urlopen"), patch.object(tracker_main, "backfill_browser_history_context"), patch.object(
                        tracker_main, "capture_tracker_exception"
                    ) as capture_exception, patch.object(tracker_main.sys, "stderr", MagicMock()) as stderr, patch.object(
                        tracker_main.time, "sleep", side_effect=wait
                    ):
                        with self.assertRaises(KeyboardInterrupt):
                            tracker_main._daemon_with_owner(None)
                        self.assertFalse(tracker_main.pid_path().exists())
                        with tracker_main.tracker_daemon_lock() as acquired:
                            self.assertTrue(acquired)
                        capture_exception.assert_called_once()
                        self.assertEqual(capture_exception.call_args.args[1], {"phase": "daemon_database_startup"})
                        self.assertEqual(sum(
                            1 for entry in stderr.write.call_args_list
                            if entry.args[0] == "tracker database startup locked; retrying:"
                        ), 2)

                self.assertEqual(waits, [tracker_main.SAMPLE_SECONDS] * 3)
                rows = db.connect().execute("SELECT app_name, duration_seconds FROM activity_segments").fetchall()
                self.assertEqual([(row[0], row[1]) for row in rows], [(snapshot.app_name, tracker_main.SAMPLE_SECONDS)])
                self.assertEqual(db.get_meta("last_event_at"), snapshot.observed_at)
                self.assertEqual(db.get_meta("tracker_mode"), "tracking")
                self.assertEqual(db.get_meta(tracker_main.PASSIVE_AUDIO_LAST_SUPPORTED_AT_META_KEY), "")

    @patch("app.main.sys.platform", "darwin")
    def test_daemon_does_not_retry_non_lock_startup_errors(self) -> None:
        for message in ("attempt to write a readonly database", "disk I/O error", "database disk image is malformed"):
            with self.subTest(message=message), TemporaryDirectory() as tmp, patch.object(
                tracker_main, "DB_PATH", Path(tmp) / "tracker.sqlite3"
            ), patch.object(tracker_main, "database", side_effect=sqlite3.OperationalError(message)), patch.object(
                tracker_main.time, "sleep"
            ) as wait, patch.object(tracker_main, "_daemon_tick") as tick:
                with self.assertRaisesRegex(sqlite3.OperationalError, message):
                    tracker_main._daemon_with_owner(None)
                wait.assert_not_called()
                tick.assert_not_called()
                self.assertFalse(tracker_main.pid_path().exists())
                with tracker_main.tracker_daemon_lock() as acquired:
                    self.assertTrue(acquired)

    def test_daemon_keeps_capture_before_and_after_storage_failure_in_separate_intervals(self) -> None:
        started = datetime(2026, 11, 6, 9, tzinfo=timezone.utc)
        elapsed = 0
        sample_seconds = tracker_main.SAMPLE_SECONDS

        def snapshot(**_kwargs):
            return Snapshot(
                observed_at=(started + timedelta(seconds=elapsed)).isoformat(),
                app_name="Synthetic Editor",
                bundle_id="test.synthetic.editor",
                window_title="Same document",
                source="accessibility",
            )

        def wait(_seconds):
            nonlocal elapsed
            elapsed += sample_seconds
            if elapsed == 4 * sample_seconds:
                raise KeyboardInterrupt

        def at(index):
            return (started + timedelta(seconds=index * sample_seconds)).isoformat()

        with temp_dir_closing_databases() as tmp:
            path = Path(tmp) / "tracker.sqlite3"
            db = TrackerDatabase(path, perform_maintenance=False)
            set_meta = db.set_meta

            def write_meta(key, value):
                if elapsed == sample_seconds and key == "idle_detection_available":
                    raise sqlite3.OperationalError("disk I/O error")
                return set_meta(key, value)

            with patch.object(tracker_main.sys, "platform", "darwin"), patch.object(
                tracker_main, "_frozen_macos", return_value=False
            ), patch.object(tracker_main, "DB_PATH", path), patch.object(
                tracker_main, "_DATABASE_CACHE", db
            ), patch.object(db, "set_meta", side_effect=write_meta), patch.object(
                tracker_main, "current_power_state", return_value=PowerStateSample(started, True, "ok")
            ), patch.object(tracker_main, "seconds_since_last_input", return_value=0.0), patch.object(
                tracker_main, "current_snapshot", side_effect=snapshot
            ), patch.object(tracker_main, "backfill_browser_history_context"), patch.object(
                tracker_main, "capture_tracker_exception"
            ) as report, patch.object(
                tracker_main.sys, "stderr", new=io.StringIO()
            ), patch.object(tracker_main.time, "monotonic", side_effect=lambda: 100.0 + elapsed), patch.object(
                tracker_main.time, "sleep", side_effect=wait
            ):
                with self.assertRaises(KeyboardInterrupt):
                    tracker_main._daemon_with_owner(None)

            report.assert_called_once()
            self.assertEqual(report.call_args.args[1], {"phase": "daemon_tick"})
            rows = db.connect().execute(
                "SELECT started_at, ended_at, duration_seconds FROM activity_segments ORDER BY id"
            ).fetchall()
            self.assertEqual([tuple(row) for row in rows], [
                (at(0), at(0), sample_seconds),
                (at(2), at(3), 2 * sample_seconds),
            ])
            self.assertEqual(db.get_meta("last_event_at"), at(3))
            self.assertEqual(db.connect().execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_startup_sqlite_lock_detection_supports_old_and_extended_errors(self) -> None:
        for message in ("database is locked", "database table is locked: tracker_meta", "database schema is locked: main"):
            self.assertTrue(tracker_main._is_sqlite_lock_error(sqlite3.OperationalError(message)))
        for code, retryable in ((5, True), (6, True), (517, True), (262, True), (10, False), (14, False)):
            with self.subTest(code=code):
                error = sqlite3.OperationalError("extended result")
                error.sqlite_errorcode = code
                self.assertEqual(tracker_main._is_sqlite_lock_error(error), retryable)

    def test_daemon_startup_lock_wait_honors_stop_and_owner_exit(self) -> None:
        for platform, owned in (("win32", False), ("win32", True), ("darwin", True)):
            with self.subTest(platform=platform, owned=owned):
                owner = MagicMock() if owned else None
                if owner is not None:
                    owner.is_alive.return_value = True
                    owner.wait_until_exit.return_value = True
                stop_event = MagicMock()
                stop_event.requested.return_value = False
                stop_event.wait.return_value = True
                with patch.object(tracker_main.sys, "platform", platform), patch.dict(sys.modules, {
                    "app.windows_daemon_shutdown": SimpleNamespace(WindowsDaemonStopEvent=lambda _db: stop_event)
                }), patch.object(tracker_main, "_acquire_tracker_daemon_lock", return_value=MagicMock()), patch.object(
                    tracker_main, "_release_tracker_daemon_lock"
                ) as release, patch.object(tracker_main, "_write_tracker_pid"), patch.object(
                    tracker_main, "_remove_pid_record_if_owned"
                ) as remove_pid, patch.object(
                    tracker_main, "database", side_effect=sqlite3.OperationalError("database is locked")
                ) as open_db, patch.object(tracker_main, "_daemon_tick") as tick, patch.object(
                    tracker_main, "_close_loaded_windows_capture"
                ), patch.object(tracker_main, "capture_tracker_exception"), patch.object(
                    tracker_main.sys, "stderr", MagicMock()
                ):
                    tracker_main._daemon_with_owner(owner)
                open_db.assert_called_once_with(daemon_bootstrap=True)
                tick.assert_not_called()
                release.assert_called_once()
                remove_pid.assert_called_once_with(os.getpid())
                if platform == "win32":
                    expected = {} if owner is None else {"owner": owner}
                    stop_event.wait.assert_called_once_with(tracker_main.SAMPLE_SECONDS, **expected)
                    stop_event.close.assert_called_once()
                else:
                    owner.wait_until_exit.assert_called_once_with(tracker_main.SAMPLE_SECONDS)

    @patch("app.main.sys.platform", "darwin")
    def test_daemon_records_runtime_fingerprint_on_start(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"
            mock_db = MagicMock()
            power_state = PowerStateSample(
                observed_at=datetime(2026, 4, 6, 9, 5, tzinfo=timezone.utc),
                should_capture=False,
                reason="non_user_visible_wake_type:darkwake",
            )
            with patch.object(tracker_main, "database", return_value=mock_db), patch.object(
                tracker_main, "_tracker_runtime_fingerprint", return_value="runtime-fp"
            ), patch.object(tracker_main, "current_power_state", return_value=power_state), patch.object(
                tracker_main.time, "sleep", side_effect=KeyboardInterrupt
            ):
                with self.assertRaises(KeyboardInterrupt):
                    tracker_main.daemon()

        mock_db.set_meta.assert_any_call(tracker_main.TRACKER_RUNTIME_FINGERPRINT_META_KEY, "runtime-fp")
        self.assert_audio_diagnostics_reset(mock_db, "daemon_started")

    @patch("app.main.sys.platform", "darwin")
    def test_daemon_checks_for_a_due_backup_while_it_remains_running(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"
            mock_db = MagicMock()
            power_state = PowerStateSample(
                observed_at=datetime(2026, 4, 6, 9, 5, tzinfo=timezone.utc),
                should_capture=False,
                reason="non_user_visible_wake_type:darkwake",
            )
            with patch.object(tracker_main, "database", return_value=mock_db), patch.object(
                tracker_main, "current_power_state", return_value=power_state
            ), patch.object(
                tracker_main.time,
                "time",
                side_effect=[0.0, float(tracker_main.DATABASE_BACKUP_CHECK_SECONDS)],
            ), patch.object(
                tracker_main, "DaemonMaintenance"
            ) as maintenance, patch.object(
                tracker_main.time, "sleep", side_effect=KeyboardInterrupt
            ):
                with self.assertRaises(KeyboardInterrupt):
                    tracker_main.daemon()

        maintenance.return_value.request_backup.assert_called_once_with()
        maintenance.return_value.close.assert_called_once_with()

    @patch("app.main.sys.platform", "darwin")
    def test_daemon_ingests_dev_signals_when_the_window_is_due(self) -> None:
        """Agent turns stay current without opening the Your Agents tab."""
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"
            mock_db = MagicMock()
            power_state = PowerStateSample(
                observed_at=datetime(2026, 4, 6, 9, 5, tzinfo=timezone.utc),
                should_capture=False,
                reason="non_user_visible_wake_type:darkwake",
            )
            with patch.object(tracker_main, "database", return_value=mock_db), patch.object(
                tracker_main, "current_power_state", return_value=power_state
            ), patch.object(
                tracker_main.time,
                "time",
                side_effect=[0.0, float(tracker_main.DEV_SIGNALS_INGEST_INTERVAL_SECONDS)],
            ), patch.object(
                tracker_main, "DaemonMaintenance"
            ) as maintenance, patch.object(
                tracker_main.time, "sleep", side_effect=KeyboardInterrupt
            ):
                with self.assertRaises(KeyboardInterrupt):
                    tracker_main.daemon()

        maintenance.assert_called_once_with(
            tracker_main.DB_PATH,
            backfill_days=tracker_main.DEV_SIGNALS_BACKFILL_DAYS,
            max_files=tracker_main.DEV_SIGNALS_DAEMON_MAX_FILES,
        )
        maintenance.return_value.request_agent_ingest.assert_called_once_with()
        maintenance.return_value.close.assert_called_once_with()

    @patch("app.main.sys.platform", "darwin")
    def test_unexpected_periodic_backup_scheduling_error_does_not_skip_sampling(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"
            mock_db = MagicMock()
            maintenance = MagicMock()
            maintenance.request_backup.side_effect = RuntimeError("backup scheduling bug")
            power_state = PowerStateSample(
                observed_at=datetime(2026, 4, 6, 9, 5, tzinfo=timezone.utc),
                should_capture=False,
                reason="non_user_visible_wake_type:darkwake",
            )
            with patch.object(tracker_main, "database", return_value=mock_db), patch.object(
                tracker_main, "current_power_state", return_value=power_state
            ) as current_power_state, patch.object(
                tracker_main.time,
                "time",
                side_effect=[0.0, float(tracker_main.DATABASE_BACKUP_CHECK_SECONDS)],
            ), patch.object(
                tracker_main, "capture_tracker_exception"
            ) as capture_exception, patch.object(
                tracker_main.sys, "stderr", MagicMock()
            ), patch.object(
                tracker_main, "DaemonMaintenance", return_value=maintenance
            ), patch.object(
                tracker_main.time, "sleep", side_effect=KeyboardInterrupt
            ):
                with self.assertRaises(KeyboardInterrupt):
                    tracker_main.daemon()

        current_power_state.assert_called_once_with()
        capture_exception.assert_called_once()
        self.assertEqual(
            capture_exception.call_args.args[1],
            {"phase": "database_periodic_backup"},
        )

    def test_periodic_backup_check_handles_interval_and_clock_correction(self) -> None:
        mock_db = MagicMock()
        interval = float(tracker_main.DATABASE_BACKUP_CHECK_SECONDS)

        self.assertEqual(
            tracker_main._maybe_create_periodic_backup(
                mock_db, 100.0, now_wall_seconds=100.0 + interval - 1
            ),
            100.0,
        )
        mock_db.request_backup.assert_not_called()

        self.assertEqual(
            tracker_main._maybe_create_periodic_backup(
                mock_db, 100.0, now_wall_seconds=100.0 + interval
            ),
            100.0 + interval,
        )
        mock_db.request_backup.assert_called_once_with()

        self.assertEqual(
            tracker_main._maybe_create_periodic_backup(
                mock_db, 100.0 + interval, now_wall_seconds=50.0
            ),
            50.0,
        )
        mock_db.request_backup.assert_called_once_with()

    def test_daemon_tick_leaves_gap_when_foreground_identity_is_unavailable(self) -> None:
        mock_db = MagicMock()
        power_state = PowerStateSample(
            observed_at=datetime(2026, 4, 6, 9, 0, tzinfo=timezone.utc),
            should_capture=True,
            reason="ok",
        )
        snapshot = Snapshot(
            observed_at="2026-04-06T09:00:00+00:00",
            app_name="Unavailable",
            bundle_id=None,
            window_title=None,
            source="unknown",
            frontmost_capture_source="unavailable",
        )
        with patch.object(tracker_main, "current_power_state", return_value=power_state), patch.object(
            tracker_main, "seconds_since_last_input", return_value=0.0
        ), patch.object(tracker_main, "_apply_developer_diagnostics_env"), patch.object(
            tracker_main, "current_snapshot", return_value=snapshot
        ), patch("urllib.request.urlopen") as metadata_fetch, patch.object(
            tracker_main, "backfill_browser_history_context"
        ) as history_backfill:
            next_tick = tracker_main._daemon_tick(mock_db, 37.0)

        self.assertIsNone(next_tick)
        mock_db.record_snapshot.assert_not_called()
        metadata_fetch.assert_not_called()
        history_backfill.assert_not_called()
        self.assertNotIn(call("last_event_at", snapshot.observed_at), mock_db.set_meta.call_args_list)

    def test_daemon_tick_bounds_sampling_gaps_in_stored_activity(self) -> None:
        cases = (
            ("win32", 7.4, 7, 1),
            ("win32", 10.0, 10, 1),
            ("win32", 10.1, 5, 2),
            ("win32", 13.0, 5, 2),
            ("win32", 1800.0, 5, 2),
            ("darwin", 7.4, 7, 1),
            ("darwin", 10.0, 10, 1),
            ("darwin", 10.1, 5, 2),
            ("darwin", 1800.0, 5, 2),
        )
        for platform, elapsed, credited_seconds, row_count in cases:
            with self.subTest(platform=platform, elapsed=elapsed):
                self._assert_stored_sampling_interval(
                    platform, elapsed, credited_seconds, row_count, passive=False
                )

    def test_daemon_tick_does_not_bridge_passive_audio_across_sampling_gap(self) -> None:
        for platform in ("win32", "darwin"):
            with self.subTest(platform=platform):
                self._assert_stored_sampling_interval(platform, 13.0, 5, 2, passive=True)

    def _assert_stored_sampling_interval(
        self, platform: str, elapsed: float, credited_seconds: int, row_count: int, *, passive: bool
    ) -> None:
        started = datetime(2026, 4, 6, 9, 0, tzinfo=timezone.utc)
        snapshots = [
            Snapshot(
                observed_at=(started + timedelta(seconds=offset)).isoformat(),
                app_name="Synthetic timing app",
                bundle_id="synthetic.timing.app",
                window_title="Owned fixture",
                source="unknown",
                frontmost_capture_source="win32-foreground",
            )
            for offset in (0.0, elapsed)
        ]
        with temp_dir_closing_databases() as tmp:
            database = TrackerDatabase(Path(tmp) / "tracker.sqlite3", perform_maintenance=False)
            with patch.object(tracker_main.sys, "platform", platform), patch.object(
                tracker_main, "current_power_state",
                return_value=PowerStateSample(started, True, "owned fixture"),
            ), patch.object(tracker_main, "seconds_since_last_input", return_value=0.0), patch.object(
                tracker_main, "engagement_decision_for_tick",
                return_value=SimpleNamespace(should_capture=True, is_passive=passive),
            ), patch.object(tracker_main, "_apply_developer_diagnostics_env"), patch.object(
                tracker_main, "current_snapshot", side_effect=snapshots,
            ), patch.object(
                tracker_main, "_mac_capture_continuity_tick", return_value=None,
            ), patch.object(tracker_main.time, "monotonic", side_effect=(100.0,) * 3 + (100.0 + elapsed,) * 3), patch("urllib.request.urlopen"), patch.object(tracker_main, "backfill_browser_history_context"), patch.object(
                tracker_main, "SAMPLE_SECONDS", 5,
            ):
                previous_tick = tracker_main._daemon_tick(database, None)
                self.assertEqual(tracker_main._daemon_tick(database, previous_tick), 100.0 + elapsed)
            rows = database.connect().execute(
                "SELECT started_at, ended_at, duration_seconds, engagement_evidence "
                "FROM activity_segments ORDER BY id"
            ).fetchall()
            self.assertEqual(len(rows), row_count)
            self.assertEqual(sum(row["duration_seconds"] for row in rows), 5 + credited_seconds)
            if row_count == 2:
                self.assertEqual(rows[0]["ended_at"], snapshots[0].observed_at)
                self.assertEqual(rows[1]["started_at"], snapshots[1].observed_at)
                self.assertEqual(rows[1]["duration_seconds"], credited_seconds)
            expected_evidence = "foreground-audio" if passive else None
            self.assertTrue(all(row["engagement_evidence"] == expected_evidence for row in rows))

    def test_daemon_tick_records_a_verified_app_named_unavailable(self) -> None:
        mock_db = MagicMock()
        power_state = PowerStateSample(
            observed_at=datetime(2026, 4, 6, 9, 0, tzinfo=timezone.utc),
            should_capture=True,
            reason="ok",
        )
        snapshot = Snapshot(
            observed_at="2026-04-06T09:00:00+00:00",
            app_name="Unavailable",
            bundle_id=None,
            window_title=None,
            source="win32-foreground-untitled",
            frontmost_capture_source="win32-foreground",
        )
        with patch.object(tracker_main, "current_power_state", return_value=power_state), patch.object(
            tracker_main, "seconds_since_last_input", return_value=0.0
        ), patch.object(tracker_main, "_apply_developer_diagnostics_env"), patch.object(
            tracker_main, "current_snapshot", return_value=snapshot
        ), patch("urllib.request.urlopen"), patch.object(
            tracker_main, "backfill_browser_history_context"
        ):
            self.assertIsNotNone(tracker_main._daemon_tick(mock_db, None))

        mock_db.record_snapshot.assert_called_once()
        self.assertIs(mock_db.record_snapshot.call_args.args[0], snapshot)

    def test_windows_foreground_race_is_not_saved_to_timeline(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"
            db = TrackerDatabase(tracker_main.DB_PATH)
            failed = build_windows_snapshot(
                None,
                None,
                observed_at="2026-04-06T09:00:00+00:00",
                capture_error="Foreground window changed during browser capture (title).",
            )
            recovered = Snapshot(
                observed_at="2026-04-06T09:00:05+00:00",
                app_name="Firefox",
                bundle_id="c:\\apps\\firefox.exe",
                window_title="Browser",
                source="win32-foreground",
                frontmost_capture_source="win32-foreground",
            )
            power_state = PowerStateSample(
                observed_at=datetime(2026, 4, 6, 9, 0, tzinfo=timezone.utc),
                should_capture=True,
                reason="ok",
            )
            with patch.object(tracker_main, "current_power_state", return_value=power_state), patch.object(
                tracker_main, "seconds_since_last_input", return_value=0.0
            ), patch.object(tracker_main, "_apply_developer_diagnostics_env"), patch.object(
                tracker_main, "current_snapshot", side_effect=[failed, recovered]
            ), patch("urllib.request.urlopen"), patch.object(
                tracker_main, "backfill_browser_history_context"
            ):
                self.assertIsNone(tracker_main._daemon_tick(db, None))
                self.assertEqual(db.fetch_timeline("2026-04-06"), [])
                self.assertIsNotNone(tracker_main._daemon_tick(db, None))

            timeline = db.fetch_timeline("2026-04-06")
            self.assertEqual(len(timeline), 1)
            self.assertEqual(timeline[0]["appName"], "Firefox")

    def test_slow_windows_url_records_app_time_and_never_enriches_prior_intervals(self) -> None:
        release = threading.Event()
        requests = []

        def read_url(hwnd, app):
            requests.append((hwnd, app))
            if len(requests) == 1:
                self.assertTrue(release.wait(timeout=3.0))
                return WindowsBrowserUiaResult("https://example.test/late-old-page", None)
            return WindowsBrowserUiaResult("https://example.test/fresh-page", None)

        worker = _UrlWorker(read_url)
        try:
            with temp_dir_closing_databases() as tmp:
                path = Path(tmp) / "tracker.sqlite3"
                db = TrackerDatabase(path)
                captured_at = datetime(2026, 4, 6, 9, 0, tzinfo=timezone.utc)
                window = windows_workspace.ForegroundWindow(hwnd=101, pid=202, title="Same title - Opera")
                identity = windows_workspace.ProcessIdentity(r"C:\Browser\opera.exe", "Opera", None)
                observations = [(captured_at + timedelta(seconds=5 * index)).isoformat() for index in range(3)]
                with (
                    patch.object(tracker_main, "DB_PATH", path),
                    patch.object(tracker_storage, "CAPTURE_PLATFORM", "windows"),
                    patch.object(tracker_main, "current_power_state", return_value=PowerStateSample(
                        observed_at=captured_at, should_capture=True, reason="fixture-active",
                    )),
                    patch.object(tracker_main, "seconds_since_last_input", return_value=0.0),
                    patch.object(tracker_main, "current_snapshot", side_effect=lambda **_: windows_workspace.current_snapshot()),
                    patch.object(windows_workspace, "is_windows", return_value=True),
                    patch.object(windows_workspace, "process_session_id", return_value=1),
                    patch.object(windows_workspace, "read_foreground_window", return_value=window),
                    patch.object(windows_workspace, "resolve_identity", return_value=(identity, None)),
                    patch.object(windows_workspace, "utc_now_iso", side_effect=observations),
                    patch.object(windows_workspace, "read_browser_url_with_budget", side_effect=worker.read),
                ):
                    began = time.monotonic()
                    tick = tracker_main._daemon_tick(db, None)
                    self.assertIsNotNone(tick)
                    self.assertLess(time.monotonic() - began, 0.75)
                    with db.connect() as conn:
                        app_only = dict(conn.execute("SELECT * FROM activity_segments").fetchone())
                    self.assertEqual(app_only["app_name"], "Opera")
                    self.assertEqual(app_only["duration_seconds"], tracker_main.SAMPLE_SECONDS)
                    self.assertIsNone(app_only["site_url"])
                    raw = json.loads(app_only["raw_context_json"])
                    self.assertIn("time budget", raw["browser_automation_error"])

                    # The same HWND/title while its first request is still in
                    # flight records more app time, without queuing another URL.
                    tick = tracker_main._daemon_tick(db, tick)
                    self.assertIsNotNone(tick)
                    self.assertEqual(requests, [(101, "Opera")])
                    with db.connect() as conn:
                        before_release = dict(conn.execute("SELECT * FROM activity_segments").fetchone())
                    self.assertEqual(before_release["duration_seconds"], tracker_main.SAMPLE_SECONDS * 2)
                    self.assertIsNone(before_release["site_url"])

                    release.set()
                    with worker._condition:
                        self.assertTrue(worker._condition.wait_for(lambda: worker._active is None, timeout=1.0))
                    with db.connect() as conn:
                        after_release = dict(conn.execute("SELECT * FROM activity_segments").fetchone())
                    self.assertEqual(after_release, before_release)
                    self.assertIsNotNone(tracker_main._daemon_tick(db, tick))

                with db.connect() as conn:
                    rows = [dict(row) for row in conn.execute("SELECT * FROM activity_segments ORDER BY id")]
                self.assertEqual(len(rows), 2)
                self.assertEqual(rows[0], before_release)
                self.assertEqual(rows[1]["site_url"], "https://example.test/fresh-page")
                self.assertEqual(rows[1]["site_source"], "windows-uia-document")
                self.assertEqual(rows[1]["duration_seconds"], tracker_main.SAMPLE_SECONDS)
                self.assertEqual(rows[1]["started_at"], observations[2])
                self.assertEqual(requests, [(101, "Opera"), (101, "Opera")])
        finally:
            release.set()
            worker.close()
            if worker._thread is not None:
                worker._thread.join(timeout=1.0)
                self.assertFalse(worker._thread.is_alive())

    @patch("app.main.sys.platform", "darwin")
    def test_daemon_survives_tick_exception_and_keeps_sampling(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"
            mock_db = MagicMock()
            snapshot = Snapshot(
                observed_at="2026-04-06T09:00:05+00:00",
                app_name="cmux",
                bundle_id="dev.cmux",
                window_title="workspace",
                source="accessibility",
            )
            power_state = PowerStateSample(
                observed_at=datetime(2026, 4, 6, 9, 0, tzinfo=timezone.utc),
                should_capture=True,
                reason="ok",
            )
            with patch.object(tracker_main, "database", return_value=mock_db), patch.object(
                tracker_main, "current_power_state", return_value=power_state
            ), patch.object(tracker_main, "seconds_since_last_input", return_value=0.0), patch.object(
                tracker_main, "_apply_developer_diagnostics_env"
            ), patch.object(
                tracker_main,
                "current_snapshot",
                side_effect=[RuntimeError("apple event failed"), snapshot],
            ), patch("urllib.request.urlopen"), patch.object(
                tracker_main, "backfill_browser_history_context"
            ), patch.object(
                tracker_main.sys, "stderr", MagicMock()
            ), patch.object(
                tracker_main.time, "sleep", side_effect=[None, KeyboardInterrupt]
            ):
                with self.assertRaises(KeyboardInterrupt):
                    tracker_main.daemon()

        # The first tick raised, the daemon kept looping, and the second tick recorded.
        mock_db.record_snapshot.assert_called_once()
        self.assertIs(mock_db.record_snapshot.call_args.args[0], snapshot)
        mock_db.set_meta.assert_any_call("tracker_mode", "tracking")

    @patch("app.main.sys.platform", "darwin")
    def test_daemon_resets_capture_tick_after_failed_tick(self) -> None:
        with temp_dir_closing_databases() as tmp:
            tracker_main.DB_PATH = Path(tmp) / "tracker.sqlite3"
            mock_db = MagicMock()
            snapshot = Snapshot(
                observed_at="2026-04-06T09:00:05+00:00",
                app_name="cmux",
                bundle_id="dev.cmux",
                window_title="workspace",
                source="accessibility",
            )
            power_state = PowerStateSample(
                observed_at=datetime(2026, 4, 6, 9, 0, tzinfo=timezone.utc),
                should_capture=True,
                reason="ok",
            )
            with patch.object(tracker_main, "database", return_value=mock_db), patch.object(
                tracker_main, "current_power_state", return_value=power_state
            ), patch.object(tracker_main, "seconds_since_last_input", return_value=0.0), patch.object(
                tracker_main, "_apply_developer_diagnostics_env"
            ), patch.object(
                tracker_main,
                "current_snapshot",
                side_effect=[snapshot, RuntimeError("database is locked"), snapshot],
            ), patch.object(
                tracker_main.time, "monotonic", side_effect=[100.0, 190.0]
            ), patch("urllib.request.urlopen"), patch.object(
                tracker_main, "backfill_browser_history_context"
            ), patch.object(
                tracker_main.sys, "stderr", MagicMock()
            ), patch.object(
                tracker_main.time, "sleep", side_effect=[None, None, KeyboardInterrupt]
            ):
                with self.assertRaises(KeyboardInterrupt):
                    tracker_main.daemon()

        # A failed tick is a capture gap: the capture after the failure must use
        # the default sample length instead of the 90s elapsed since the last
        # successful capture.
        self.assertEqual(mock_db.record_snapshot.call_count, 2)
        self.assertEqual(
            mock_db.record_snapshot.call_args_list[1].args[1],
            tracker_main.SAMPLE_SECONDS,
        )

    def test_daemon_tick_skips_capture_after_owner_exit(self) -> None:
        mock_db = MagicMock()
        with patch.object(tracker_main, "current_power_state") as power, patch.object(
            tracker_main, "current_snapshot"
        ) as snapshot:
            self.assertIsNone(tracker_main._daemon_tick(mock_db, 42.0, capture_allowed=lambda: False))
        power.assert_not_called()
        snapshot.assert_not_called()
        mock_db.record_snapshot.assert_not_called()
        mock_db.set_meta.assert_not_called()

    def test_daemon_tick_discards_snapshot_if_owner_exits_during_foreground_read(self) -> None:
        mock_db = MagicMock()
        capture_allowed = MagicMock(side_effect=[True, True, False])
        with patch.object(tracker_main, "handle_power_state_sample", return_value=False), patch.object(
            tracker_main, "current_power_state"
        ), patch.object(tracker_main, "seconds_since_last_input", return_value=0.0), patch.object(
            tracker_main, "engagement_decision_for_tick", return_value=MagicMock(should_capture=True)
        ), patch.object(tracker_main, "_apply_developer_diagnostics_env"), patch.object(
            tracker_main, "current_snapshot"
        ) as snapshot, patch.object(tracker_main, "backfill_browser_history_context") as backfill:
            self.assertIsNone(tracker_main._daemon_tick(mock_db, 42.0, capture_allowed=capture_allowed))
        snapshot.assert_called_once_with(include_system_transient=False)
        mock_db.record_snapshot.assert_not_called()
        mock_db.set_meta.assert_not_called()
        backfill.assert_not_called()

    def test_daemon_tick_records_snapshot_and_returns_capture_tick(self) -> None:
        mock_db = MagicMock()
        snapshot = Snapshot(
            observed_at="2026-04-06T09:00:05+00:00",
            app_name="cmux",
            bundle_id="dev.cmux",
            window_title="workspace",
            source="accessibility",
        )
        power_state = PowerStateSample(
            observed_at=datetime(2026, 4, 6, 9, 0, tzinfo=timezone.utc),
            should_capture=True,
            reason="ok",
        )
        with patch.object(tracker_main, "current_power_state", return_value=power_state), patch.object(
            tracker_main, "seconds_since_last_input", return_value=0.0
        ), patch.object(tracker_main, "_apply_developer_diagnostics_env"), patch.object(
            tracker_main, "current_snapshot", return_value=snapshot
        ), patch.object(
            tracker_main.time, "monotonic", return_value=42.0
        ), patch("urllib.request.urlopen"), patch.object(
            tracker_main, "backfill_browser_history_context"
        ):
            next_tick = tracker_main._daemon_tick(mock_db, None)

        self.assertEqual(next_tick, 42.0)
        mock_db.record_snapshot.assert_called_once()
        mock_db.set_meta.assert_any_call("last_event_at", snapshot.observed_at)

    def test_daemon_tick_records_supported_passive_segment_with_bounded_merge_gap(self) -> None:
        mock_db = MagicMock()
        mock_db.latest_local_engagement_evidence.return_value = None
        snapshot = Snapshot(
            observed_at="2026-04-06T09:05:00+00:00",
            app_name="Google Chrome",
            bundle_id="com.google.Chrome",
            window_title="Audio review",
            source="accessibility",
        )
        power_state = PowerStateSample(
            observed_at=datetime(2026, 4, 6, 9, 5, tzinfo=timezone.utc),
            should_capture=True,
            reason="ok",
        )
        audio_sample = ForegroundAudioSample(True, True, "active_output_owned_by_frontmost")
        with patch.object(tracker_main, "current_power_state", return_value=power_state), patch.object(
            tracker_main, "seconds_since_last_input", return_value=300.0
        ), patch.object(
            tracker_main, "current_foreground_audio_sample", return_value=audio_sample
        ), patch.object(
            tracker_main, "_apply_developer_diagnostics_env"
        ), patch.object(
            tracker_main, "current_snapshot", return_value=snapshot
        ), patch.object(
            tracker_main.time, "monotonic", return_value=42.0
        ), patch("urllib.request.urlopen"), patch.object(
            tracker_main, "backfill_browser_history_context"
        ):
            next_tick = tracker_main._daemon_tick(mock_db, 37.0)

        self.assertEqual(next_tick, 42.0)
        self.assertEqual(snapshot.engagement_evidence, "foreground-audio")
        mock_db.record_snapshot.assert_called_once_with(
            snapshot,
            tracker_main.SAMPLE_SECONDS,
            max_merge_gap_seconds=tracker_main.PASSIVE_AUDIO_GAP_GRACE_SECONDS,
        )
        # The existing sub-three-minute idle grace remains interactive. The
        # passive evidence begins at this observed sample and is never applied
        # retroactively to an interval where the audio probe did not run.
        mock_db.trim_latest_segment.assert_not_called()
        mock_db.set_meta.assert_any_call("tracker_mode", "tracking")

    def test_daemon_tick_does_not_bridge_passive_capture_after_a_gap(self) -> None:
        mock_db = MagicMock()
        mock_db.latest_local_engagement_evidence.return_value = "foreground-audio"
        snapshot = Snapshot(
            observed_at="2026-04-06T09:05:30+00:00",
            app_name="Google Chrome",
            bundle_id="com.google.Chrome",
            window_title="Audio review",
            source="accessibility",
        )
        power_state = PowerStateSample(
            observed_at=datetime(2026, 4, 6, 9, 5, 30, tzinfo=timezone.utc),
            should_capture=True,
            reason="ok",
        )
        audio_sample = ForegroundAudioSample(True, True, "active_output_owned_by_frontmost")
        with patch.object(tracker_main, "current_power_state", return_value=power_state), patch.object(
            tracker_main, "seconds_since_last_input", return_value=330.0
        ), patch.object(
            tracker_main, "current_foreground_audio_sample", return_value=audio_sample
        ), patch.object(tracker_main, "_apply_developer_diagnostics_env"), patch.object(
            tracker_main, "current_snapshot", return_value=snapshot
        ), patch.object(tracker_main.time, "monotonic", return_value=50.0), patch("urllib.request.urlopen"), patch.object(tracker_main, "backfill_browser_history_context"):
            tracker_main._daemon_tick(mock_db, None)

        mock_db.record_snapshot.assert_called_once_with(
            snapshot,
            tracker_main.SAMPLE_SECONDS,
            max_merge_gap_seconds=0,
        )

    def test_serve_processes_requests_echoes_id_and_survives_errors(self) -> None:
        import io
        import json

        requests = "\n".join(
            [
                json.dumps({"id": 1, "command": "ping", "payload": {"value": 7}}),
                "",  # blank line should be skipped, not break the loop
                json.dumps({"id": 2, "command": "does_not_exist", "payload": {}}),
                json.dumps({"command": "ping", "payload": {}}),  # no id -> no id echoed
            ]
        )
        stub_commands = {"ping": lambda payload: tracker_main.response(True, payload)}
        out = io.StringIO()
        with patch.object(tracker_main, "COMMANDS", stub_commands), patch.object(
            tracker_main.sys, "stdin", io.StringIO(requests)
        ), patch.object(tracker_main.sys, "stdout", out):
            tracker_main.serve()

        lines = [line for line in out.getvalue().splitlines() if line]
        self.assertEqual(len(lines), 3)

        first = json.loads(lines[0])
        self.assertTrue(first["ok"])
        self.assertEqual(first["data"], {"value": 7})
        self.assertEqual(first["id"], 1)

        # An unknown command returns an error envelope but does NOT kill the loop.
        second = json.loads(lines[1])
        self.assertFalse(second["ok"])
        self.assertEqual(second["id"], 2)
        self.assertIsNotNone(second["error"])

        # A request without an id gets no id field echoed back.
        third = json.loads(lines[2])
        self.assertTrue(third["ok"])
        self.assertNotIn("id", third)

    def test_serve_dashboard_history_compacts_json_without_changing_rows(self) -> None:
        data = {
            "rows": [{"id": "1", "appName": "기록 📅", "siteTitle": "한 줄\n다음 줄"}, "2"],
            "token": "snapshot",
            "revision": 34,
        }
        request = {"id": 7, "command": "get_dashboard_week_timeline", "payload": {}}
        out = io.StringIO()
        commands = {"get_dashboard_week_timeline": lambda _: tracker_main.response(True, data)}
        with patch.object(tracker_main, "COMMANDS", commands), patch.object(
            tracker_main.sys, "stdin", io.StringIO(json.dumps(request))
        ), patch.object(tracker_main.sys, "stdout", out):
            tracker_main.serve()

        encoded = out.getvalue()
        expected = {**tracker_main.response(True, data), "id": 7}
        self.assertEqual(json.loads(encoded), expected)
        self.assertTrue(encoded.isascii())
        self.assertEqual(encoded.count("\n"), 1)
        self.assertLess(len(encoded), len(json.dumps(expected) + "\n"))

    def test_serve_reads_utf8_requests_when_the_platform_code_page_is_not_utf8(self) -> None:
        import io
        import json

        payload = {"name": "카카오톡", "reason": "회의록 정리 — 업무"}
        request = json.dumps({"id": 1, "command": "echo", "payload": payload}, ensure_ascii=False)
        # Windows opens a piped stdin with the ANSI code page: cp949 on Korean Windows.
        stdin = io.TextIOWrapper(io.BytesIO(f"{request}\n".encode("utf-8")), encoding="cp949")
        stub_commands = {"echo": lambda received: tracker_main.response(True, received)}
        out = io.StringIO()
        with patch.object(tracker_main, "COMMANDS", stub_commands), patch.object(
            tracker_main.sys, "stdin", stdin
        ), patch.object(tracker_main.sys, "stdout", out):
            tracker_main.serve()

        envelope = json.loads(out.getvalue())
        self.assertTrue(envelope["ok"])
        self.assertEqual(envelope["data"], payload)

    def test_serve_answers_an_unserializable_response_and_keeps_serving(self) -> None:
        import io
        import json

        requests = "\n".join(
            json.dumps({"id": index, "command": command, "payload": {}})
            for index, command in ((1, "huge"), (2, "ping"))
        )
        real_dumps = json.dumps

        def dumps(value, *args, **kwargs):
            if isinstance(value, dict) and value.get("data") == ["row"] * 3:
                raise MemoryError()
            return real_dumps(value, *args, **kwargs)

        stub_commands = {
            "huge": lambda payload: tracker_main.response(True, ["row"] * 3),
            "ping": lambda payload: tracker_main.response(True, {"value": 7}),
        }
        out = io.StringIO()
        with patch.object(tracker_main, "COMMANDS", stub_commands), patch.object(
            tracker_main.sys, "stdin", io.StringIO(requests)
        ), patch.object(tracker_main.sys, "stdout", out), patch.object(
            tracker_main.json, "dumps", side_effect=dumps
        ), patch.object(tracker_main, "capture_tracker_exception") as capture:
            tracker_main.serve()

        envelopes = [json.loads(line) for line in out.getvalue().splitlines() if line]
        self.assertEqual([envelope["id"] for envelope in envelopes], [1, 2])
        self.assertEqual(envelopes[0], {"ok": False, "data": None, "error": "tracker_response_unavailable", "id": 1})
        self.assertEqual(envelopes[1]["data"], {"value": 7})
        error, context = capture.call_args.args
        self.assertIsInstance(error, MemoryError)
        self.assertEqual(
            context,
            {"phase": "serve_response", "command": "huge", "response_data_type": "list", "response_items": 3},
        )

    def test_serve_releases_failed_response_before_reporting(self) -> None:
        import io
        import json
        import weakref

        class Payload(list):
            pass

        refs = []

        def bad_response(payload):
            data = Payload([object()])  # Real encoder TypeError, no mocked traceback.
            refs.append(weakref.ref(data))
            return tracker_main.response(True, data)

        def capture(error, context):
            self.assertIsNone(refs[0]())
            self.assertIsInstance(error, TypeError)
            self.assertEqual(context["response_items"], 1)

        out = io.StringIO()
        with patch.object(tracker_main, "COMMANDS", {"bad": bad_response}), patch.object(
            tracker_main.sys, "stdin", io.StringIO('{"id": 1, "command": "bad"}')
        ), patch.object(tracker_main.sys, "stdout", out), patch.object(
            tracker_main, "capture_tracker_exception", side_effect=capture
        ):
            tracker_main.serve()
        self.assertEqual(json.loads(out.getvalue())["error"], "tracker_response_unavailable")

    def test_serve_releases_written_response_before_reading_next_request(self) -> None:
        import io
        import json
        import weakref

        class TrackedResponse(str):
            pass

        refs = []
        original_encode = tracker_main._encode_response

        def encode(envelope, **kwargs):
            serialized = TrackedResponse(original_encode(envelope, **kwargs))
            refs.append(weakref.ref(serialized))
            return serialized

        out = io.StringIO()

        def requests():
            for request_id in (1, 2):
                yield json.dumps({"id": request_id, "command": "echo", "payload": {"value": request_id}})
                self.assertEqual(len(refs), request_id)
                self.assertEqual(len(out.getvalue().splitlines()), request_id)
                self.assertIsNone(refs[-1]())

        commands = {"echo": lambda payload: tracker_main.response(True, payload)}
        with patch.object(tracker_main, "COMMANDS", commands), patch.object(
            tracker_main, "_encode_response", new=encode
        ), patch.object(tracker_main.sys, "stdin", requests()), patch.object(tracker_main.sys, "stdout", out):
            tracker_main.serve()

        self.assertEqual([json.loads(line) for line in out.getvalue().splitlines()], [
            {"id": n, "ok": True, "data": {"value": n}, "error": None} for n in (1, 2)
        ])

    def test_serve_serialization_failure_keeps_private_deletions_private(self) -> None:
        import io
        import json

        out = io.StringIO()
        request = {"id": 9, "command": "delete_activity_segments", "screenContextDeletionEffects": True}
        with patch.object(tracker_main, "_dispatch", return_value=tracker_main.response(True, object())) as dispatch, patch.object(
            tracker_main.sys, "stdin", io.StringIO(json.dumps(request))
        ), patch.object(tracker_main.sys, "stdout", out), patch.object(
            tracker_main, "capture_tracker_exception"
        ) as capture:
            tracker_main.serve()
        dispatch.assert_called_once()
        capture.assert_not_called()
        self.assertEqual(json.loads(out.getvalue()), {
            "ok": False, "data": None, "error": "screen_activity_deletion_unavailable", "id": 9,
        })

    def test_serve_survives_a_malformed_byte_in_the_request_stream(self) -> None:
        import io
        import json

        valid = json.dumps({"id": 2, "command": "echo", "payload": {"name": "카카오톡"}}, ensure_ascii=False)
        stream = b'{"id": 1, "command": "echo", "payload": {"name": "\xff"}}\n' + f"{valid}\n".encode("utf-8")
        stdin = io.TextIOWrapper(io.BytesIO(stream), encoding="cp949")
        stub_commands = {"echo": lambda received: tracker_main.response(True, received)}
        out = io.StringIO()
        with patch.object(tracker_main, "COMMANDS", stub_commands), patch.object(
            tracker_main.sys, "stdin", stdin
        ), patch.object(tracker_main.sys, "stdout", out):
            tracker_main.serve()

        envelopes = [json.loads(line) for line in out.getvalue().splitlines() if line]
        self.assertEqual([envelope["id"] for envelope in envelopes], [1, 2])
        self.assertEqual(envelopes[1]["data"], {"name": "카카오톡"})


    def test_owned_windows_daemon_waits_for_either_stop_or_owner_and_guards_late_capture(self) -> None:
        owner = MagicMock()
        owner.is_alive.return_value = True
        owner_context = MagicMock()
        owner_context.__enter__.return_value = owner
        stop_event = MagicMock()
        stop_event.requested.return_value = False
        stop_event.wait.return_value = True
        lock_file = MagicMock()

        def tick(_db, _last_tick, *, capture_allowed):
            self.assertTrue(capture_allowed())
            owner.is_alive.return_value = False
            self.assertFalse(capture_allowed())
            owner.is_alive.return_value = True
            stop_event.requested.return_value = True
            self.assertFalse(capture_allowed())
            stop_event.requested.return_value = False
            return 1.0

        with patch.object(tracker_main.sys, "platform", "win32"), patch.object(
            process_liveness, "tracker_app_owner", return_value=owner_context
        ), patch.dict(sys.modules, {
            "app.windows_daemon_shutdown": SimpleNamespace(WindowsDaemonStopEvent=lambda _db: stop_event)
        }), patch.object(tracker_main, "_acquire_tracker_daemon_lock", return_value=lock_file), patch.object(
            tracker_main, "_release_tracker_daemon_lock"
        ) as release_lock, patch.object(tracker_main, "_write_tracker_pid"), patch.object(
            tracker_main, "_remove_pid_record_if_owned"
        ) as remove_pid, patch.object(tracker_main, "database", return_value=MagicMock()), patch.object(
            tracker_main, "_maybe_create_periodic_backup", return_value=0.0
        ), patch.object(tracker_main, "_maybe_ingest_dev_signals", return_value=0.0), patch.object(
            tracker_main, "_daemon_tick", side_effect=tick
        ) as run_tick, patch.object(tracker_main, "_close_loaded_windows_capture") as close_capture:
            tracker_main.daemon()

        run_tick.assert_called_once()
        stop_event.wait.assert_called_once_with(tracker_main.SAMPLE_SECONDS, owner=owner)
        owner.wait_until_exit.assert_not_called()
        stop_event.close.assert_called_once()
        close_capture.assert_called_once()
        remove_pid.assert_called_once_with(os.getpid())
        release_lock.assert_called_once_with(lock_file)
        owner_context.__exit__.assert_called_once()



class ServeResponsePipeTests(unittest.TestCase):
    def _response_failure(self, error, *, platform="win32", pipe=True, flush=False, quiet=True):
        class FailingOutput(io.StringIO):
            def fileno(self):
                return 123

            def write(self, text):
                if not flush:
                    raise error
                return super().write(text)

            def flush(self):
                raise error

        requests = "".join(json.dumps({"id": n, "command": "mutate"}) + "\n" for n in (1, 2))
        handled = []

        def mutate(payload):
            handled.append(payload)
            return tracker_main.response(True)

        with patch.object(tracker_main, "COMMANDS", {"mutate": mutate}), patch.object(
            tracker_main.sys, "stdin", io.StringIO(requests)
        ), patch.object(tracker_main.sys, "stdout", FailingOutput()), patch.object(
            tracker_main.sys, "platform", platform
        ), patch.object(tracker_main.os, "fstat", return_value=SimpleNamespace(
            st_mode=stat.S_IFIFO if pipe else stat.S_IFREG
        )), patch.object(tracker_main, "_detach_closed_stdout") as detach, patch.object(
            tracker_main, "capture_tracker_exception"
        ) as capture:
            if quiet:
                tracker_main.serve()
                detach.assert_called_once_with()
            else:
                with self.assertRaises(OSError) as raised:
                    tracker_main.serve()
                self.assertIs(raised.exception, error)
                detach.assert_not_called()
        self.assertEqual(len(handled), 1)
        capture.assert_not_called()

    def test_disconnected_response_stops_before_another_mutation(self):
        for platform, error in (
            ("darwin", BrokenPipeError(32, "Broken pipe")),
            ("win32", OSError(22, "Invalid argument")),
        ):
            for flush in (False, True):
                with self.subTest(platform=platform, flush=flush):
                    self._response_failure(error, platform=platform, flush=flush)

    def test_unrelated_response_errors_still_escape(self):
        for platform, pipe, error in (
            ("darwin", True, OSError(22, "Invalid argument")),
            ("win32", False, OSError(22, "Invalid argument")),
            ("win32", True, OSError(5, "I/O error")),
        ):
            with self.subTest(platform=platform, pipe=pipe, errno=error.errno):
                self._response_failure(error, platform=platform, pipe=pipe, quiet=False)

    def test_windows_invalid_argument_without_a_usable_descriptor_is_not_suppressed(self):
        with patch.object(tracker_main.sys, "platform", "win32"), patch.object(
            tracker_main.sys, "stdout", io.StringIO()
        ):
            self.assertFalse(tracker_main._is_closed_serve_pipe(OSError(22, "Invalid argument")))

    def test_request_invalid_argument_is_reported_and_the_next_request_runs(self):
        error = OSError(22, "Invalid argument")
        commands = {"fail": MagicMock(side_effect=error), "ping": lambda _: tracker_main.response(True)}
        requests = "".join(json.dumps({"id": n, "command": command}) + "\n"
                           for n, command in ((1, "fail"), (2, "ping")))
        output = io.StringIO()
        with patch.object(tracker_main, "COMMANDS", commands), patch.object(
            tracker_main.sys, "stdin", io.StringIO(requests)
        ), patch.object(tracker_main.sys, "stdout", output), patch.object(
            tracker_main.sys, "platform", "win32"
        ), patch.object(tracker_main, "capture_tracker_exception") as capture, patch.object(
            tracker_main, "_detach_closed_stdout"
        ) as detach:
            tracker_main.serve()
        envelopes = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([(item["id"], item["ok"]) for item in envelopes], [(1, False), (2, True)])
        capture.assert_called_once_with(error, {"phase": "serve", "command": "fail"})
        detach.assert_not_called()

    def test_serialization_and_input_errors_are_outside_disconnect_handling(self):
        error = OSError(22, "Invalid argument")
        with patch.object(tracker_main, "COMMANDS", {"ping": lambda _: tracker_main.response(True)}), patch.object(
            tracker_main.sys, "stdin", io.StringIO('{"command":"ping"}\n')
        ), patch.object(tracker_main.sys, "stdout", io.StringIO()), patch.object(
            tracker_main.sys, "platform", "win32"
        ), patch.object(tracker_main.json, "dumps", side_effect=error), patch.object(
            tracker_main, "_detach_closed_stdout"
        ) as detach:
            with self.assertRaises(OSError) as raised:
                tracker_main.serve()
            self.assertIs(raised.exception, error)
            detach.assert_not_called()

        class FailedInput:
            def __iter__(self):
                raise error

        with patch.object(tracker_main.sys, "stdin", FailedInput()), patch.object(
            tracker_main, "_detach_closed_stdout"
        ) as detach:
            with self.assertRaises(OSError) as raised:
                tracker_main.serve()
            self.assertIs(raised.exception, error)
            detach.assert_not_called()

    def test_detach_closes_the_temporary_descriptor_even_when_duplication_fails(self):
        for failure in (None, OSError(9, "Bad file descriptor")):
            with self.subTest(failure=failure), patch.object(tracker_main.sys, "stdout") as output, patch.object(
                tracker_main.os, "open", return_value=456
            ) as open_null, patch.object(tracker_main.os, "dup2", side_effect=failure) as duplicate, patch.object(
                tracker_main.os, "close"
            ) as close:
                output.fileno.return_value = 123
                tracker_main._detach_closed_stdout()
                open_null.assert_called_once_with(os.devnull, os.O_WRONLY)
                duplicate.assert_called_once_with(456, 123)
                close.assert_called_once_with(456)

    def test_real_closed_response_pipe_exits_zero_without_shutdown_flush_errors(self):
        from queue import Queue

        code = """
import sys
from app import main
calls = []
captures = []
def mutate(payload):
    calls.append(payload)
    return main.response(True, 'x' * int(sys.argv[1]))
main.COMMANDS = {'mutate': mutate}
main.capture_tracker_exception = lambda *args: captures.append(args)
main.serve()
assert len(calls) == 1, calls
assert not captures, captures
"""
        environment = dict(os.environ, PYTHONPATH=str(SERVICE_ROOT))
        for key in ("SENTRY_DSN", "DRIFTY_TRACKER_SENTRY_DSN"):
            environment.pop(key, None)
        requests = b'{"id":1,"command":"mutate"}\n{"id":2,"command":"mutate"}\n'
        for size, close_during_write in ((0, False), (131072, False), (8388608, True)):
            with self.subTest(size=size, close_during_write=close_during_write):
                process = subprocess.Popen([sys.executable, "-c", code, str(size)],
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, env=environment)
                reader = None
                try:
                    if close_during_write:
                        # Read a prefix of the response before disconnecting.
                        # The rest cannot fit in the pipe, so the child is still
                        # writing when the host closes its end.
                        process.stdin.write(requests)
                        process.stdin.close()
                        process.stdin = None
                        prefixes = Queue()
                        reader = threading.Thread(
                            target=lambda: prefixes.put(process.stdout.read(64)), daemon=True
                        )
                        reader.start()
                        prefix = prefixes.get(timeout=10)
                        self.assertEqual(len(prefix), 64)
                        self.assertTrue(prefix.startswith(b'{"ok": true,'))
                    process.stdout.close()
                    process.stdout = None
                    _, stderr = process.communicate(None if close_during_write else requests, timeout=20)
                    self.assertEqual(process.returncode, 0, stderr.decode(errors="replace"))
                    self.assertEqual(stderr, b"")
                finally:
                    if process.poll() is None:
                        process.kill()
                    if reader is not None:
                        reader.join(timeout=5)
                    process.communicate(timeout=5)


class RequestResponsePipeTests(unittest.TestCase):
    def test_command_errors_still_return_an_error_envelope_and_are_reported(self):
        error = BrokenPipeError(32, "handler failure")
        output = io.StringIO()
        with patch.object(tracker_main, "COMMANDS", {"fail": MagicMock(side_effect=error)}), patch.object(
            tracker_main.sys, "stdout", output
        ), patch.object(tracker_main, "capture_tracker_exception") as capture, patch.object(
            tracker_main, "_detach_closed_stdout"
        ) as detach:
            tracker_main.handle_request('{"command":"fail"}')
        self.assertFalse(json.loads(output.getvalue())["ok"])
        capture.assert_called_once_with(error, {"phase": "request", "command": "fail"})
        detach.assert_not_called()

    def test_response_io_errors_are_not_reported_as_command_failures(self):
        for platform, pipe, error, disconnected in (
            ("darwin", True, BrokenPipeError(32, "closed pipe"), True),
            ("win32", True, OSError(22, "closed pipe"), True),
            ("darwin", True, OSError(22, "unrelated error"), False),
            ("win32", False, OSError(22, "regular file error"), False),
            ("win32", True, OSError(5, "I/O error"), False),
        ):
            with self.subTest(platform=platform, pipe=pipe, errno=error.errno):
                output = MagicMock()
                output.write.side_effect = error
                output.fileno.return_value = 123
                command = MagicMock(return_value=tracker_main.response(True))
                with patch.object(tracker_main, "COMMANDS", {"mutate": command}), patch.object(
                    tracker_main.sys, "stdout", output
                ), patch.object(tracker_main.sys, "platform", platform), patch.object(
                    tracker_main.os, "fstat", return_value=SimpleNamespace(st_mode=stat.S_IFIFO if pipe else stat.S_IFREG)
                ), patch.object(tracker_main, "capture_tracker_exception") as capture, patch.object(
                    tracker_main, "_detach_closed_stdout"
                ) as detach:
                    if disconnected:
                        tracker_main.handle_request('{"command":"mutate"}')
                        detach.assert_called_once_with()
                    else:
                        with self.assertRaises(OSError) as raised:
                            tracker_main.handle_request('{"command":"mutate"}')
                        self.assertIs(raised.exception, error)
                        detach.assert_not_called()
                command.assert_called_once_with({})
                capture.assert_not_called()

    def test_real_closed_request_pipe_exits_zero_without_replaying_or_reporting_the_command(self):
        code = r'''
import sys
from app import main
calls = []
captures = []
def mutate(payload):
    calls.append(payload)
    return main.response(True, 'x' * int(sys.argv[1]))
main.COMMANDS = {'mutate': mutate}
main.capture_tracker_exception = lambda *args: captures.append(args)
main.handle_request('{"command":"mutate"}')
assert len(calls) == 1, calls
assert not captures, captures
'''
        environment = dict(os.environ, PYTHONPATH=str(SERVICE_ROOT))
        for key in ("SENTRY_DSN", "DRIFTY_TRACKER_SENTRY_DSN"):
            environment.pop(key, None)
        for size in (0, 262144):
            with self.subTest(size=size):
                process = subprocess.Popen([sys.executable, "-c", code, str(size)],
                                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=environment)
                try:
                    process.stdout.close()
                    process.stdout = None
                    _, stderr = process.communicate(timeout=20)
                    self.assertEqual(process.returncode, 0, stderr.decode(errors="replace"))
                    self.assertEqual(stderr, b"")
                finally:
                    if process.poll() is None:
                        process.kill()
                    process.communicate(timeout=5)


class BrowserHistoryBackfillUpgradeTests(unittest.TestCase):
    """Exercise persisted captures through normal reopen and a real daemon tick."""

    captured_at = datetime(2026, 4, 6, 9, 0, tzinfo=timezone.utc)
    window_title = "Upgrade boundary documentation - Google Chrome"
    history_url = "https://docs.example.test/upgrade-boundary"

    def _add_history_visit(self, root: Path, title: str, url: str, observed_at: datetime) -> None:
        history = root / "Default" / "History"
        history.parent.mkdir(parents=True, exist_ok=True)
        visited_at = int((observed_at.timestamp() + 11_644_473_600) * 1_000_000)
        with closing(sqlite3.connect(history)) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS urls(id INTEGER PRIMARY KEY, url TEXT, title TEXT, last_visit_time INTEGER)"
            )
            conn.execute("CREATE TABLE IF NOT EXISTS visits(id INTEGER PRIMARY KEY, url INTEGER, visit_time INTEGER)")
            cursor = conn.execute(
                "INSERT INTO urls(url, title, last_visit_time) VALUES (?, ?, ?)",
                (url, title, visited_at),
            )
            conn.execute("INSERT INTO visits(url, visit_time) VALUES (?, ?)", (cursor.lastrowid, visited_at))
            conn.commit()

    def _windows_browser_snapshot(self, observed_at: datetime) -> Snapshot:
        return build_windows_snapshot(
            windows_workspace.ForegroundWindow(hwnd=101, pid=202, title=self.window_title),
            windows_workspace.ProcessIdentity(
                exe_path=r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                exe_name="Google Chrome",
                aumid=None,
            ),
            observed_at=observed_at.isoformat(),
        )

    def _record_legacy_history_miss(self, db: TrackerDatabase, snapshot: Snapshot, platform: str) -> int:
        # These persisted fields and record_snapshot are unchanged from the
        # pre-guard writer. Resolve an actual readable History title miss;
        # an empty History would instead produce no_readable_database.
        metadata = browser_history.browser_history_metadata(
            snapshot.app_name, snapshot.window_title, snapshot.observed_at
        )
        self.assertEqual(metadata.browser_history_status, "no_match")
        self.assertTrue(metadata.browser_history_database_found)
        self.assertIsNone(metadata.site_url)
        snapshot.browser_name = snapshot.app_name
        snapshot.browser_automation_status = "unavailable"
        snapshot.browser_automation_error = "Fixture foreground Document read failed."
        for field in (
            "browser_history_status", "browser_history_reason", "browser_history_database_found",
            "browser_history_profile_count", "browser_history_candidate_count", "browser_history_error_count",
        ):
            setattr(snapshot, field, getattr(metadata, field))
        with patch.object(tracker_storage, "CAPTURE_PLATFORM", platform):
            db.record_snapshot(snapshot, 5, max_merge_gap_seconds=0)
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM activity_segments ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(row["platform"], platform)
        self.assertIsNone(row["site_url"])
        self.assertEqual(json.loads(row["raw_context_json"])["browser_history_status"], "no_match")
        return int(row["id"])

    def _reopen_and_tick(self, db: TrackerDatabase, observed_at: datetime) -> TrackerDatabase:
        path = db.db_path
        db.close()
        resumed = TrackerDatabase(path)
        self.assertTrue(resumed.maintenance_result.existed)
        self.assertIsNone(resumed.maintenance_error)
        self.assertIsNone(resumed.maintenance_result.quarantined_path)
        self.assertIsNone(resumed.maintenance_result.restored_backup_path)
        snapshot = build_windows_snapshot(
            windows_workspace.ForegroundWindow(hwnd=303, pid=404, title="Fixture editor document"),
            windows_workspace.ProcessIdentity(exe_path=r"C:\Windows\System32\notepad.exe", exe_name="Notepad", aumid=None),
            observed_at=observed_at.isoformat(),
        )
        # Only platform inputs are supplied. DB preparation/writing, the daemon
        # backfill call, title matching and History SQLite reads remain real.
        with patch.object(tracker_main, "DB_PATH", path), patch.object(
            tracker_storage, "CAPTURE_PLATFORM", "windows"
        ), patch.object(
            tracker_main, "current_power_state",
            return_value=PowerStateSample(observed_at=observed_at, should_capture=True, reason="fixture-active"),
        ), patch.object(tracker_main, "seconds_since_last_input", return_value=0.0), patch.object(
            tracker_main, "current_snapshot", return_value=snapshot
        ):
            self.assertIsNotNone(tracker_main._daemon_tick(resumed, None))
        self.assertEqual(resumed.get_meta("last_event_at"), observed_at.isoformat())
        with resumed.connect() as conn:
            latest = conn.execute("SELECT * FROM activity_segments ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(latest["app_name"], snapshot.app_name)
        return resumed

    def _assert_app_only(self, db: TrackerDatabase, segment_id: int) -> None:
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM activity_segments WHERE id = ?", (segment_id,)).fetchone()
        self.assertEqual(row["app_name"], "Google Chrome")
        self.assertEqual(row["duration_seconds"], 5)
        for field in ("site_domain", "site_title", "site_url", "site_source", "youtube_video_id"):
            self.assertIsNone(row[field], field)
        self.assertNotIn("browser_history_backfilled", json.loads(row["raw_context_json"]))

    def test_legacy_windows_history_miss_stays_app_only_after_reopen_and_tick(self) -> None:
        with temp_dir_closing_databases() as tmp:
            root = Path(tmp)
            self._add_history_visit(root / "chrome", "Unrelated readable page", "https://other.example.test/", self.captured_at)
            with patch.object(browser_history, "_BROWSER_ROOTS", {"Google Chrome": root / "chrome"}):
                db = TrackerDatabase(root / "tracker.sqlite3")
                segment_id = self._record_legacy_history_miss(db, self._windows_browser_snapshot(self.captured_at), "windows")
                self._add_history_visit(root / "chrome", "Upgrade boundary documentation", self.history_url, self.captured_at)
                resumed = self._reopen_and_tick(db, self.captured_at + timedelta(seconds=30))
                self._assert_app_only(resumed, segment_id)

    def test_known_windows_capture_source_refuses_history_with_a_mac_platform_label(self) -> None:
        with temp_dir_closing_databases() as tmp:
            root = Path(tmp)
            self._add_history_visit(root / "chrome", "Unrelated readable page", "https://other.example.test/", self.captured_at)
            with patch.object(browser_history, "_BROWSER_ROOTS", {"Google Chrome": root / "chrome"}):
                db = TrackerDatabase(root / "tracker.sqlite3")
                segment_id = self._record_legacy_history_miss(db, self._windows_browser_snapshot(self.captured_at), "macos")
                self._add_history_visit(root / "chrome", "Upgrade boundary documentation", self.history_url, self.captured_at)
                resumed = self._reopen_and_tick(db, self.captured_at + timedelta(seconds=30))
                self._assert_app_only(resumed, segment_id)

    def test_new_windows_failed_live_capture_stays_app_only_after_reopen_and_tick(self) -> None:
        with temp_dir_closing_databases() as tmp:
            root = Path(tmp)
            self._add_history_visit(root / "chrome", "Upgrade boundary documentation", self.history_url, self.captured_at)
            with patch.object(browser_history, "_BROWSER_ROOTS", {"Google Chrome": root / "chrome"}):
                db = TrackerDatabase(root / "tracker.sqlite3")
                snapshot = windows_workspace.enrich_browser_snapshot(
                    self._windows_browser_snapshot(self.captured_at), 101,
                    live_reader=lambda hwnd, app: WindowsBrowserUiaResult(url=None, error="Fixture Document read failed."),
                    bridge_reader=lambda app, live_url: None,
                )
                self.assertIsNone(snapshot.browser_history_status)
                with patch.object(tracker_storage, "CAPTURE_PLATFORM", "windows"):
                    db.record_snapshot(snapshot, 5)
                with db.connect() as conn:
                    segment_id = int(conn.execute("SELECT id FROM activity_segments").fetchone()["id"])
                resumed = self._reopen_and_tick(db, self.captured_at + timedelta(seconds=30))
                self._assert_app_only(resumed, segment_id)

    def test_mac_history_miss_fills_after_reopen_and_tick(self) -> None:
        with temp_dir_closing_databases() as tmp:
            root = Path(tmp)
            self._add_history_visit(root / "chrome", "Unrelated readable page", "https://other.example.test/", self.captured_at)
            with patch.object(browser_history, "_BROWSER_ROOTS", {"Google Chrome": root / "chrome"}):
                db = TrackerDatabase(root / "tracker.sqlite3")
                snapshot = Snapshot(
                    observed_at=self.captured_at.isoformat(), app_name="Google Chrome", bundle_id="com.google.Chrome",
                    window_title=self.window_title, source="accessibility", frontmost_capture_source="system-events",
                )
                segment_id = self._record_legacy_history_miss(db, snapshot, "macos")
                self._add_history_visit(root / "chrome", "Upgrade boundary documentation", self.history_url, self.captured_at)
                resumed = self._reopen_and_tick(db, self.captured_at + timedelta(seconds=30))
                with resumed.connect() as conn:
                    row = conn.execute("SELECT * FROM activity_segments WHERE id = ?", (segment_id,)).fetchone()
                self.assertEqual(row["site_url"], self.history_url)
                self.assertEqual(row["site_source"], "browser-history-title")
                self.assertTrue(json.loads(row["raw_context_json"])["browser_history_backfilled"])

    def test_recent_windows_rows_do_not_crowd_mac_history_backfill_out_of_scan(self) -> None:
        with temp_dir_closing_databases() as tmp:
            root = Path(tmp)
            self._add_history_visit(root / "chrome", "Unrelated readable page", "https://other.example.test/", self.captured_at)
            with patch.object(browser_history, "_BROWSER_ROOTS", {"Google Chrome": root / "chrome"}):
                db = TrackerDatabase(root / "tracker.sqlite3")
                mac_snapshot = Snapshot(
                    observed_at=self.captured_at.isoformat(), app_name="Google Chrome", bundle_id="com.google.Chrome",
                    window_title=self.window_title, source="accessibility", frontmost_capture_source="system-events",
                )
                mac_id = self._record_legacy_history_miss(db, mac_snapshot, "macos")
                windows_ids = [
                    self._record_legacy_history_miss(
                        db, self._windows_browser_snapshot(self.captured_at + timedelta(seconds=index)), "windows"
                    )
                    for index in range(1, 102)
                ]
                self._add_history_visit(root / "chrome", "Upgrade boundary documentation", self.history_url, self.captured_at)
                resumed = self._reopen_and_tick(db, self.captured_at + timedelta(seconds=120))
                with resumed.connect() as conn:
                    mac = conn.execute("SELECT * FROM activity_segments WHERE id = ?", (mac_id,)).fetchone()
                self.assertEqual(mac["site_url"], self.history_url)
                for segment_id in windows_ids:
                    self._assert_app_only(resumed, segment_id)


if __name__ == "__main__":
    unittest.main()
