# Drifty Project Architecture

**As built at:** `main` = `414b8f90` (the checkout at `/home/arch/Projects/drifty`), 2026-12-18.
**Linux stack described separately in:** [EXISTING_LINUX_IMPLEMENTATION.md](EXISTING_LINUX_IMPLEMENTATION.md).

This document describes the product as a whole, not only the Linux-relevant pieces. It is
deliberately based on code paths rather than README claims.

---

## 1. Product surfaces

Drifty is an automatic time tracker with four user-facing surfaces in this repository:

| Surface | Technology | Where |
| --- | --- | --- |
| Main desktop window | Tauri 2 + React/Vite | `apps/desktop`, `src-tauri` |
| Auxiliary native windows (watcher/companion/pet mode/pet quick controls) | Tauri windows reusing the same frontend bundle | `src-tauri/src/commands/*`, `apps/desktop/src/main.tsx` |
| Background activity tracker | Python 3 sidecar | `services/tracker-python` |
| Agent integration | Markdown skill + CLI/MCP surface | `integrations/skills/drifty`, `services/tracker-python/app/cli` |

The iPhone app, Drifty Cloud (accounts, billing, cloud AI, sync, leaderboard) and the external
memory engine are not in this repository (`README.md:82-86`).

---

## 2. Repository layout

```
apps/desktop            React + Vite UI, Tauri frontend API clients
packages/domain         Shared activity models, time rules, AI prompt building
packages/charts         Chart components
src-tauri               Tauri shell, Rust commands, native macOS/Windows code
  crates/screen-context-core    Screen evidence, OCR, memory plumbing
  crates/screen-activity-helper Native activity reader helper
  windows/native-messaging     Browser bridge host manifests (Windows)
  vendor                      Pinned/patched Tao, Wry, tauri-runtime-wry
services/tracker-python Activity capture, SQLite storage, CLI/MCP, sync
integrations/skills     Read-only agent skill for Drifty records
scripts                 Build, release, QA and Windows rehearsals
.github/workflows       Public CI (ci.yml, cla.yml)
```

---

## 3. Component model

```mermaid
flowchart TB
  subgraph UI["Tauri desktop app (Rust + React)"]
    React["React/Vite WebView"]
    Cmds["Tauri commands<br/>src-tauri/src/commands"]
    Shell["App shell, tray, windows, updater<br/>src-tauri/src/lib.rs"]
  end

  subgraph Tracker["Python tracker sidecar"]
    Serve["serve: JSON request loop<br/>stdin/stdout"]
    Daemon["daemon: 5 s sampling loop"]
    Capture["platform_workspace<br/>macOS / Windows capture"]
    Store["TrackerDatabase<br/>SQLite WAL"]
    Sync["Sync / maintenance / dev signals"]
  end

  subgraph Native["Native helpers"]
    Osa["macOS: osascript + System Events"]
    AX["macOS: chatgpt-session-ax (Swift)"]
    UIA["Windows: PowerShell UIA host"]
    Bridge["Browser bridge host<br/>drifty-browser-host (Rust)"]
    Screen["Screen context core<br/>macOS/Windows capture"]
  end

  React -->|invoke| Cmds
  Cmds -->|stdin/stdout JSON| Serve
  Serve --> Store
  Daemon --> Capture
  Capture --> Osa
  Capture --> AX
  Capture --> UIA
  Capture --> Bridge
  Daemon --> Store
  Serve --> Sync
  Shell --> Cmds
  Cmds --> Screen
  React -->|listen events| Shell
```

### 3.1 Tauri shell (Rust)

- Entry: `src-tauri/src/main.rs` calls `drifty_lib::run()`.
- `src-tauri/src/lib.rs` builds the app (`Builder::default()` at `lib.rs:992`), registers plugins
  (`lib.rs:1149` updater, `lib.rs:1117` snap layout), sets up windows/tray/menus in the `setup`
  hook (`lib.rs:1167`), and declares all commands through `tauri::generate_handler!`.
- The command surface is enumerated in `src-tauri/build.rs:62-314`. This is the authoritative
  list of what the WebView can call. Examples: `tracker_get_status`, `tracker_get_timeline`,
  `tracker_get_current_snapshot`, `screen_context_*`, `pet_mode_*`, `auth_*`.
- Capabilities are per-window JSON files in `src-tauri/capabilities/`. Every file on `main`
  restricts itself to `"macOS"` and `"windows"` platforms, e.g.
  `src-tauri/capabilities/main-window.json:6-9`.
- Platform code is selected with `cfg(target_os = "macos")`, `cfg(windows)` and, rarely,
  `cfg(target_os = "linux")` (only two production call sites on `main`:
  `src-tauri/src/commands/managed_ai/runtime/process.rs:650` and
  `src-tauri/crates/screen-context-core/src/retention_clock.rs:168`).

### 3.2 Python tracker sidecar

- Entry point: `services/tracker-python/app/main.py`.
- Modes (`main.py:3472-3530`): `daemon`, `serve`, one-shot `--request-json`, `sentry-*`, plus
  special native framings (`browser-context-host`, `screen-context-activity-reader-v2`, ...).
- The Tauri app spawns it through `src-tauri/src/tracker.rs`; the frontend never talks to Python
  directly (verified in the frontend map: all access goes through `tracker_*` Tauri commands).
- Runtime resolution: packaged sidecar is preferred; source Python is allowed only in debug
  builds (`tracker.rs:2202-2369`, `2329-2369`). Sidecar names follow the Tauri target triple
  (`tracker.rs:2429-2448`). Python is resolved from `DRIFTY_PYTHON_BIN` or `python3`
  (`tracker.rs:2521-2547`).
- The long-lived `serve` process speaks a JSON envelope over stdin/stdout
  (`{"command": ..., "payload": ...}` → `{"ok": ..., "data": ..., "error": ...}`) and is reused
  by the app (`tracker.rs:1451-1520`).

### 3.3 Sampling loop

`_daemon_tick` (`main.py:2868-3013`) is the heart of tracking:

1. Check that capture is still allowed (app alive, not pausing/quitting).
2. Read power state (`current_power_state`, `main.py:2886`) and suppress capture on
   sleep/clamshell where the platform reports it.
3. Read idle seconds (`seconds_since_last_input`, `main.py:2893`) and decide engagement
   (interactive vs passive audio lease vs stop) (`engagement_policy.py:29-60`).
4. Capture a platform snapshot (`current_snapshot`, `main.py:2927`) via
   `platform_workspace.current_snapshot`.
5. Discard failed foreground reads as a gap, not as an app (`main.py:2937-2940`).
6. Apply capture policy (private windows, recording schedule) (`capture_policy.py:149-155`).
7. Credit elapsed sample time, detect sleep gaps, and write the segment
   (`db.record_snapshot`, `main.py:2987-2997`).
8. Backfill browser history context and update metadata (`main.py:3008-3012`).

Default cadence is 5 s (`main.py:123`), idle threshold 180 s (`main.py:124`), passive audio
lease 30 min (`main.py:125`).

### 3.4 The Snapshot contract

`services/tracker-python/app/tracker/capture_contract.py:61-96` defines the platform-neutral
record:

- identity: `app_name`, `bundle_id`, `window_title`, `source`
- browser: `browser_name`, `site_domain`, `site_title`, `site_url`, YouTube IDs,
  `site_source`, `capture_confidence`, automation/history diagnostics
- privacy/context: `private_window`, `exclusion_source`, `browser_content_context`,
  `adaptive_content_context`
- engagement/system: `engagement_evidence`, `system_transient_activity`
- capture diagnostics: `frontmost_capture_source`, errors, `window_title_source`

`FrontmostCaptureSource` is a closed literal union (`capture_contract.py:41-50`). A new
platform must extend it rather than mislabel a read.

### 3.5 Storage

`TrackerDatabase` (`services/tracker-python/app/storage/db.py`) owns a SQLite database in WAL
mode. Core table `activity_segments` (`db.py:481-502`) stores one row per merged observation:
start/end/duration, app identity, window title, site fields, YouTube fields, browser name,
site source, platform, source, confidence, engagement evidence and a raw JSON context blob.
`tracker_meta` stores daemon/capture state. Classification, projects, sync, screen evidence,
browser-history import keys and YouTube metadata have their own tables.

`platform` is a real column: a Windows row labelled `macos` is treated as a data bug
(`capture_platform.py:1-27`, `activity_segment_serialization.py:93`). `capture_platform()`
returns `windows`, `macos`, or `sys.platform` (so `linux` on Linux).

### 3.6 Frontend

From the architecture map of `apps/desktop/src`:

- Two HTML entries: `index.html` (main + auxiliary surfaces) and `auxiliary.html`.
- `main.tsx` resolves the window/surface (`?driftySurface=`, Tauri window label) and mounts
  `App` inside `AuthProvider` (`main.tsx:101-253`).
- `App.tsx` is a ~13.7k-line orchestration component with a hand-rolled navigation history
  stack (`app/navigation.ts:4-89`), not a router library.
- State is React state + Context + module-level `useSyncExternalStore` stores; there is no
  Redux/Zustand/React Query.
- All native access is wrapped in thin clients under `lib/api/` (`trackerClient.ts`,
  `accessibilityClient.ts`, ...), guarded by `isTauriRuntime()` so the UI can also run in a
  plain browser with `?driftyPreview=1`.
- Platform model is `HostPlatform = "macos" | "windows" | "other"`
  (`lib/api/accessibilityClient.ts:12-31`). Linux falls into `"other"` and therefore receives
  macOS-style chrome and assumptions; this is a UX gap, not just a styling detail.

---

## 4. Startup → capture → presentation

```mermaid
sequenceDiagram
  participant OS
  participant App as Tauri app (Rust)
  participant Py as Python tracker
  participant DB as SQLite
  participant UI as React WebView

  OS->>App: launch (single instance, deep links)
  App->>App: setup windows, tray, menu, activation/pause state
  App->>Py: resolve runtime and spawn `serve`
  App->>Py: start_tracking
  Py->>Py: spawn detached `daemon`
  loop every 5 s
    Py->>OS: power / idle / foreground window / browser context
    OS-->>Py: snapshot or typed failure
    Py->>Py: policy, exclusion, identity re-check
    Py->>DB: record_snapshot (merge or new segment)
  end
  UI->>App: invoke tracker_get_timeline / tracker_get_status
  App->>Py: JSON request over serve stdin
  Py->>DB: query
  DB-->>Py: rows
  Py-->>App: JSON envelope
  App-->>UI: normalized payload
```

Presentation is pull-based (commands) plus event-based updates (Tauri events for tray/menu,
companion, pet mode, deep links). Live activity in the sidebar comes from
`CurrentActivitySnapshot` (`features/sidebar/sidebarLiveActivity.ts`), refreshed by the
30 s app refresh and the focused live-tail loop (`App.tsx:5503-5587`).

---

## 5. Platform-specific vs shared

| Concern | Shared | macOS | Windows | Linux (main) |
| --- | --- | --- | --- | --- |
| Snapshot schema, DB, policy, classification, sync | Yes | — | — | — |
| Foreground capture | Interface only | `macos_workspace.py` | `windows_workspace.py` | none (would fall through to macOS) |
| Process identity | Schema field | bundle id + PID | exe path/AUMID + PID | none |
| Browser URL | Schema fields | AppleScript/AX/Swift helper | PowerShell UIA host | none |
| Idle | Engagement policy | Quartz/CoreGraphics | `GetLastInputInfo` | none |
| Power/sleep | Loop and gap logic | IOKit | sampling gap | none |
| Browser history | Matching/scoring | macOS profile roots | Windows profile roots | none |
| Screen context | Core contract | ScreenCaptureKit helper | Windows capture | excluded by build cfg |
| Credentials | keyring API | apple-native | windows-native | no backend on main |
| Packaging | Tauri config | app + dmg | nsis | none |

---

## 6. Build and packaging

- npm workspaces: `apps/desktop`, `packages/*` (`package.json:6-9`).
- Tracker sidecar: `scripts/build-tracker-sidecar.mjs` runs PyInstaller. macOS builds a
  onefile binary; Windows builds a onedir bundle because onefile re-extraction was measured
  at 1.6 s per status call / 17.7 s per start (`build-tracker-sidecar.mjs:31-40`).
- Native helpers are built by `scripts/build-screen-context-release.mjs`,
  `scripts/build-browser-context-host.mjs` (macOS pilot) and `scripts/build-browser-host.mjs`
  (Windows x64 only).
- Tauri config: base `src-tauri/tauri.conf.json` (macOS-oriented, bundle targets `app`/`dmg`,
  identifier `so.drifty.mac`), overridden by `tauri.macos.conf.json` and
  `tauri.windows.conf.json` (identifier `so.drifty.windows`, NSIS, WebView2 download
  bootstrapper). There is no `tauri.linux.conf.json` on `main`.
- CI (`.github/workflows/ci.yml`): web typecheck/lint/tests on `ubuntu-latest`; Python and Rust
  tests on `macos-latest`. No Linux desktop build or test job.

---

## 7. Architecture seams relevant to a new platform

1. `platform_workspace.current_snapshot()` (`platform_workspace.py:14-31`) - the capture dispatch.
2. `capture_contract.Snapshot` and its literal unions - the schema.
3. `capture_platform()` - the stored platform label.
4. `idle.seconds_since_last_input()` - engagement input.
5. `power_state.current_power_state()` - sleep/clamshell suppression.
6. `browser_history._platform_browser_roots()` - history import/fallback.
7. `app_exclusion.DEFAULT_EXCLUDED_APPS` - privacy defaults.
8. `src-tauri/src/tracker.rs` - runtime discovery, process supervision and platform identity.
9. `src-tauri/capabilities/*.json` - what the UI may invoke.
10. `src-tauri/tauri.*.conf.json` - bundle, identifier and resources.

A Linux port must touch all ten, not only the capture module.

---

## 8. Linux portability branch (integration update, 2026-12-18)

`agent/linux-portability` keeps the architecture above and adds a Linux peer to the
macOS/Windows capture modules:

- `platform_workspace.py` dispatches Linux explicitly to `linux_workspace.py`; it never
  falls through to macOS.
- `linux_workspace.py` owns backend selection and snapshot assembly. Backends live in
  `linux_sway.py`, `linux_niri.py` and `linux_gnome.py` (plus the existing Hyprland/X11 code),
  all sharing `OsWindow` from `linux_browser.py`.
- `linux_identity.py` resolves `/proc` process identity, Flatpak/Snap/AppImage IDs and XDG
  desktop entries into the `bundle_id`/`app_name` fields, the Linux analogue of a bundle ID.
- `linux_browser.py` consumes v2 native-messaging snapshots and associates them with the
  focused window; `drifty-browser-host` writes one snapshot per browser process.
- `drifty-linux-idle` is a narrow Rust helper for `ext-idle-notify-v1`; it is opt-in because
  the protocol was measured unreliable on Hyprland 0.57.2.
- `src-tauri/tauri.linux.conf.json` selects identifier `so.drifty.linux` and deb/rpm/AppImage
  bundling. The Linux tracker sidecar freezes successfully with PyInstaller.

KWin remains the only major desktop without a capture path: KWin exposes no readable
active-window D-Bus API, and its scripting API can only push data outbound.

The detailed inventory is in [EXISTING_LINUX_IMPLEMENTATION.md](EXISTING_LINUX_IMPLEMENTATION.md).
