from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from app.tracker.linux_browser_proof import (
    BrowserProof,
    browser_metadata_from_proof,
    proof_helper_path,
    read_browser_proof,
)


class FakeRun:
    def __init__(self, payload: object, returncode: int = 0) -> None:
        self.payload = payload
        self.returncode = returncode
        self.commands: list[list[str]] = []

    def __call__(self, command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        self.commands.append(command)
        return subprocess.CompletedProcess(
            command,
            self.returncode,
            stdout=json.dumps(self.payload),
            stderr="",
        )


def result(
    *,
    browser: object | None = None,
    window_class: str = "firefox",
    window_title: str = "Docs — Mozilla Firefox",
    pid: int = 1235,
) -> dict[str, object]:
    return {
        "window": {"class": window_class, "title": window_title, "pid": pid},
        "browser": browser,
        "error": None,
    }


PROOF = {
    "browserName": "Firefox",
    "siteDomain": "example.com",
    "siteTitle": "Docs",
    "siteUrl": "https://www.example.com/watch?v=abc123def45&list=PL123",
}


class ReadBrowserProofTests(unittest.TestCase):
    def setUp(self) -> None:
        self.helper = Path("/opt/drifty/drifty-browser-proof")

    def test_reads_a_proven_tab(self) -> None:
        run = FakeRun(result(browser=PROOF))
        proof = read_browser_proof(
            "firefox", "Docs — Mozilla Firefox", 1235,
            helper_path=self.helper, run=run,
        )
        self.assertEqual(
            proof,
            BrowserProof(
                browser_name="Firefox",
                site_domain="example.com",
                site_title="Docs",
                site_url=PROOF["siteUrl"],
            ),
        )
        self.assertEqual(run.commands[0][0], str(self.helper))
        self.assertIn("--class", run.commands[0])

    def test_rejects_a_window_identity_mismatch(self) -> None:
        for changes in (
            {"window_class": "google-chrome"},
            {"window_title": "Other — Mozilla Firefox"},
            {"pid": 42},
        ):
            with self.subTest(changes=changes):
                run = FakeRun(result(browser=PROOF, **changes))
                self.assertIsNone(
                    read_browser_proof(
                        "firefox", "Docs — Mozilla Firefox", 1235,
                        helper_path=self.helper, run=run,
                    )
                )

    def test_rejects_a_failed_or_unreadable_helper(self) -> None:
        self.assertIsNone(
            read_browser_proof(
                "firefox", "Docs — Mozilla Firefox", 1235,
                helper_path=self.helper, run=FakeRun(result(browser=PROOF), returncode=2),
            )
        )
        self.assertIsNone(
            read_browser_proof(
                "firefox", "Docs — Mozilla Firefox", 1235,
                helper_path=self.helper, run=FakeRun(result(browser=None)),
            )
        )

    def test_rejects_fields_that_disagree_with_the_url(self) -> None:
        tampered = dict(PROOF, siteDomain="other.example")
        self.assertIsNone(
            read_browser_proof(
                "firefox", "Docs — Mozilla Firefox", 1235,
                helper_path=self.helper, run=FakeRun(result(browser=tampered)),
            )
        )

    def test_rejects_missing_window_identity_without_spawning(self) -> None:
        run = FakeRun(result(browser=PROOF))
        self.assertIsNone(read_browser_proof("firefox", "Docs", None, helper_path=self.helper, run=run))
        self.assertIsNone(read_browser_proof("", "Docs", 1235, helper_path=self.helper, run=run))
        self.assertEqual(run.commands, [])

    def test_no_helper_is_fail_closed(self) -> None:
        self.assertIsNone(read_browser_proof("firefox", "Docs", 1235, helper_path=None, run=FakeRun(result())))


class HelperPathTests(unittest.TestCase):
    def test_override_must_exist(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing"
            self.assertIsNone(proof_helper_path({"DRIFTY_BROWSER_PROOF_PATH": str(missing)}))
            existing = Path(directory) / "drifty-browser-proof"
            existing.write_text("#!/bin/sh\n", encoding="utf-8")
            self.assertEqual(
                proof_helper_path({"DRIFTY_BROWSER_PROOF_PATH": str(existing)}),
                existing,
            )


class MetadataTests(unittest.TestCase):
    def test_keeps_youtube_identity_from_the_proven_url(self) -> None:
        metadata = browser_metadata_from_proof(
            BrowserProof("Firefox", "youtube.com", "Docs", "https://www.youtube.com/watch?v=abc123def45")
        )
        self.assertEqual(metadata.match_state, "browser-extension")
        self.assertEqual(metadata.browser_automation_status, "granted")
        self.assertEqual(metadata.youtube_video_id, "abc123def45")
        self.assertEqual(metadata.site_title, "Docs")


if __name__ == "__main__":
    unittest.main()
