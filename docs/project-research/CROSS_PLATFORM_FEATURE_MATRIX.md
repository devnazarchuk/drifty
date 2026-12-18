# Cross-Platform Feature Matrix

**Baseline:** `main` = `414b8f90`; Linux branch stack = `pr/linux-browser-extension` =
`5d561155` in `/home/arch/Projects/StayCool/drifty`.
**Legend:** the six statuses are used exactly as requested:

- **Verified** - code exists and was exercised by a test or observed on a real system.
- **Implemented but not fully verified** - code exists; tests are mocked, partial or absent.
- **Partially implemented** - some of the feature works on some configurations.
- **Not implemented** - no working implementation.
- **Not applicable** - the concept does not exist on that platform.
- **Fundamentally limited by platform APIs** - no supported API can provide it reliably;
  an honest approximation is the maximum.

> "Linux (main)" is the repository at `/home/arch/Projects/drifty`. "Linux (stack)" is the
> separate branch stack documented in [EXISTING_LINUX_IMPLEMENTATION.md](EXISTING_LINUX_IMPLEMENTATION.md).
> A status in one Linux column says nothing about the other.

---

## A. Foreground capture and identity

| Feature | Windows | macOS | Linux (main) | Linux (stack) | Permission / consent | Feasibility | Evidence / notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Active application/window detection | Verified | Verified | Not implemented | Partially implemented | None for X11; compositor IPC for Wayland | Medium to high, per compositor | Win: `windows_workspace.py:174-186`. Mac: `macos_capture.py:62-110`. Linux stack: `linux_workspace.py:74-144` (Hyprland, X11 only). |
| Window title | Verified | Verified | Not implemented | Partially implemented | None | High | Win `GetWindowTextW`; Mac System Events/AX; Linux `title` / `_NET_WM_NAME`. |
| Foreground process PID | Verified | Verified | Not implemented | Partially implemented | None (same user) | High | Linux: compositor PID or `_NET_WM_PID`; no `/proc` start-time check yet. |
| Executable path / process identity | Verified | Verified (bundle id) | Not implemented | Partially implemented | None | High | Linux uses `/proc/<pid>/exe` only inside the proof helper, not in the snapshot. |
| Stable app identity key (`bundle_id`) | Verified (AUMID or exe path) | Verified (bundle id) | Not implemented | Not implemented | None | High via desktop file ID | `linux_workspace.py:290-341` always sets `bundle_id=None`. |
| App display name | Verified | Verified | Not implemented | Partially implemented | None | High via desktop entries | Linux uses raw `WM_CLASS`/`class`; no `.desktop` `Name`. |
| App icon | Verified | Verified | Not implemented | Not implemented | None | High via icon theme | `src-tauri/src/app_icons.rs` + `app_icons/windows.rs` only. |
| Window geometry | Not used for identity | Used for AX/bounds proof | Not implemented | Not implemented | None | High on X11; size only on Wayland | Extension and compositor both expose bounds; stack does not carry them. |
| Multiple windows of one app | Verified (HWND) | Verified (AX window) | Not implemented | Partially implemented | None | High | Linux stack has no window handle in the snapshot. |
| No focused window is a gap, not the previous app | Verified | Verified | Not implemented | Partially implemented | None | High | Live: `hyprctl -j activewindow` returned `{}` and plain output `Invalid` on this Hyprland session; the stack reports an error, which is correct. |
| Hosted/special windows (UWP, Electron, XWayland) | Verified (UWP unwrap) | Verified (AX quirks) | Not implemented | Not implemented | None | Medium | Linux has Flatpak/Snap/XWayland distinctions; none are modeled. |
| Final identity re-validation after optional reads | Verified | Verified | Not implemented | Not implemented | None | High | `linux_workspace.py:384-404` has no post-proof re-read. |
| Capture source and confidence metadata | Verified | Verified | Not implemented | Partially implemented | None | High | Linux sets source `hyprland`/`x11-ewmh`, confidence 0.8 only for bridge proof. |
| Session lock boundary | Verified | Not implemented (no explicit lock boundary) | Not implemented | Implemented but not fully verified | None | High | `linux_workspace.py:344-381` via logind `LockedHint`. |

---

## B. Browser context

| Feature | Windows | macOS | Linux (main) | Linux (stack) | Permission / consent | Feasibility | Evidence / notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Browser detection | Verified | Verified | Not implemented | Partially implemented | None | High | Static class table `linux_workspace.py:52-71`; Chrome/Brave/Zen aliases incomplete. |
| Page URL | Verified (UIA Document) | Verified (AppleScript/AX/Swift) | Not implemented | Partially implemented | Browser extension install + private access for private windows | High with extension; low without | Linux stack only via `active-tab.json` proof. |
| Domain | Verified | Verified | Not implemented | Partially implemented | Same | High | Re-derived and cross-checked in proof. |
| Page title | Verified | Verified | Not implemented | Partially implemented | Same | High | Comes from the bridge tab, not the OS window. |
| Tab ID | Not carried to snapshot | Not carried to snapshot | Not implemented | Partially implemented | Same | High | Extension sends `tab.id`; proof ignores it. |
| Browser window ID | Not carried to snapshot | Used by native host (bounds proof) | Not implemented | Partially implemented | Same | High | Extension sends `tab.windowId`; proof ignores it. |
| OS-window association | Verified (HWND-local UIA Document) | Verified (AX window + PID + bounds ±2 px) | Not implemented | Partially implemented | Same | Medium - best-effort correlation | Linux proof uses class + exe family + title suffix; no bounds/PID lineage. See [BROWSER_INTEGRATION.md](BROWSER_INTEGRATION.md). |
| Multiple browser windows | Verified | Verified | Not implemented | Partially implemented | Same | Medium | Global snapshot cannot distinguish same-title windows. |
| Multiple profiles / instances | Verified at OS window level | Verified at OS window level | Not implemented | Partially implemented | Same | Medium | No per-instance snapshot or profile identity. |
| Rapid tab switching freshness | Verified (HWND re-read) | Verified (identity re-check) | Not implemented | Partially implemented | Same | Medium | 5 s age window; no sequence check in consumer. |
| Browser restart / host crash | Handled | Handled | Not implemented | Partially implemented | Same | High | Host clears on EOF; crash leaves stale file capped by age. |
| Private/incognito detection | Partially implemented (browser-specific; Chrome/Brave/Opera often unknown) | Verified | Not implemented | Not implemented | Extension must be allowed in private mode | Fundamentally limited without extension cooperation | Extension APIs expose `incognito` (`tabs.Tab`, `windows.Window`). |
| Private-window capture policy | Verified where detected | Verified | Not implemented | Not implemented | Same | High once signaled | `capture_policy.py:149-155`. |
| Browser-history URL fallback | Not used for foreground attribution | Verified | Not implemented | Partially implemented | Full Disk Access on macOS; none on Linux | Medium | Linux has profile roots but `linux_workspace` never calls it. |
| Browser-history import/backfill | Verified | Verified | Not implemented | Partially implemented | Same | High | `linux_browser_history.py` has no Flatpak/Snap roots. |
| Page content clues (headings/topic) | Implemented but not fully verified | Implemented but not fully verified | Not implemented | Not implemented | Extension content script or AT-SPI | Medium | Linux has neither a DOM collector nor an AT-SPI reader wired. |
| YouTube video/playlist/shorts IDs | Verified | Verified | Not implemented | Partially implemented | Same as URL | High | Proof maps IDs from the proven URL. |
| YouTube metadata enrichment | Verified | Verified | Not implemented | Partially implemented | Network to YouTube | High | Shared code; needs the IDs. |
| Browser availability diagnostics | Verified | Verified | Not implemented | Partially implemented | None | High | Linux has one generic "not captured yet" string. |

---

## C. Engagement, power and privacy

| Feature | Windows | macOS | Linux (main) | Linux (stack) | Permission / consent | Feasibility | Evidence / notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Idle detection | Verified (`GetLastInputInfo`) | Verified (CoreGraphics) | Not implemented | Partially implemented | None | High on X11; medium on Wayland | Stack: XScreenSaver on X11; ScreenSaver D-Bus on Wayland. Live: hypridle lacks `GetSessionIdleTime` → unknown on Hyprland. |
| Passive audio engagement | Not implemented | Implemented but not fully verified | Not implemented | Not implemented | None | Medium via PipeWire/PulseAudio | macOS CoreAudio reader only. |
| Session lock | Verified | Not implemented | Not implemented | Implemented but not fully verified | None | High via logind | Unknown stays "unknown", which currently allows capture. |
| Suspend / sleep gap | Partially implemented (sampling gap) | Verified (`CLOCK_MONOTONIC_RAW`) | Not implemented | Implemented but not fully verified | None | High | Stack uses `CLOCK_BOOTTIME` (`main.py` sleep-gap path). |
| Power/clamshell suppression | Not implemented | Verified (IOKit) | Not implemented | Not implemented | None | Medium via logind/UPower | `power_state.py` returns "always capture" off macOS. |
| Transient system activity (Mission Control / app switcher) | Not implemented | Verified | Not implemented | Not implemented | None | Fundamentally limited on generic Wayland | macOS `CGWindowList`; no cross-desktop Linux equivalent. |
| Recording schedule | Verified (shared) | Verified (shared) | Not implemented (no capture) | Implemented but not fully verified | None | High | `capture_policy.py`. |
| App exclusion | Verified (shared) | Verified (shared) | Partially implemented (names only) | Partially implemented | None | High | Default rules carry macOS bundle IDs; Linux IDs missing. |
| Site exclusion | Verified | Verified | Not implemented | Partially implemented | None | High | Needs `site_domain`/URL. |
| Sensitive-content exclusions (content context) | Verified | Verified | Not implemented | Not implemented | User setting | High | Shared host/path list, no Linux reader. |
| Redaction of excluded activity | Verified | Verified | Not implemented | Implemented but not fully verified | None | High | `app_exclusion.py:125-143`. |

---

## D. Context, classification and projects

| Feature | Windows | macOS | Linux (main) | Linux (stack) | Permission / consent | Feasibility | Evidence / notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Adaptive content context | Implemented but not fully verified | Implemented but not fully verified | Not implemented | Not implemented | None (local derivation) | High once snapshot fields exist | Derives from app/URL/title; no OS API. |
| AI classification | Verified (shared) | Verified (shared) | Not implemented (no capture) | Partially implemented | User's AI connection | High | Shared code is platform-neutral. |
| User classification rules | Verified (shared) | Verified (shared) | Not implemented | Partially implemented | None | High | Rules keyed by app/site; Linux bundle IDs needed. |
| App/site categorization and icons | Verified | Verified | Not implemented | Not implemented | None | High for names, medium for icons | Icon pipeline is native per platform. |
| Project assignment from activity | Verified (shared) | Verified (shared) | Not implemented | Partially implemented | None | High | Depends on recorded rows. |
| Day/insights/calendar presentation | Verified | Verified | Not implemented | Partially implemented | None | High | Frontend is platform-neutral, but Linux gets macOS-style chrome. |

---

## E. Desktop integration, storage and packaging

| Feature | Windows | macOS | Linux (main) | Linux (stack) | Permission / consent | Feasibility | Evidence / notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Tauri desktop app builds and runs | Verified | Verified | Not implemented | Implemented but not fully verified | None | High | Stack: capabilities, layer shell, GTK fixes, Tao patch. |
| System tray | Verified | Verified | Not implemented | Partially implemented | libappindicator | Medium | Wayland trays vary by shell extension. |
| Native notifications | Verified | Verified | Not implemented | Implemented but not fully verified | None | High | Stack adds Linux click path. |
| Open at login | Verified (registry Run key) | Verified (LaunchAgent) | Not implemented | Implemented but not fully verified | None | High | XDG autostart `~/.config/autostart/so.drifty.desktop`. |
| Credential storage | Verified (Credential Manager) | Verified (Keychain) | Not implemented | Implemented but not fully verified | Secret Service daemon | High | `keyring` `sync-secret-service` + `crypto-rust`. |
| Tracker sidecar runtime | Verified | Verified | Not implemented (could run source) | Partially implemented | Python or packaged sidecar | High | No Linux PyInstaller artifact or resource wiring. |
| Linux helper packaging | Not applicable | Not applicable | Not implemented | Not implemented | None | High | `drifty-browser-proof` not bundled. |
| Linux installer | Not applicable | Not applicable | Not implemented | Not implemented | None | High | Tauri supports deb/rpm/AppImage; no config yet. |
| Auto-update | Verified | Verified | Not implemented | Not implemented | None | Medium | Tauri updater on Linux = AppImage only; deb/rpm go through package manager. |
| CI for the target platform | Verified (release rehearsal scripts) | Verified (macOS CI) | Not implemented | Not implemented | None | High | Ubuntu CI runs web tests only. |
| Screen context / Memory capture | Implemented but not fully verified | Implemented but not fully verified | Not implemented | Not implemented | ScreenCast portal consent | Medium; separate epic | Wayland requires the portal + PipeWire. |

---

## Post-implementation status (2026-12-18)

These cells supersede the earlier "Linux (stack)" values after the work on
`agent/linux-portability`. Everything is still fail-closed, and nothing in the browser
row was exercised in a real browser.

| Feature | New Linux (stack) status | Basis |
| --- | --- | --- |
| Foreground app/window capture | Implemented but not fully verified | Hyprland, X11, Sway, niri and a GNOME extension reader; unit tests only for the new adapters |
| Window title | Implemented but not fully verified | Same |
| Process PID + start time | Implemented but not fully verified | `/proc` identity, UID check, start time |
| Executable path / process identity | Implemented but not fully verified | Stored through the identity model |
| Stable app identity (`bundle_id`) | Implemented but not fully verified | Desktop file ID, container ID, or exe path |
| App display name | Implemented but not fully verified | Desktop entry `Name`, then `comm` |
| App icon | Implemented but not fully verified | Desktop entry + icon theme; Rust tests only, UI path not run |
| Window geometry | Implemented but not fully verified | Hyprland/Sway/GNOME report size; X11 position not yet read |
| No focused window is a gap | Implemented but not fully verified | Hyprland `{}`/`Invalid` and Sway/niri no-window replies |
| Final identity re-validation after optional reads | Implemented but not fully verified | The focused window is re-read after association and the URL is discarded if it changed; unit tested, not exercised live |
| Browser page URL | Partially implemented | v2 extension snapshot only; no real browser end-to-end run |
| OS-window association | Partially implemented | PID lineage + bounds + title + uniqueness + learned mapping; no exact handle |
| Multiple browser windows | Partially implemented | Ambiguous cases fail closed; cache resolves learned cases |
| Private/incognito detection | Partially implemented | Positive extension flag only, when the extension is allowed in private windows |
| Private-window capture policy | Partially implemented | `private_window=True` is skipped by default; no real-browser test |
| Browser-history import | Partially implemented | Flatpak/Snap root is used when the native root is absent; only one root is scanned |
| Page content clues | Not implemented | No Linux DOM collector or AT-SPI reader wired |
| Idle detection | Partially implemented | X11, GNOME and KDE paths; Hyprland unavailable by default after a live measurement |
| Session lock | Implemented but not fully verified | logind `LockedHint` |
| Suspend gap | Implemented but not fully verified | `CLOCK_BOOTTIME` |
| Power/clamshell suppression | Not implemented | logind/UPower not wired |
| Transient system activity | Not implemented | No cross-compositor equivalent |
| Tauri app builds/runs | Implemented but not fully verified | The app links on Linux; the GUI was not launched in this session |
| Tray / notifications / autostart / credentials | Implemented but not fully verified (tray: partially) | Branch code and CI-oriented tests; no packaged desktop run |
| Linux installer | Partially implemented | Bundle config and sidecar exist; no installer was produced |
| Auto-update | Not implemented | No Linux update feed; Tauri updates AppImage only |
| Linux CI | Implemented but not fully verified | Jobs added; not yet executed on GitHub |
| Screen context / Memory | Not implemented | Separate portal/PipeWire epic |

## Summary by feature class

| Class | Achievable parity | Inevitable Linux limitation |
| --- | --- | --- |
| App/window identity, storage, classification, policy | Yes | None beyond per-DE adapters. |
| Active window | Yes with per-DE cooperation | GNOME requires a user-installed extension; generic Wayland cannot do it. |
| Browser URL/title/tab/window | Yes with a WebExtension + native host | Exact OS-window ID is not exposed to the extension; association is bounded corroboration. |
| Private browsing | Yes when the extension is allowed in private windows | No reliable detection when it is not. |
| Idle | Yes on X11, GNOME, KDE, wlroots/Hyprland | Needs a real idle protocol/helper; not every compositor exposes one. |
| Transient overlays | No | No cross-compositor window-layer API. |
| Screen capture | Yes through ScreenCast portal | Consent prompt; no silent capture. |
| Auto-update | AppImage only | deb/rpm updates belong to the package manager. |
