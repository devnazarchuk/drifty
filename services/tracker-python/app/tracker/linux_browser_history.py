"""Linux profile roots for the browser-history URL fallback.

Only the *location* of each history database differs on Linux; the schema,
the WAL-sidecar copy, the title match and the candidate scoring in
``browser_history`` are identical, so this module contributes a path table
and nothing else.

Linux follows the XDG base directory spec: Chromium-family profiles live
under ``$XDG_CONFIG_HOME`` (``~/.config`` by default) and Firefox-family
profiles under dot-directories in the home folder. Keys match the app names
``linux_workspace`` reports for each window class, so the shared lookup finds
them without a translation layer.

Containerized installs (Flatpak ``~/.var/app/...``, Snap) keep their profiles
elsewhere. When the native root is absent, the first existing container root is
used instead, so a Flatpak-only Firefox is still found. A machine with several
installs of one browser scans the preferred root only; reading all of them is a
follow-up that needs the shared reader to accept a list of roots.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final


def _home_dir() -> Path | None:
    """The user's home directory, or ``None`` when it cannot be determined."""
    try:
        return Path.home()
    except (RuntimeError, OSError):
        return None


def _config_home(home: Path | None) -> Path | None:
    value = os.environ.get("XDG_CONFIG_HOME")
    if value:
        return Path(value)
    return home / ".config" if home is not None else None


def _preferred(native: Path, *containers: Path) -> Path:
    """The first existing root, so a Flatpak/Snap-only install is found.

    Only one root per browser is returned. A machine with two installs of the
    same browser (native and Flatpak) scans the preferred one; reading every
    root requires the shared history reader to accept a list, a deliberate
    follow-up rather than a silent half-change.
    """
    for candidate in (native, *containers):
        if candidate.exists():
            return candidate
    return native


def linux_browser_roots() -> dict[str, Path]:
    """Profile roots keyed by the app name Linux foreground capture reports."""
    home = _home_dir()
    if home is None:
        return {}
    config = _config_home(home)
    if config is None:
        return {}
    flatpak = home / ".var" / "app"
    snap = home / "snap"
    return {
        "Google Chrome": _preferred(
            config / "google-chrome",
            flatpak / "com.google.Chrome" / "config" / "google-chrome",
        ),
        "Google Chrome Beta": _preferred(
            config / "google-chrome-beta",
            flatpak / "com.google.Chrome" / "config" / "google-chrome-beta",
        ),
        "Google Chrome Dev": _preferred(
            config / "google-chrome-unstable",
            flatpak / "com.google.Chrome" / "config" / "google-chrome-unstable",
        ),
        "Chromium": _preferred(
            config / "chromium",
            flatpak / "org.chromium.Chromium" / "config" / "chromium",
            snap / "chromium" / "common" / "chromium",
        ),
        "Brave Browser": _preferred(
            config / "BraveSoftware" / "Brave-Browser",
            flatpak / "com.brave.Browser" / "config" / "BraveSoftware" / "Brave-Browser",
            snap / "brave" / "common" / ".config" / "BraveSoftware" / "Brave-Browser",
        ),
        "Microsoft Edge": _preferred(
            config / "microsoft-edge",
            flatpak / "com.microsoft.Edge" / "config" / "microsoft-edge",
        ),
        "Vivaldi": _preferred(
            config / "vivaldi",
            flatpak / "com.vivaldi.Vivaldi" / "config" / "vivaldi",
        ),
        "Opera": _preferred(
            config / "opera",
            flatpak / "com.opera.Opera" / "config" / "opera",
        ),
        # Whale ships a Linux build (AUR: naver-whale-stable). Its user-data
        # directory name follows the package's product name; confirm it on a
        # real install before relying on it.
        "Whale": config / "naver-whale",
        "Firefox": _preferred(
            home / ".mozilla" / "firefox",
            flatpak / "org.mozilla.firefox" / ".mozilla" / "firefox",
            snap / "firefox" / "common" / ".mozilla" / "firefox",
        ),
        # Developer Edition shares Firefox's profile root; the scanner walks
        # every profile in a root, so both keys can point at the same tree.
        "Firefox Developer Edition": _preferred(
            home / ".mozilla" / "firefox",
            flatpak / "org.mozilla.firefox" / ".mozilla" / "firefox",
            snap / "firefox" / "common" / ".mozilla" / "firefox",
        ),
        "Zen": _preferred(
            home / ".zen",
            flatpak / "app.zen_browser.zen" / ".zen",
        ),
        "Floorp": home / ".floorp",
        "LibreWolf": _preferred(
            home / ".librewolf",
            flatpak / "io.gitlab.librewolf-community" / ".librewolf",
        ),
        "Waterfox": home / ".waterfox",
    }


LINUX_BROWSER_ROOTS: Final[dict[str, Path]] = linux_browser_roots()
