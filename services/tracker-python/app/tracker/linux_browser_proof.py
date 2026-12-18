"""Consume the optional Rust bridge proof for Linux browser page context."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

from app.tracker.browser_automation import BrowserMetadata, normalize_domain, youtube_ids

PROOF_HELPER_NAME = "drifty-browser-proof"
HELPER_TIMEOUT_SECONDS = 1.0
MAX_OUTPUT_BYTES = 32 * 1024
MAX_FIELD_BYTES = 8192


@dataclass(frozen=True)
class BrowserProof:
    """A bridge tab accepted by the Rust tool for one focused window."""

    browser_name: str
    site_domain: str
    site_title: str
    site_url: str


def proof_helper_path(env: Mapping[str, str] | None = None) -> Path | None:
    """Find the helper without compiling at capture time; None is fail-closed."""
    values = os.environ if env is None else env
    override = values.get("DRIFTY_BROWSER_PROOF_PATH")
    if override:
        candidate = Path(override)
        return candidate if candidate.is_file() else None
    found = shutil.which(PROOF_HELPER_NAME)
    if found:
        return Path(found)
    # services/tracker-python/app/tracker/linux_browser_proof.py -> repo root
    repo_root = Path(__file__).resolve().parents[4]
    for profile in ("release", "debug"):
        candidate = repo_root / "src-tauri" / "target" / profile / PROOF_HELPER_NAME
        if candidate.is_file():
            return candidate
    return None


def _text(payload: dict[str, object], key: str, maximum: int) -> str | None:
    value = payload.get(key)
    if not isinstance(value, str) or not value or len(value) > maximum:
        return None
    return value


def read_browser_proof(
    window_class: str,
    window_title: str | None,
    pid: int | None,
    *,
    helper_path: Path | None = None,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    env: Mapping[str, str] | None = None,
) -> BrowserProof | None:
    """Ask the Rust tool to prove the bridge tab belongs to this window."""
    if not window_class or not pid or pid <= 0:
        return None
    helper = helper_path or proof_helper_path(env)
    if helper is None:
        return None
    command = [
        str(helper),
        "--class", window_class,
        "--title", window_title or "",
        "--pid", str(pid),
    ]
    try:
        result = run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=HELPER_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0 or len(result.stdout) > MAX_OUTPUT_BYTES:
        return None
    try:
        payload = json.loads(result.stdout)
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("browser"), dict):
        return None
    # The helper reports the window it read. Reject mismatched or missing
    # identity so an injected or stale helper cannot attach another window's
    # page to this snapshot.
    reported = payload.get("window")
    if not isinstance(reported, dict):
        return None
    if reported.get("class") != window_class or reported.get("pid") != pid:
        return None
    if window_title is not None and reported.get("title") != window_title:
        return None

    browser = payload["browser"]
    url = _text(browser, "siteUrl", MAX_FIELD_BYTES)
    domain = _text(browser, "siteDomain", 253)
    title = _text(browser, "siteTitle", 512)
    browser_name = _text(browser, "browserName", 128)
    if not all((url, domain, title, browser_name)):
        return None
    if normalize_domain(url) != domain.removeprefix("www.").lower():
        return None
    return BrowserProof(
        browser_name=browser_name,
        site_domain=domain,
        site_title=title,
        site_url=url,
    )


def browser_metadata_from_proof(proof: BrowserProof) -> BrowserMetadata:
    """Shared BrowserMetadata shape for a proven Linux bridge tab."""
    video_id, playlist_id, is_shorts = youtube_ids(proof.site_url)
    return BrowserMetadata(
        browser_name=proof.browser_name,
        site_domain=proof.site_domain,
        site_title=proof.site_title,
        site_url=proof.site_url,
        youtube_video_id=video_id,
        youtube_playlist_id=playlist_id,
        youtube_is_shorts=is_shorts,
        match_state="browser-extension",
        browser_automation_status="granted",
    )
