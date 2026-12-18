from __future__ import annotations

import json
import os
import tempfile
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app.tracker.capture_contract import Snapshot
from app.tracker.macos_capture import (ChromeFrontWindow, CommandScope, ContextWorker,
                                      FrontmostApplication, read_chrome_front_window, read_frontmost_application)
from app.tracker import macos_workspace as workspace
from app.tracker.browser_automation import BrowserMetadata
from app.tracker.youtube_video_recovery import YouTubeVideoIdMemory


def snapshot(name='Notes'):
    return Snapshot('2026-10-04T00:00:00+00:00', name, 'com.apple.Notes', None, 'nsworkspace')


class NativeIdentityTests(unittest.TestCase):
    def test_chrome_window_uses_bounded_native_helper_and_preserves_exact_title(self):
        title = 'QA\nwindow - Google Chrome'
        runner = Mock(return_value=json.dumps(dict(version=1, pid=42,
                      bundle_id='com.google.Chrome', window_title=title)))
        helper = Path('/helper')
        self.assertEqual(read_chrome_front_window(run_command=runner, helper_path=helper),
                         ChromeFrontWindow(42, 'com.google.Chrome', title))
        # The suite also runs on Windows, where this path is spelled '\helper'.
        runner.assert_called_once_with([str(helper), '--chrome-front-window'], timeout=0.4)

    def test_chrome_window_missing_malformed_and_failed_observations_stay_unavailable(self):
        valid = dict(version=1, pid=42, bundle_id='com.google.Chrome', window_title='QA')
        values = [[], {}, {**valid, 'version': 2}, {**valid, 'pid': True},
                  {**valid, 'pid': 0}, {**valid, 'bundle_id': 'other'},
                  {**valid, 'window_title': ''}, {**valid, 'window_title': []}]
        for value in values:
            with self.subTest(value=value):
                self.assertIsNone(read_chrome_front_window(run_command=Mock(return_value=json.dumps(value)),
                                                         helper_path=Path('/helper')))
        for error in (RuntimeError('timeout'), FileNotFoundError(), ValueError('bad JSON')):
            self.assertIsNone(read_chrome_front_window(run_command=Mock(side_effect=error), helper_path=Path('/helper')))
        with patch('app.tracker.macos_capture.packaged_helper_path', return_value=None):
            runner = Mock()
            self.assertIsNone(read_chrome_front_window(run_command=runner))
            runner.assert_not_called()

    def test_reads_versioned_json_without_applescript_or_runtime_compilation(self):
        helper = Path('/test/chatgpt-session-ax')
        result = subprocess.CompletedProcess([], 0, json.dumps({
            'version': 1, 'app_name': 'Notes\nQA', 'bundle_id': 'com.apple.Notes', 'pid': 42,
        }), '')
        with patch('app.tracker.macos_capture.subprocess.run', return_value=result) as run:
            identity = read_frontmost_application(helper_path=helper, timeout=0.2)
        self.assertEqual(identity, FrontmostApplication('Notes\nQA', 'com.apple.Notes', 42))
        self.assertEqual(run.call_args.args[0], [str(helper), '--frontmost-app'])
        self.assertEqual(run.call_args.kwargs['timeout'], 0.2)

    def test_absent_helper_and_expired_budget_do_not_spawn(self):
        with patch('app.tracker.macos_capture.packaged_helper_path', return_value=None), \
             patch('app.tracker.macos_capture.subprocess.run') as run:
            self.assertIsNone(read_frontmost_application())
            self.assertIsNone(read_frontmost_application(helper_path=Path('/helper'), timeout=0))
        run.assert_not_called()

    def test_bad_and_unavailable_identity_fall_back(self):
        for data in ([], {}, {'version': 2}, {'version': 1, 'app_name': None},
                     {'version': 1, 'app_name': 'Notes', 'pid': True},
                     {'version': 1, 'app_name': 'Notes', 'pid': 0},
                     {'version': 1, 'app_name': 'Notes', 'pid': 42, 'bundle_id': []}):
            with self.subTest(data=data), patch('app.tracker.macos_capture.subprocess.run',
                return_value=subprocess.CompletedProcess([], 0, json.dumps(data), '')):
                self.assertIsNone(read_frontmost_application(helper_path=Path('/helper')))
        for error in (FileNotFoundError(), subprocess.TimeoutExpired('helper', 0.5)):
            with patch('app.tracker.macos_capture.subprocess.run', side_effect=error):
                self.assertIsNone(read_frontmost_application(helper_path=Path('/helper')))


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.worker = ContextWorker()
        self.addCleanup(self.worker.close)

    def wait_idle(self):
        with self.worker._condition:
            self.assertTrue(self.worker._condition.wait_for(lambda: self.worker._active is None, timeout=1))

    def test_expired_result_is_not_reused_and_does_not_accumulate_jobs(self):
        entered, release, allowed_after = threading.Event(), threading.Event(), []
        self.addCleanup(release.set)
        def slow(allowed):
            entered.set()
            release.wait(1)
            allowed_after.append(allowed())
            return snapshot('Old app')
        start = time.monotonic()
        self.assertIsNone(self.worker.read(slow, deadline=start + 0.05))
        self.assertLess(time.monotonic() - start, 0.5)
        self.assertTrue(entered.is_set())
        later = Mock(return_value=snapshot('New app'))
        for _ in range(20):
            self.assertIsNone(self.worker.read(later, deadline=time.monotonic() + 1))
        later.assert_not_called()
        release.set()
        self.wait_idle()
        self.assertEqual(allowed_after, [False])
        self.assertEqual(self.worker.read(later, deadline=time.monotonic() + 1).app_name, 'New app')
        later.assert_called_once()

    def test_exception_and_expired_deadline_do_not_poison_later_samples(self):
        capture = Mock(side_effect=RuntimeError('private title'))
        self.assertIsNone(self.worker.read(capture, deadline=time.monotonic() - 1))
        capture.assert_not_called()
        self.assertIsNone(self.worker.read(capture, deadline=time.monotonic() + 1))
        self.assertEqual(self.worker.read(lambda _: snapshot(), deadline=time.monotonic() + 1).app_name, 'Notes')

    def test_close_wakes_a_waiting_caller_without_waiting_for_provider(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        results = []
        def slow(_):
            entered.set()
            release.wait(2)
            return snapshot()
        thread = threading.Thread(target=lambda: results.append(self.worker.read(slow, deadline=time.monotonic() + 10)))
        thread.start()
        self.assertTrue(entered.wait(1))
        self.worker.close()
        thread.join(1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results, [None])
        release.set()
        self.worker._thread.join(1)
        self.assertFalse(self.worker._thread.is_alive())
        self.assertIsNone(self.worker.read(lambda _: snapshot(), deadline=time.monotonic() + 1))


class OwnedHelperTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'posix', 'Owned Mac process-group cancellation')
    def test_descendant_is_stopped_after_normal_exit_timeout_and_setting_cancellation(self):
        for mode in ("normal", "timeout", "setting"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                pid_file = Path(directory)/"owned-child.pid"
                # Existence is the cancellation signal, so publish only a complete PID.
                code = ("import os,subprocess,sys,time; from pathlib import Path; "
                        "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'],"
                        "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); "
                        "pending_pid_file=Path(sys.argv[1]+'.pending'); "
                        "pending_pid_file.write_text(str(p.pid)); "
                        "os.replace(pending_pid_file,sys.argv[1]); "
                        + ("print('complete',flush=True)" if mode == "normal" else "time.sleep(60)"))
                scope = CommandScope(time.monotonic()+.5)
                try:
                    if mode == "normal":
                        self.assertEqual(scope.run([sys.executable, "-c", code, str(pid_file)], timeout=.5), "complete")
                    else:
                        with self.assertRaisesRegex(RuntimeError, "setting changed" if mode == "setting" else "timed out"):
                            scope.run([sys.executable, "-c", code, str(pid_file)], timeout=.1 if mode == "timeout" else .5,
                                      cancelled=pid_file.exists if mode == "setting" else None)
                finally:
                    scope.close()
                descendant = int(pid_file.read_text())
                end = time.monotonic()+1
                while time.monotonic() < end:
                    status = subprocess.run(["ps", "-o", "stat=", "-p", str(descendant)], capture_output=True, text=True).stdout.strip()
                    if not status or status.startswith("Z"):
                        break
                    time.sleep(.01)
                self.assertTrue(not status or status.startswith("Z"), f"Owned descendant still running: {descendant}")

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS zombie process-group semantics')
    def test_close_accepts_the_group_permission_race_of_an_exited_unreaped_child(self):
        # A worker deadline closes the scope from another thread just after the
        # helper exits. macOS then answers killpg with EPERM for the zombie's
        # group; that used to fail the whole current-snapshot request.
        child = subprocess.Popen(['/usr/bin/true'], start_new_session=True)
        self.addCleanup(child.wait)
        end = time.monotonic() + 2
        while time.monotonic() < end:
            status = subprocess.run(['ps', '-o', 'stat=', '-p', str(child.pid)], capture_output=True, text=True).stdout.strip()
            if status.startswith('Z'):
                break
            time.sleep(.01)
        scope = CommandScope(time.monotonic() + 60)
        scope._children.add(child)
        scope.close()
        self.assertEqual(child.returncode, 0)
        self.assertIn(child, scope._terminated)

    @unittest.skipUnless(os.name == 'posix', 'Owned Mac process-group cancellation')
    def test_group_permission_failure_signals_a_live_child_and_keeps_a_real_denial(self):
        scope = CommandScope(time.monotonic() + 60)
        live = Mock(pid=4243)
        live.poll.return_value = None
        denied = Mock(pid=4244)
        denied.poll.return_value = None
        denied.kill.side_effect = PermissionError(1, 'Operation not permitted')
        with patch('app.tracker.macos_capture.os.killpg', side_effect=PermissionError(1, 'Operation not permitted')):
            scope._kill(live)
            with self.assertRaises(PermissionError):
                scope._kill(denied)
        live.kill.assert_called_once_with()
        self.assertIn(live, scope._terminated)
        self.assertNotIn(denied, scope._terminated)

    def test_deadline_kills_and_reaps_the_owned_child(self):
        scope = CommandScope(time.monotonic() + 0.1)
        children = []
        real_popen = subprocess.Popen
        def spawn(*args, **kwargs):
            child = real_popen(*args, **kwargs)
            children.append(child)
            return child
        with patch('app.tracker.macos_capture.subprocess.Popen', side_effect=spawn):
            with self.assertRaisesRegex(RuntimeError, 'timed out'):
                scope.run([sys.executable, '-c', 'import time; time.sleep(60)'], timeout=60)
        self.assertEqual(len(children), 1)
        self.assertIsNotNone(children[0].poll())
        self.assertFalse(scope._children)

    def test_worker_shutdown_cancels_its_helper_and_reaps_it(self):
        worker = ContextWorker()
        scope = CommandScope(time.monotonic() + 60)
        entered = threading.Event()
        children = []
        real_popen = subprocess.Popen
        def spawn(*args, **kwargs):
            child = real_popen(*args, **kwargs)
            children.append(child)
            entered.set()
            return child
        results = []
        self.addCleanup(worker.close)
        self.addCleanup(scope.close)
        with patch('app.tracker.macos_capture.subprocess.Popen', side_effect=spawn):
            caller = threading.Thread(target=lambda: results.append(worker.read(
                lambda _: scope.run([sys.executable, '-c', 'import time; time.sleep(60)'], timeout=60),
                deadline=time.monotonic() + 60, cancel=scope.close,
            )))
            caller.start()
            self.assertTrue(entered.wait(1))
            worker.close()
            caller.join(1)
            worker._thread.join(1)
        self.assertFalse(caller.is_alive())
        self.assertFalse(worker._thread.is_alive())
        self.assertEqual(results, [None])
        self.assertIsNotNone(children[0].poll())


class NativeSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.worker = ContextWorker()
        self.addCleanup(self.worker.close)
        self.patches = []
        self.native = FrontmostApplication('Google Chrome', 'com.google.Chrome', 42)
        self.front = ('Google Chrome', 'com.google.Chrome', 'QA - YouTube', 42)
        self.identity = self.mock('read_frontmost_application', return_value=self.native)
        self.title = self.mock('_frontmost_via_system_events', return_value=self.front)
        self.fallback = self.mock('_frontmost_via_fallback_capture')
        self.browser = self.mock('_browser_metadata', return_value=BrowserMetadata(
            browser_name='Google Chrome', site_domain='youtube.com', site_title='QA',
            site_url='https://www.youtube.com/watch?v=qa', youtube_video_id='qa',
            ax_window_title='QA - YouTube', match_state='matched', browser_automation_status='granted',
        ))
        self.mock('_onscreen_window_rows', return_value=[])
        self.wake = self.mock('request_accessibility_tree', return_value=True)
        self.mock('apply_native_chatgpt_session_title', side_effect=lambda app, bundle, title, pid, runner: title)
        self.adaptive = self.mock('adaptive_content_context_for_capture', return_value=None)
        self.memory = YouTubeVideoIdMemory()
        self.mock('_youtube_video_id_memory', new=self.memory)
        self.mock('context_worker', new=self.worker)
        self.native_window = self.mock('read_chrome_front_window', return_value=None)

    def mock(self, name, **kwargs):
        p = patch.object(workspace, name, **kwargs)
        value = p.start()
        self.addCleanup(p.stop)
        return value

    def test_fast_capture_preserves_metadata_and_honest_source(self):
        result = workspace.current_snapshot(False)
        self.assertEqual(result.app_name, 'Google Chrome')
        self.assertEqual(result.site_url, 'https://www.youtube.com/watch?v=qa')
        self.assertEqual(result.frontmost_capture_source, 'nsworkspace')
        self.assertEqual(result.window_title_source, 'browser-accessibility')
        self.assertEqual(self.identity.call_count, 2)
        self.assertEqual(self.title.call_count, 1)
        self.fallback.assert_not_called()
        self.assertIn('QA', self.memory._entries)

    def test_exact_chrome_page_survives_a_budget_for_two_slow_observations(self):
        # Two 1.25s observations fit the real 3s sample budget. The old
        # initial AX + tab + final AX sequence needs 3.75s and loses the URL.
        # Model the exhausted provider budget without timing-sensitive sleeps.
        spent = []
        metadata = self.browser.return_value
        def observe(value):
            spent.append(1.25)
            if sum(spent) > 3:
                raise RuntimeError('Optional Mac context sample expired.')
            return value
        self.browser.side_effect = lambda *args: observe(metadata)
        self.title.side_effect = lambda *args: observe(self.front)
        result = workspace.current_snapshot(False)
        self.assertEqual(result.site_url, 'https://www.youtube.com/watch?v=qa')
        self.assertLess(sum(spent), 3)

    def test_native_final_window_check_keeps_url_when_apple_events_would_exhaust_budget(self):
        spent = []
        metadata = self.browser.return_value
        def observe(seconds, value):
            spent.append(seconds)
            if sum(spent) > 3:
                raise RuntimeError('Optional Mac context sample expired.')
            return value
        self.browser.side_effect = lambda *args: observe(1.3, metadata)
        self.mock('capture_browser_content', side_effect=lambda **kw: observe(0.65, None))
        self.title.side_effect = lambda *args: observe(1.3, self.front)
        self.native_window.side_effect = lambda **kw: observe(0.1, ChromeFrontWindow(42, 'com.google.Chrome', 'QA - YouTube'))
        result = workspace.current_snapshot(False)
        self.assertEqual(result.site_url, 'https://www.youtube.com/watch?v=qa')
        self.title.assert_not_called()
        self.assertEqual(self.identity.call_count, 2)
        self.assertLess(sum(spent), 3)

    def test_native_final_window_mismatch_is_rejected_without_falling_back_to_later_window(self):
        for changed in (ChromeFrontWindow(43, 'com.google.Chrome', 'QA - YouTube'),
                        ChromeFrontWindow(42, 'other.bundle', 'QA - YouTube'),
                        ChromeFrontWindow(42, 'com.google.Chrome', 'Other window')):
            with self.subTest(changed=changed):
                self.native_window.return_value = changed
                result = workspace.current_snapshot(False)
                self.assertIsNone(result.site_url)
                self.assertIsNone(result.window_title)
                self.assertEqual(dict(self.memory._entries), {})
                self.title.assert_not_called()

    def test_unavailable_native_final_window_keeps_legacy_revalidation(self):
        self.native_window.return_value = None
        self.title.return_value = ('Google Chrome', 'com.google.Chrome', 'Other window', 42)
        self.assertIsNone(workspace.current_snapshot(False).site_url)
        self.title.assert_called_once()

    def test_unmatched_chrome_prefetch_is_discarded_before_the_original_read_sequence(self):
        weaker = BrowserMetadata(
            browser_name='Google Chrome', site_domain='example.org',
            site_url='https://example.org/old-window', ax_window_title=None,
            match_state='front-fallback', browser_automation_status='granted',
        )
        self.browser.side_effect = [weaker, self.browser.return_value]
        result = workspace.current_snapshot(False)
        self.assertEqual(result.site_url, 'https://www.youtube.com/watch?v=qa')
        self.assertEqual(self.title.call_count, 2)
        self.native_window.assert_not_called()

    def test_forced_history_capture_keeps_its_original_window_binding(self):
        metadata = BrowserMetadata(
            browser_name='Google Chrome', site_domain='youtube.com',
            site_url='https://www.youtube.com/watch?v=qa',
            match_state='browser-history-title', browser_automation_status='unavailable',
        )
        self.mock('_browser_history_metadata', return_value=metadata)
        with patch.dict(os.environ, {workspace.FORCE_BROWSER_HISTORY_URL_FALLBACK_ENV: '1'}):
            result = workspace.current_snapshot(False)
        self.assertEqual(result.site_source, 'browser-history-title')
        self.assertEqual(self.title.call_count, 2)
        self.browser.assert_not_called()
        self.native_window.assert_not_called()

    def test_browser_content_uses_the_sample_command_scope_and_preserves_baseline_on_failure(self):
        capture = self.mock('capture_browser_content', return_value=None)
        result = workspace.current_snapshot(False)
        self.assertEqual(result.site_url, 'https://www.youtube.com/watch?v=qa')
        self.assertIsNone(result.browser_content_context)
        self.assertTrue(callable(capture.call_args.kwargs['run_command']))
        self.assertGreater(capture.call_args.kwargs['timeout'], 0)
        self.assertLessEqual(capture.call_args.kwargs['timeout'], 0.65)
        self.assertEqual(capture.call_args.kwargs['pid'], self.native.pid)

    def test_setting_generation_change_during_final_window_check_drops_clues_preserves_url(self):
        context = dict(version=1, collectedAt='2026-10-04T00:00:00+00:00',
                       pageUrl='https://www.youtube.com/watch?v=qa', pageTitle='QA',
                       headings=['Course overview'], description='Public summary')
        self.mock('capture_browser_content', return_value=context)
        self.mock('policy_snapshot', side_effect=[('db', 'before'), ('db', 'after')])
        result = workspace.current_snapshot(False)
        self.assertEqual(result.site_url, 'https://www.youtube.com/watch?v=qa')
        self.assertIsNone(result.browser_content_context)

    def test_unmatched_or_history_browser_metadata_cannot_start_body_capture(self):
        capture = self.mock('capture_browser_content', return_value=None)
        for state in ('front-fallback', 'browser-history-title', 'accessibility-address-bar'):
            with self.subTest(state=state):
                self.browser.return_value.match_state = state
                workspace.current_snapshot(False)
        capture.assert_not_called()

    def test_safari_and_firefox_family_address_bar_capture_binds_page_clues_to_the_window_title(self):
        self.mock('refine_safari_url', side_effect=lambda browser, *args: browser)
        for app, bundle in (('Safari', 'com.apple.Safari'), ('Safari Technology Preview', 'com.apple.SafariTechnologyPreview'),
                            ('Firefox', 'org.mozilla.firefox'),
                            ('Firefox Developer Edition', 'org.mozilla.firefoxdeveloperedition'),
                            ('Zen', 'app.zen-browser.zen'), ('Floorp', 'app.floorp.Floorp'),
                            ('LibreWolf', 'net.librewolf.librewolf'), ('Waterfox', 'net.waterfox.waterfox')):
            with self.subTest(app=app):
                self.identity.return_value = FrontmostApplication(app, bundle, 42)
                self.title.return_value = (app, bundle, 'Course page', 42)
                self.browser.return_value = BrowserMetadata(
                    browser_name=app, site_domain='example.org', site_url='https://example.org/course/',
                    ax_window_title='Course page', match_state='accessibility-address-bar-schemaless',
                    browser_automation_status='granted',
                )
                capture = self.mock('capture_browser_content', return_value=None)
                workspace.current_snapshot(False)
                self.assertEqual(capture.call_args.kwargs['bundle_id'], bundle)
                self.assertEqual(capture.call_args.kwargs['page_url'], 'https://example.org/course/')
                self.assertEqual(capture.call_args.kwargs['page_title'], 'Course page')

    def test_firefox_family_tree_is_requested_before_its_address_bar_read(self):
        order = []
        metadata = self.browser.return_value
        self.wake.side_effect = lambda pid: order.append(('tree', pid))
        self.browser.side_effect = lambda app, *args: order.append(('address', app)) or metadata
        for app, bundle in (('Firefox', 'org.mozilla.firefox'), ('Firefox Developer Edition', 'org.mozilla.firefoxdeveloperedition'),
                            ('Zen', 'app.zen-browser.zen'), ('Floorp', 'app.floorp.Floorp'),
                            ('LibreWolf', 'net.librewolf.librewolf'), ('Waterfox', 'net.waterfox.waterfox')):
            with self.subTest(app=app):
                order.clear()
                self.identity.return_value = FrontmostApplication(app, bundle, 42)
                self.title.return_value = (app, bundle, 'Course page', 42)
                workspace.current_snapshot(False)
                self.assertEqual(order, [('tree', 42), ('address', app)])
        order.clear()
        self.identity.return_value = self.native
        self.title.return_value = self.front
        workspace.current_snapshot(False)
        self.assertEqual(order, [('address', 'Google Chrome')])

    def test_other_address_bar_browsers_and_titleless_windows_cannot_start_body_capture(self):
        capture = self.mock('capture_browser_content', return_value=None)
        self.mock('refine_safari_url', side_effect=lambda browser, *args: browser)
        for app, bundle, title in (('Opera', 'com.operasoftware.Opera', 'Course page'),
                                   ('Safari Technology Preview', 'com.apple.SafariTechnologyPreview', None),
                                   ('Safari', 'com.apple.Safari', None)):
            with self.subTest(app=app):
                self.identity.return_value = FrontmostApplication(app, bundle, 42)
                self.title.return_value = (app, bundle, 'Course page', 42)
                self.browser.return_value = BrowserMetadata(
                    browser_name=app, site_domain='example.org', site_url='https://example.org/course/',
                    ax_window_title=title, match_state='accessibility-address-bar', browser_automation_status='granted',
                )
                workspace.current_snapshot(False)
        capture.assert_not_called()

    def test_switched_process_or_window_cannot_attach_metadata(self):
        for changed in [('Notes', 'com.apple.Notes', 'New title', 99),
                        ('Google Chrome', 'com.google.Chrome', 'Other window', 42),
                        ('Google Chrome', 'com.google.Chrome', 'QA - YouTube', 43),
                        ('Google Chrome', 'different.bundle', 'QA - YouTube', 42)]:
            with self.subTest(changed=changed):
                self.title.side_effect = None
                self.title.return_value = changed
                result = workspace.current_snapshot(False)
                self.assertEqual(result.app_name, 'Google Chrome')
                self.assertIsNone(result.site_url)
                self.assertIsNone(result.window_title)
                self.assertEqual(dict(self.memory._entries), {})

    def test_foreground_change_after_metadata_invalidates_result(self):
        self.identity.side_effect = [self.native, FrontmostApplication('Notes', 'com.apple.Notes', 99)]
        result = workspace.current_snapshot(False)
        self.assertIsNone(result.site_url)
        self.assertEqual(dict(self.memory._entries), {})

    def test_identity_stays_available_when_accessibility_fails(self):
        self.title.side_effect = RuntimeError('AX unavailable')
        self.browser.return_value = BrowserMetadata(browser_name='Google Chrome', browser_automation_status='denied')
        result = workspace.current_snapshot(False)
        self.assertEqual(result.app_name, 'Google Chrome')
        self.assertIsNone(result.window_title)
        self.assertEqual(result.browser_automation_status, 'denied')
        self.fallback.assert_not_called()

    def test_longer_context_budget_is_scoped_to_stable_chrome(self):
        for identity, budget in (
            (self.native, 4.0),
            (FrontmostApplication('Google Chrome Canary', 'com.google.Chrome.canary', 42), 3.0),
            (FrontmostApplication('Safari', 'com.apple.Safari', 42), 3.0),
            (FrontmostApplication('Finder', 'com.apple.finder', 42), 3.0),
        ):
            with self.subTest(bundle=identity.bundle_id):
                self.identity.return_value = identity
                with patch.object(workspace.time, 'monotonic', return_value=100.0), patch.object(
                    self.worker, 'read', return_value=None,
                ) as read:
                    result = workspace.current_snapshot(False)
                self.assertEqual(read.call_args.kwargs['deadline'], 100.0 + budget)
                self.assertEqual(result.bundle_id, identity.bundle_id)
                self.assertIsNone(result.site_url)

    def test_late_enrichment_cannot_teach_video_memory_and_next_sample_stays_fresh(self):
        # Prepare the lazy thread outside the 50ms sample. This test needs an
        # enrichment that actually started and then expired, not a cold thread
        # that missed admission before it could enter the provider.
        ready = self.worker.read(lambda _: snapshot('Fixture ready'), deadline=time.monotonic() + 1)
        self.assertIsNotNone(ready)
        self.assertEqual(ready.app_name, 'Fixture ready')
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def slow(_):
            entered.set()
            release.wait(1)
            return None
        self.adaptive.side_effect = slow
        with patch.object(workspace, 'CHROME_CONTEXT_TIMEOUT_SECONDS', 0.05):
            result = workspace.current_snapshot(False)
        self.assertTrue(entered.is_set())
        self.assertIsNone(result.site_url)
        self.assertEqual(dict(self.memory._entries), {})
        release.set()
        with self.worker._condition:
            self.assertTrue(self.worker._condition.wait_for(lambda: self.worker._active is None, timeout=1))
        self.assertEqual(dict(self.memory._entries), {})
        self.adaptive.side_effect = None
        self.assertEqual(workspace.current_snapshot(False).site_url, 'https://www.youtube.com/watch?v=qa')

    def test_missing_native_helper_keeps_legacy_capture(self):
        self.identity.return_value = None
        result = workspace.current_snapshot(False)
        self.assertEqual(result.frontmost_capture_source, 'system-events')
        self.assertEqual(result.site_url, 'https://www.youtube.com/watch?v=qa')

    def test_developer_forced_fallback_keeps_its_existing_path(self):
        with patch.dict('os.environ', {workspace.FORCE_FRONTMOST_FALLBACK_CAPTURE_ENV: '1'}):
            self.fallback.return_value = ('Notes', 'com.apple.Notes', None, None, None)
            self.browser.return_value = BrowserMetadata()
            result = workspace.current_snapshot(False)
        self.identity.assert_not_called()
        self.assertEqual(result.frontmost_capture_source, 'lsappinfo')


if __name__ == '__main__':
    unittest.main()
