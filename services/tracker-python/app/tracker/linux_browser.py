"""Associate a browser bridge snapshot with the focused Linux window.

A browser extension cannot see the compositor's window handle. It can report
its own browser window ID, bounds, focus and private state, and the native
host can name the browser process. This module combines those with the
focused window from the compositor:

* process lineage (the focused window belongs to the browser process),
* the executable's product family,
* window title versus active tab title,
* window bounds (size always; position only where it is meaningful),
* uniqueness among that browser's windows,
* a learned mapping when titles/bounds are ambiguous,
* freshness and a monotonic sequence.

Every check is corroboration. When they do not agree, the result is None: an
app-only capture, never a guessed URL.
"""

from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Mapping
from urllib.parse import urlsplit

from app.tracker.browser_automation import BrowserMetadata, normalize_domain, youtube_ids
from app.tracker.linux_identity import ProcessIdentity, read_process_identity

__all__ = [
    "AssociationCache",
    "BridgeSnapshot",
    "BrowserAssociation",
    "BrowserWindow",
    "BridgeTab",
    "OsWindow",
    "associate_browser",
    "bridge_directory",
    "load_bridge_snapshots",
    "parse_bridge_snapshot",
]

MAX_SNAPSHOT_BYTES = 32 * 1024
MAX_AGE_SECONDS = 3.0
MAX_FUTURE_SECONDS = 1.0
MAX_TITLE_CHARS = 512
MAX_URL_CHARS = 8192
MAX_DOMAIN_CHARS = 253
# Frame versus client geometry, HiDPI rounding and CSD differences are real.
# Bounds are corroboration, not identity, so a generous margin is honest.
BOUNDS_TOLERANCE_PX = 16
_CACHE_LIMIT = 64

_CHROMIUM_EXES = frozenset(
    {
        "chrome", "chromium", "chromium-browser", "brave", "brave-browser",
        "microsoft-edge", "msedge", "vivaldi-bin", "opera", "whale",
    }
)
_FIREFOX_EXES = frozenset(
    {
        "firefox", "firefox-bin", "zen", "zen-bin", "librewolf", "floorp", "waterfox",
    }
)


@dataclass(frozen=True)
class BrowserWindow:
    id: int
    focused: bool
    incognito: bool
    state: str | None = None
    left: int | None = None
    top: int | None = None
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True)
class BridgeTab:
    id: int
    window_id: int
    url: str
    domain: str
    title: str


@dataclass(frozen=True)
class BridgeSnapshot:
    sequence: int
    received_at_epoch_ms: int
    browser_pid: int
    browser_start_time: int | None
    browser_family: str
    window: BrowserWindow
    tab: BridgeTab | None = None
    private: bool = False
    product: str | None = None
    session: str | None = None


@dataclass(frozen=True)
class OsWindow:
    """One compositor window, as far as association needs it."""

    window_id: str
    title: str | None
    pid: int | None
    width: int | None = None
    height: int | None = None
    left: int | None = None
    top: int | None = None
    app_name: str | None = None


@dataclass(frozen=True)
class BrowserAssociation:
    metadata: BrowserMetadata
    private: bool
    confidence: float


def _int(value: object, minimum: int, maximum: int) -> int | None:
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= maximum:
        return None
    return value


def _optional_int(value: object, minimum: int, maximum: int) -> int | None:
    if value is None:
        return None
    return _int(value, minimum, maximum)


def _text(value: object, maximum: int) -> str | None:
    if not isinstance(value, str) or not value or len(value) > maximum:
        return None
    return value


def _window(payload: object) -> BrowserWindow | None:
    if not isinstance(payload, dict):
        return None
    window_id = _int(payload.get("id"), 0, 2**63 - 1)
    if window_id is None:
        return None
    focused = payload.get("focused")
    incognito = payload.get("incognito")
    if not isinstance(focused, bool) or not isinstance(incognito, bool):
        return None
    state = payload.get("state")
    if state is not None and (not isinstance(state, str) or len(state) > 32):
        return None
    return BrowserWindow(
        id=window_id,
        focused=focused,
        incognito=incognito,
        state=state,
        left=_optional_int(payload.get("left"), -1_000_000, 1_000_000),
        top=_optional_int(payload.get("top"), -1_000_000, 1_000_000),
        width=_optional_int(payload.get("width"), 1, 100_000),
        height=_optional_int(payload.get("height"), 1, 100_000),
    )


def _tab(payload: object, window_id: int) -> BridgeTab | None:
    if not isinstance(payload, dict):
        return None
    tab_id = _int(payload.get("id"), 0, 2**63 - 1)
    tab_window = _int(payload.get("windowId"), 0, 2**63 - 1)
    url = _text(payload.get("url"), MAX_URL_CHARS)
    domain = _text(payload.get("domain"), MAX_DOMAIN_CHARS)
    title = _text(payload.get("title"), MAX_TITLE_CHARS)
    if tab_id is None or tab_window is None or tab_window != window_id:
        return None
    if url is None or domain is None or title is None:
        return None
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    normalized = normalize_domain(url)
    if not normalized or normalized.casefold() != domain.removeprefix("www.").casefold():
        return None
    return BridgeTab(id=tab_id, window_id=tab_window, url=url, domain=normalized, title=title)


def parse_bridge_snapshot(
    payload: object,
    *,
    now_epoch_ms: int | None = None,
    expected_pid: int | None = None,
) -> BridgeSnapshot | None:
    """Strictly parse one host-written snapshot; None on any disagreement."""
    if not isinstance(payload, dict):
        return None
    sequence = _int(payload.get("sequence"), 1, 2**63 - 1)
    received = _int(payload.get("receivedAtEpochMs"), 1, 2**63 - 1)
    browser_pid = _int(payload.get("browserPid"), 2, 2**31 - 1)
    start_time = payload.get("browserStartTime")
    if start_time is not None:
        start_time = _int(start_time, 0, 2**63 - 1)
        if start_time is None:
            return None
    family = payload.get("browserFamily")
    if family not in ("chromium", "firefox"):
        return None
    product = payload.get("product")
    if product is not None and (not isinstance(product, str) or len(product) > 64):
        return None
    session = payload.get("session")
    if session is not None and (not isinstance(session, str) or len(session) > 64):
        return None
    window = _window(payload.get("window"))
    if sequence is None or received is None or browser_pid is None or window is None:
        return None
    if expected_pid is not None and browser_pid != expected_pid:
        return None
    now = now_epoch_ms if now_epoch_ms is not None else int(datetime.now(timezone.utc).timestamp() * 1000)
    age_seconds = (now - received) / 1000.0
    if age_seconds > MAX_AGE_SECONDS or age_seconds < -MAX_FUTURE_SECONDS:
        return None
    private = payload.get("private") is True
    if private:
        if payload.get("tab") is not None or not window.incognito:
            return None
        return BridgeSnapshot(
            sequence=sequence, received_at_epoch_ms=received, browser_pid=browser_pid,
            browser_start_time=start_time, browser_family=family, window=window,
            tab=None, private=True, product=product, session=session,
        )
    if window.incognito:
        # A normal message from an incognito window would carry private data.
        return None
    tab = _tab(payload.get("tab"), window.id)
    if tab is None:
        return None
    return BridgeSnapshot(
        sequence=sequence, received_at_epoch_ms=received, browser_pid=browser_pid,
        browser_start_time=start_time, browser_family=family, window=window,
        tab=tab, private=False, product=product, session=session,
    )


def bridge_directory(env: Mapping[str, str] | None = None) -> Path | None:
    """The host's bridge directory: override, XDG runtime, then XDG state."""
    values = os.environ if env is None else env
    override = values.get("DRIFTY_BROWSER_BRIDGE_DIR")
    if override:
        return Path(override)
    runtime = values.get("XDG_RUNTIME_DIR")
    if runtime and Path(runtime).is_absolute():
        return Path(runtime) / "drifty" / "browser-bridge"
    state = values.get("XDG_STATE_HOME")
    if state and Path(state).is_absolute():
        return Path(state) / "drifty" / "browser-bridge"
    home = values.get("HOME")
    if home and Path(home).is_absolute():
        return Path(home) / ".local" / "state" / "drifty" / "browser-bridge"
    return None


def load_bridge_snapshots(
    directory: Path | None = None,
    *,
    now_epoch_ms: int | None = None,
) -> dict[int, BridgeSnapshot]:
    """Fresh, valid snapshots by browser PID. Unreadable files are ignored."""
    root = directory or bridge_directory()
    if root is None:
        return {}
    try:
        entries = list(root.iterdir())
    except OSError:
        return {}
    snapshots: dict[int, BridgeSnapshot] = {}
    for path in entries:
        if path.suffix != ".json" or not path.stem.isdigit():
            continue
        expected_pid = int(path.stem)
        try:
            info = path.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode):  # regular file, never a symlink
            continue
        if info.st_uid != os.getuid() or info.st_size > MAX_SNAPSHOT_BYTES:
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError):
            continue
        snapshot = parse_bridge_snapshot(
            payload, now_epoch_ms=now_epoch_ms, expected_pid=expected_pid
        )
        if snapshot is None:
            continue
        previous = snapshots.get(snapshot.browser_pid)
        if previous is None or snapshot.sequence > previous.sequence:
            snapshots[snapshot.browser_pid] = snapshot
    return snapshots


def exe_family(executable: str | None) -> str | None:
    name = Path(executable).name.lower() if executable else ""
    if name in _CHROMIUM_EXES:
        return "chromium"
    if name in _FIREFOX_EXES:
        return "firefox"
    return None


def _ancestors(pid: int, identities: Mapping[int, ProcessIdentity]) -> list[int]:
    chain = [pid]
    current = pid
    for _ in range(16):
        identity = identities.get(current)
        if identity is None or identity.parent_pid is None or identity.parent_pid <= 1:
            break
        current = identity.parent_pid
        if current in chain:
            break
        chain.append(current)
    return chain


def process_related(
    window_pid: int,
    browser_pid: int,
    *,
    identities: Mapping[int, ProcessIdentity] | None = None,
    browser_start_time: int | None = None,
) -> bool:
    """Whether the focused window belongs to this browser process tree."""
    if window_pid <= 1 or browser_pid <= 1:
        return False
    reader = (lambda pid: identities.get(pid)) if identities is not None else read_process_identity
    chain = _ancestors(window_pid, _IdentityMap(reader))
    if browser_pid not in chain:
        return False
    browser_identity = reader(browser_pid)
    if browser_identity is None:
        return False
    if browser_identity.uid is not None and browser_identity.uid != os.getuid():
        return False
    if (
        browser_start_time is not None
        and browser_identity.start_time is not None
        and browser_identity.start_time != browser_start_time
    ):
        return False
    return True


class _IdentityMap(Mapping[int, ProcessIdentity]):
    """Mapping-shaped view over a lazy /proc reader for _ancestors."""

    def __init__(self, reader: Callable[[int], ProcessIdentity | None]) -> None:
        self._reader = reader

    def __getitem__(self, pid: int) -> ProcessIdentity:
        identity = self._reader(pid)
        if identity is None:
            raise KeyError(pid)
        return identity

    def __iter__(self):
        return iter(())

    def __len__(self) -> int:
        return 0


def _normalize_title(value: str) -> str:
    return " ".join(value.split()).casefold()


def title_matches(window_title: str | None, tab_title: str, product: str | None = None) -> bool:
    """The OS title is the tab title, optionally plus the browser product name."""
    if not window_title:
        return False
    window = _normalize_title(window_title)
    tab = _normalize_title(tab_title)
    if not tab:
        return False
    if window == tab:
        return True
    for separator in (" - ", " — ", " – "):
        prefix = tab + separator
        if not window.startswith(prefix):
            continue
        remainder = window[len(prefix):]
        # The remainder is the browser/product suffix, never another title
        # component: "Docs - extra - Firefox" is a different page called
        # "Docs - extra", not the tab "Docs".
        if not remainder or len(remainder) > 64:
            return False
        if any(other in remainder for other in (" - ", " — ", " – ")):
            return False
        product_token = (product or "").split("-")[0].casefold()
        candidates = {
            "chrome", "chromium", "brave", "firefox", "zen", "librewolf", "floorp",
            "waterfox", "edge", "vivaldi", "opera", "whale", "mozilla", "browser",
        }
        if product_token:
            candidates.add(product_token)
        return any(token in remainder for token in candidates)
    return False


def bounds_match(
    os_window: OsWindow,
    browser_window: BrowserWindow,
    *,
    use_position: bool,
) -> bool | None:
    """True/False when comparable, None when either side lacks the data.

    Size is compared whenever both report it. Position is only meaningful on
    X11; Wayland does not tell clients where their window is.
    """
    comparisons: list[tuple[int, int]] = []
    if os_window.width is not None and browser_window.width is not None:
        comparisons.append((os_window.width, browser_window.width))
    if os_window.height is not None and browser_window.height is not None:
        comparisons.append((os_window.height, browser_window.height))
    if use_position:
        if os_window.left is not None and browser_window.left is not None:
            comparisons.append((os_window.left, browser_window.left))
        if os_window.top is not None and browser_window.top is not None:
            comparisons.append((os_window.top, browser_window.top))
    if not comparisons:
        return None
    return all(abs(left - right) <= BOUNDS_TOLERANCE_PX for left, right in comparisons)


class AssociationCache:
    """Learned browser-window ↔ OS-window links for this tracker process."""

    def __init__(self, limit: int = _CACHE_LIMIT) -> None:
        self._limit = limit
        self._entries: dict[tuple[int, int | None, str | None, int], str] = {}

    @staticmethod
    def key(snapshot: BridgeSnapshot) -> tuple[int, int | None, str | None, int]:
        return (
            snapshot.browser_pid,
            snapshot.browser_start_time,
            snapshot.session,
            snapshot.window.id if snapshot.tab is None else snapshot.tab.window_id,
        )

    def remember(self, snapshot: BridgeSnapshot, os_window_id: str) -> None:
        key = self.key(snapshot)
        self._entries.pop(key, None)
        self._entries[key] = os_window_id
        while len(self._entries) > self._limit:
            self._entries.pop(next(iter(self._entries)))

    def lookup(self, snapshot: BridgeSnapshot) -> str | None:
        return self._entries.get(self.key(snapshot))


def _best_snapshot(
    window_pid: int,
    snapshots: Mapping[int, BridgeSnapshot],
    identities: Mapping[int, ProcessIdentity] | None,
) -> BridgeSnapshot | None:
    exact = snapshots.get(window_pid)
    if exact is not None and process_related(
        window_pid, exact.browser_pid, identities=identities,
        browser_start_time=exact.browser_start_time,
    ):
        return exact
    reader = (lambda pid: identities.get(pid)) if identities is not None else read_process_identity
    for ancestor in _ancestors(window_pid, _IdentityMap(reader)):
        snapshot = snapshots.get(ancestor)
        if snapshot is not None and process_related(
            window_pid, snapshot.browser_pid, identities=identities,
            browser_start_time=snapshot.browser_start_time,
        ):
            return snapshot
    return None


def associate_browser(
    *,
    window_class: str,
    window_title: str | None,
    window_pid: int | None,
    window_id: str | None,
    window_bounds: tuple[int, int, int, int] | None,
    browser_name: str,
    snapshots: Mapping[int, BridgeSnapshot],
    windows_for_pid: Callable[[int], Iterable[OsWindow] | None],
    cache: AssociationCache | None = None,
    now_epoch_ms: int | None = None,
    identities: Mapping[int, ProcessIdentity] | None = None,
    position_is_global: bool = False,
) -> BrowserAssociation | None:
    """Return proven browser context for this focused window, or None."""
    del now_epoch_ms  # freshness was enforced while parsing
    if not window_class or not window_pid or not window_id or not snapshots:
        return None
    snapshot = _best_snapshot(window_pid, snapshots, identities)
    if snapshot is None or not snapshot.window.focused:
        return None
    browser_identity = (
        identities.get(snapshot.browser_pid) if identities is not None
        else read_process_identity(snapshot.browser_pid)
    )
    if browser_identity is None:
        return None
    family = exe_family(browser_identity.exe_path)
    if family is not None and family != snapshot.browser_family:
        return None

    if snapshot.private:
        return BrowserAssociation(
            metadata=BrowserMetadata(
                browser_name=browser_name,
                match_state="linux-bridge-private",
                browser_automation_status="granted",
                private_window=True,
            ),
            private=True,
            confidence=0.8,
        )

    tab = snapshot.tab
    if tab is None or not title_matches(window_title, tab.title, snapshot.product):
        return None
    focused_os = OsWindow(
        window_id=window_id,
        title=window_title,
        pid=window_pid,
        width=window_bounds[2] if window_bounds else None,
        height=window_bounds[3] if window_bounds else None,
        left=window_bounds[0] if window_bounds else None,
        top=window_bounds[1] if window_bounds else None,
    )
    margin = bounds_match(focused_os, snapshot.window, use_position=position_is_global)
    if margin is False:
        return None
    candidates = windows_for_pid(snapshot.browser_pid)
    if candidates is None:
        # Without the full window list, ambiguity cannot be ruled out.
        return None
    matching = [
        candidate
        for candidate in candidates
        if title_matches(candidate.title, tab.title, snapshot.product)
        and bounds_match(candidate, snapshot.window, use_position=position_is_global) is not False
    ]
    if not any(candidate.window_id == window_id for candidate in matching):
        return None
    if len(matching) == 1:
        if cache is not None:
            cache.remember(snapshot, window_id)
        confidence = 0.8
    else:
        learned = cache.lookup(snapshot) if cache is not None else None
        if learned != window_id:
            return None
        confidence = 0.7
    return BrowserAssociation(
        metadata=BrowserMetadata(
            browser_name=browser_name,
            site_domain=tab.domain,
            site_title=tab.title,
            site_url=tab.url,
            youtube_video_id=youtube_ids(tab.url)[0],
            youtube_playlist_id=youtube_ids(tab.url)[1],
            youtube_is_shorts=youtube_ids(tab.url)[2],
            match_state="linux-bridge-window",
            browser_automation_status="granted",
            private_window=False,
        ),
        private=False,
        confidence=confidence,
    )
