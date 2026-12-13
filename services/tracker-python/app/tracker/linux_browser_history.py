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
elsewhere and are not scanned yet; they read as "no history database found",
which is indistinguishable from a user with no history, so adding them is a
deliberate follow-up rather than an accident.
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


def linux_browser_roots() -> dict[str, Path]:
    """Profile roots keyed by the app name Linux foreground capture reports."""
    home = _home_dir()
    if home is None:
        return {}
    config = _config_home(home)
    if config is None:
        return {}
    return {
        "Google Chrome": config / "google-chrome",
        "Google Chrome Beta": config / "google-chrome-beta",
        "Google Chrome Dev": config / "google-chrome-unstable",
        "Chromium": config / "chromium",
        "Brave Browser": config / "BraveSoftware" / "Brave-Browser",
        "Microsoft Edge": config / "microsoft-edge",
        "Vivaldi": config / "vivaldi",
        "Opera": config / "opera",
        # Whale ships a Linux build (AUR: naver-whale-stable). Its user-data
        # directory name follows the package's product name; confirm it on a
        # real install before relying on it.
        "Whale": config / "naver-whale",
        "Firefox": home / ".mozilla" / "firefox",
        # Developer Edition shares Firefox's profile root; the scanner walks
        # every profile in a root, so both keys can point at the same tree.
        "Firefox Developer Edition": home / ".mozilla" / "firefox",
        "Zen": home / ".zen",
        "Floorp": home / ".floorp",
        "LibreWolf": home / ".librewolf",
        "Waterfox": home / ".waterfox",
    }


LINUX_BROWSER_ROOTS: Final[dict[str, Path]] = linux_browser_roots()
