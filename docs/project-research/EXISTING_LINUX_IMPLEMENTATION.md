# Existing Linux Implementation

**Inventory date:** 2026-12-18.
**Verdict up front:** substantial, well-tested Linux work exists. It was developed in a
separate checkout and, on 2026-12-18, was imported into the primary repository as branch
`agent/linux-portability`; the original `pr/linux-*` branches remain untouched in
`/home/arch/Projects/StayCool/drifty`. It covers the Tauri shell, session boundaries and a
two-backend capture path (Hyprland + X11) plus a browser bridge. It does not yet reach
cross-desktop or browser-window-accurate parity.

> **Integration update (2026-12-18):** `agent/linux-portability` starts at the old stack tip
> `5d561155` and merges current `origin/main`. The history below is preserved; references to
> "the stack" mean the content now on that branch.

---

## 1. Where the work is

| Checkout | Branch | HEAD | State |
| --- | --- | --- | --- |
| `/home/arch/Projects/drifty` (the repository this knowledge base describes) | `agent/linux-portability` | stack tip + merge of `origin/main` | implementation branch; `main` itself has no Linux work |
| `/home/arch/Projects/StayCool/drifty` | `pr/linux-browser-extension` | `5d561155` | clean except untracked `docs/` (the three prior audit documents) |
| `/home/arch/Projects/StayCool/drifty-linux-proof-packaging` | `feat/linux-browser-proof-packaging` | `4ef28ebc` | clean worktree of the same repository |

Evidence: `git status --short --branch`, `git branch -a -vv`, `git worktree list` in both
locations.

### No Linux work on `main` in the primary checkout

- No local or remote branch matching `linux|hypr|wayland|x11|browser-bridge|proof|native`
  exists in `/home/arch/Projects/drifty` except unrelated browser/native codex branches.
- `git log --all -S'hyprland' -- .` returns nothing.
- `git log --all -S'drifty-browser-proof' -- .` returns nothing.
- 3,632 commits are reachable in that checkout; none add a Linux capture module.
- The only Linux-related code there is upstream Tauri/Tao/Wry vendor code under
  `src-tauri/vendor`, plus two incidental `cfg(target_os = "linux")` call sites in
  `src-tauri/src/commands/managed_ai/runtime/process.rs:650` and
  `src-tauri/crates/screen-context-core/src/retention_clock.rs:168`.

Conclusion: the brief's premise is correct, but the work is not in this repository's refs.
It is in the sibling checkout.

### Base relationship

The Linux stack is based on `f89940a6`, which is `origin/main` in the StayCool checkout.
The local `main` in that checkout (`414b8f90`) is 23 commits behind its own `origin/main`.
The checkout used for this research has an older `origin/main` ref (`414b8f90`). This is a
stale-ref difference between clones, not a Linux branch being 23 commits behind: the stack
contains the newer upstream commits.

---

## 2. Branch stack and dependency graph

Each `pr/*` branch is a single-reviewable PR stacked on the previous one. Do not merge them
as one change.

```mermaid
flowchart TB
  M["origin/main f89940a6<br/>(23 commits ahead of the older local main)"]
  M --> A["pr/linux-capture-backend 399f646d<br/>Linux capture platform + Hyprland/X11 + tests"]
  A --> B["pr/capture-boundaries 19681ea1<br/>idle + lock + suspend"]
  B --> C["pr/browser-history a54b982a<br/>Linux history profile roots"]
  C --> D["pr/keyring-linux 5c71412b<br/>Secret Service credential storage"]
  D --> E["pr/tauri-linux-base abff196f<br/>/proc meminfo + capabilities + Tao guard"]
  E --> F["pr/linux-pet-layer-shell 4bbbce39<br/>Wayland layer shell, pet/companion windows, Hyprland workspace follow"]
  F --> G["pr/xdg-autostart 27ec6c9a<br/>XDG autostart"]
  G --> H["pr/linux-notifications c59059e8<br/>notification click path"]
  H --> I["pr/linux-native-messaging 7ff0427b<br/>browser host Linux manifests"]
  I --> J["pr/linux-browser-proof 4ef28ebc<br/>Rust bridge proof + snapshot use"]
  J --> K["pr/linux-browser-extension 5d561155<br/>local-only extension + Zen/Brave manifests"]
  J -. same commit .-> P["feat/linux-browser-proof-packaging<br/>worktree 4ef28ebc"]
  M --> H2["feat/linux-hyprland-support 5b8084a5<br/>older umbrella branch"]
```

Verified with `git log --graph --oneline --decorate --all` and
`git merge-base --is-ancestor` relationships in the StayCool checkout.

### Commit sequence (first-parent chain, oldest first)

| Commit | What it adds |
| --- | --- |
| `f96cf63a` | Recognizes Linux as a capture platform in the tracker. |
| `399f646d` | `linux_workspace.py`: Hyprland via `hyprctl`, X11 via EWMH/libX11 ctypes, snapshot mapping, lock probe, tests. |
| `bed0bb16` | Linux idle reader: XScreenSaver on X11; `org.freedesktop.ScreenSaver.GetSessionIdleTime` via `gdbus` on Wayland. |
| `ac9e32b7` | Locked session is a capture boundary (logind `LockedHint`). |
| `19681ea1` | Suspend detection via `CLOCK_BOOTTIME` on Linux (fills sleep gaps honestly). |
| `a54b982a` | Linux profile roots for the browser-history fallback/import. |
| `5c71412b` | Secret Service credential storage (`keyring` `sync-secret-service` + `crypto-rust`), Linux key-store modules. |
| `56c6a490` | Machine memory from `/proc/meminfo`. |
| `75f0ab70` | Tauri capabilities enabled for Linux. |
| `abff196f` | Tao Linux cursor-ignore guard for an unrealized window (vendored patch). |
| `26c06161` ... `4bbbce39` | ~20 pet/companion/watcher commits: Wayland layer shell, input shape, drag handling, workspace follow on Hyprland, browser front-tab close, fullscreen/monitor follow. |
| `27ec6c9a` | XDG autostart entry (`~/.config/autostart/so.drifty.desktop`), ownership-checked. |
| `c59059e8` | Linux notification click reporting through the native path. |
| `7ff0427b` | `drifty-browser-host` builds on Linux and installs/removes native-messaging manifests for Firefox, Chrome, Chromium, Brave. |
| `2ec87c5a` | `drifty-browser-proof.rs` + `linux_browser_proof.py`: title/family/exe/freshness proof of the bridge tab. |
| `4ef28ebc` | `linux_workspace` uses a proven bridge tab to fill site fields. |
| `10adc067` | `extensions/browser-bridge` local-only WebExtension (Chromium + Firefox manifests, tests). |
| `5d561155` | Host manifest registration for Zen and Brave. |

Total content delta from `main` (three-dot diff): **195 files, 10,026 insertions,
641 deletions** - including the pet/layer-shell work, the browser bridge and tests.

---

## 3. Linux source files added

### Tracker (Python)

| File | Lines | Purpose |
| --- | ---: | --- |
| `services/tracker-python/app/tracker/linux_workspace.py` | 411 | Foreground capture: Hyprland (`hyprctl -j activewindow`) or X11 EWMH; lock probe; snapshot assembly; browser proof wiring. |
| `services/tracker-python/app/tracker/linux_browser_proof.py` | 138 | Runs `drifty-browser-proof`, validates its JSON, maps to `BrowserMetadata`. |
| `services/tracker-python/app/tracker/linux_browser_history.py` | 74 | XDG/homedir profile root table for the history fallback. |
| `services/tracker-python/app/tracker/idle.py` (+114) | - | Linux idle readers (X11 MIT-SCREEN-SAVER; ScreenSaver D-Bus). |
| `services/tracker-python/app/tracker/platform_workspace.py` (+5) | - | Linux dispatch. |
| `services/tracker-python/app/tracker/capture_contract.py` (+6) | - | `LINUX_SESSION_LOCKED` and Linux capture sources. |
| `services/tracker-python/app/main.py` (+39) | - | `CLOCK_BOOTTIME` sleep-gap path and related plumbing. |

Production Rust additions include `src-tauri/src/bin/drifty-browser-proof.rs` (802 lines),
`drifty-browser-host.rs` (+350), `commands/pet_layer_shell.rs` (211),
`commands/pet_workspace_follow.rs` (245), `commands/pet_panel.rs` (+438),
`commands/aux_layer_shell.rs` (106), `commands/extreme_nudge/browser_tabs/linux.rs` (301),
plus Linux key stores for OpenRouter and custom endpoints.

### Extension

`extensions/browser-bridge/`: `manifest.json`, `manifest-firefox.json`, `background.js`
(168 lines), README, and two Node test files. Permissions are only `tabs` and
`nativeMessaging`; there are no host permissions, content scripts, network calls or
analytics.

---

## 4. Current Linux architecture (branch stack)

```mermaid
flowchart LR
  Ext["Browser extension<br/>active tab + windowId"] -->|native messaging stdio| Host["drifty-browser-host<br/>Rust"]
  Host -->|atomic JSON| Snap["~/.local/state/drifty/browser-bridge/active-tab.json"]
  Snap --> Proof["drifty-browser-proof<br/>Rust"]
  Win["hyprctl activewindow / X11 EWMH"] --> Py["linux_workspace.py"]
  Proof --> Py
  Py --> Tracker["Snapshot → SQLite"]
```

- **Capture:** Hyprland if `HYPRLAND_INSTANCE_SIGNATURE` is set, else X11 if `DISPLAY` is set,
  else unavailable (`linux_workspace.py:74-81`).
- **Identity:** app name from Hyprland `class`/`initialClass` or X11 `WM_CLASS`; PID from the
  compositor or `_NET_WM_PID`; title from the compositor or `_NET_WM_NAME`. `bundle_id` is
  never set.
- **Browser context:** only when the window class is in a static browser-name table
  (`linux_workspace.py:52-71`). The extension publishes the active http(s) tab; the host
  writes one global snapshot; the proof accepts it when product family, `/proc/<pid>/exe`
  family, freshness, URL/domain and an exact title/suffix relation all agree.
- **Private windows:** no signal. The extension does not send incognito state, and the
  snapshot has no `private_window`.
- **Policy:** lock boundary works through logind; schedule and exclusions are shared code;
  private-window policy has nothing to act on.
- **Tauri:** Linux capabilities, layer-shell windows, autostart, notifications, Secret
  Service credentials.

---

## 5. Verified findings from this audit

The three prior documents in the StayCool checkout (`cross-platform-parity-audit.md`,
`browser-association-review.md`, `next-implementation-plan.md`) already identified many
issues. The following were independently re-checked here, including on a live Hyprland
0.57.2 session.

### 5.1 Correct and worth keeping

- **X11 EWMH reader** uses `_NET_ACTIVE_WINDOW`, `WM_CLASS` (class, not instance),
  `_NET_WM_NAME`, `_NET_WM_PID`, and reads format-32 values as C `long`
  (`linux_workspace.py:147-287`). This is the correct X11 approach and needs no third-party
  library.
- **Lock boundary** treats logind `LockedHint` as a tri-state and refuses to invent "unlocked"
  from a failed probe (`linux_workspace.py:344-381`).
- **Sleep gap** uses `CLOCK_BOOTTIME`, which counts through suspend
  (`main.py`, Linux branch of `_mac_capture_continuity_tick`). This is the right clock.
- **Fail-closed browser proof:** missing helper, malformed output, mismatched window echo,
  URL/domain disagreement and stale snapshot all yield no site context, never a guess
  (`linux_browser_proof.py:56-122`).
- **Atomic snapshot write** in the host, with clear-on-disconnect.
- **Manifest ownership check:** refuses to overwrite a manifest that points at another
  executable.
- **XDG autostart, Secret Service credentials, Linux capabilities** are the right
  user-level mechanisms and follow the platform specs.
- **Extension is genuinely local-only:** two permissions, no network access, no content
  scripts.

### 5.2 Defects and gaps (verified in code and/or on this machine)

| # | Finding | Evidence |
| --- | --- | --- |
| 1 | **X11 is selected under Wayland whenever `DISPLAY` exists.** On GNOME/KDE Wayland (and any Wayland session with XWayland), `select_backend` returns `x11` because it only checks `HYPRLAND_INSTANCE_SIGNATURE` first. It then sees only XWayland windows and attributes native Wayland apps wrongly. | `linux_workspace.py:74-81`; live check on Hyprland: `_NET_ACTIVE_WINDOW` = `0x0` while native Wayland windows were focused. |
| 2 | **Idle detection is unavailable on Hyprland even though a ScreenSaver service exists.** `hypridle` owns `org.freedesktop.ScreenSaver` but implements only `GetActive`, `Inhibit`, `UnInhibit` - not `GetSessionIdleTime`. The reader therefore returns `-1` → `None`, and the engagement policy treats unknown idle as interactive, so an unattended machine records continuously. | Live `gdbus introspect` on this machine; `idle.py:123-240`; `engagement_policy.py:46-47`. |
| 3 | **Hyprland can report no active window** even during an active session (empty workspace, layer surface). `hyprctl -j activewindow` returned `{}` and `hyprctl activewindow` returned `Invalid` here. The branch handles it as a capture error, which is correct, but it must remain a gap and never reuse the previous app. | Live run; `linux_workspace.py:103-144`. |
| 4 | **Browser association is title/family/exe only.** No OS window ID, no extension window ID comparison, no bounds, no browser PID lineage, no private state. Two same-titled windows of the same product can collide. | `drifty-browser-proof.rs:379-438`; prior `browser-association-review.md`. |
| 5 | **No final identity re-check after the proof.** Python reads the focused window, then calls the helper; focus can change during the call. The helper echoes the args it was given, so it cannot detect that the window is no longer focused. | `linux_workspace.py:384-404`; `linux_browser_proof.py:71-106`. |
| 6 | **No stable app identity.** `bundle_id` is always `None`; app name is the raw window class. Desktop entries, Flatpak/Snap IDs, icons and canonical names are unused. | `linux_workspace.py:290-341`. |
| 7 | **No private-window signal or policy.** | Extension and snapshot schema. |
| 8 | **No GNOME, KDE, Sway, niri or generic wlroots backend.** Only Hyprland and X11. | `select_backend`. |
| 9 | **Helper packaging missing.** `drifty-browser-proof` is found only via env, PATH or a source `target/` directory; no Tauri resource wiring. | `linux_browser_proof.py:31-46`; `tauri.conf.json` has no Linux resources. |
| 10 | **Extension install is developer-only.** Unpacked Chromium extension; temporary Firefox add-on; no store/signing; no UX. | `extensions/browser-bridge/README.md`. |
| 11 | **Bridge snapshot permissions are umask-dependent.** No 0700 directory / 0600 file enforcement. | `drifty-browser-host.rs` write path; prior audit. |
| 12 | **No Flatpak/Snap profile or native-messaging support.** | `linux_browser_history.py:14-17` says so explicitly. |
| 13 | **No app icons on Linux.** Native icon code is macOS/Windows only. | `src-tauri/src/app_icons.rs`, `app_icons/windows.rs`. |
| 14 | **No Linux CI.** The only Ubuntu CI job is web typecheck/lint/tests. | `.github/workflows/ci.yml`. |
| 15 | **No real end-to-end test.** All Linux tests use fakes or mocked browser APIs. | Test inventory below. |

### 5.3 What the tests actually prove

- **59 Linux Python tests pass** (`test_linux_workspace`, `test_linux_browser_proof`,
  `test_linux_idle`, `test_linux_browser_history`), run with
  `PYTHONPATH=services/tracker-python python3 -m unittest discover -s services/tracker-python/tests -p 'test_linux_*.py'`.
  They prove parsing, backend selection, snapshot mapping, lock tri-state, proof validation
  and path tables against synthetic inputs. They do not run a compositor or a browser.
- **Rust proof tests** cover title/suffix matching, family mismatch, stale/future snapshots,
  domain mismatch, non-http URLs, unknown classes, Hyprland parsing and XDG path rules.
- **Rust host tests** (12) cover manifest paths/ownership, sequence handling, command files.
- **Extension tests** (10) run `background.js` in a VM with mocked `chrome` APIs and a mocked
  native port; they prove message shape and command handling, not a real browser connection.
- **Not covered:** extension → native host → snapshot file → proof → `current_snapshot()` in
  one real run; multi-window disambiguation; rapid tab switching; browser restart; manifest
  installation in a real profile; packaged helper discovery.

### 5.4 Linux blockers on `main` that this stack fixes

The Tauri shell on `main` is not merely "unsupported" on Linux; several paths do not compile or run. The stack addresses most of them:

| Blocker on `main` | Evidence on `main` | What the stack does |
| --- | --- | --- |
| `keyring` has no Linux backend | `src-tauri/Cargo.toml` enables only `apple-native`/`windows-native`; on Linux keyring falls back to a non-persistent mock | `5c71412b` adds `sync-secret-service` + `crypto-rust` |
| Missing Linux key-store modules (compile errors) | `openrouter_key_store/mod.rs`, `custom_endpoint_key_store/mod.rs`, `commands/analysis_credentials.rs` have macOS/Windows-only bodies | Adds `linux.rs` implementations and extends the cfg gates |
| Screen-context key store gated away from Linux | `crates/screen-context-core/src/key_store.rs` `any(macos, windows)` | Extends to Linux with a non-macOS interaction path |
| No active Tauri capability on Linux | Every file in `src-tauri/capabilities/*.json` lists only `macOS`/`windows`; Tauri filters by target | `75f0ab70` adds `"linux"` |
| Open-at-login unsupported | `commands/startup_settings.rs:477-485` returns unsupported | `27ec6c9a` XDG autostart |
| Native notifications unavailable | `commands/native_notifications.rs:346-368` | `c59059e8` adds the Linux path |
| No Linux capture backend | `platform_workspace.py` falls through to macOS | `399f646d` adds Hyprland/X11 |
| Pet/overlay windows are plain GTK windows | No layer-shell implementation | The pet stack adds Wayland layer shell, input shape, workspace follow |

The stack was actually built: `src-tauri/target/debug/drifty` (208 MB, 2026-12-16),
`drifty-browser-host` and `drifty-browser-proof` exist in that checkout.

### 5.5 Blockers that remain after the stack

| Remaining gap | Evidence |
| --- | --- |
| The detached tracker daemon has no owner binding on Linux; an app crash or SIGKILL leaves it running. | `services/tracker-python/app/process_liveness.py:16-26` is unchanged; Rust sets `DRIFTY_TRACKER_APP_PID` only on Windows/macOS (`tracker.rs:2093-2118`). |
| Deep links are not registered on Linux. | Only `repair_windows_deep_link_registration` exists (`src-tauri/src/lib.rs:789-798`); `RunEvent::Opened` is Apple-only (`lib.rs:1019-1024`). |
| The app identifier stays `so.drifty.mac` on Linux, so data/config paths use the macOS identifier. | `src-tauri/tauri.conf.json:5`; the branch only bumps the version. |
| No Linux bundle, updater artifact or release pipeline. | `tauri.conf.json` targets `app`/`dmg`; no `tauri.linux.conf.json`. |
| No Linux desktop CI. | `.github/workflows/ci.yml` has only the Ubuntu web job. |
| Tray may be absent on stock GNOME, while close-to-hide always hides the main window. | `src-tauri/src/lib.rs:1048-1061`; tray needs a StatusNotifier host. |
| Browser proof helper is not bundled; extension install is manual. | `linux_browser_proof.py:31-46`; `extensions/browser-bridge/README.md`. |
| Screen context / Memory is excluded from Linux builds. | `src-tauri/build.rs` + `DRIFTY_SCREEN_CONTEXT_MODE`. |

---

## 6. Keep / redesign / discard

### Keep

- X11 EWMH reader and its pure parsers.
- Hyprland parsing and the `hyprctl` boundary (prefer the direct socket later).
- logind lock tri-state and `CLOCK_BOOTTIME` sleep gap.
- Browser-history root table (extend with Flatpak/Snap).
- Secret Service keyring integration, Tauri capabilities, XDG autostart.
- Manifest installer + ownership checks.
- Extension with only `tabs` + `nativeMessaging`, and its test harness.
- Fail-closed behavior and typed diagnostics.
- The prior audit documents' conservative conclusions.

### Redesign

- **Backend selection** must be based on `XDG_SESSION_TYPE`/`WAYLAND_DISPLAY`, not `DISPLAY`.
- **Browser association**: protocol v2 with browser PID, window ID, tab ID, focused state,
  bounds, incognito, sequence; per-browser-instance snapshot; consumer-side sequence and
  identity checks; bounds/PID/title correlation.
- **Idle**: use a real idle source (`ext-idle-notify-v1` on Wayland, XScreenSaver on X11,
  Mutter IdleMonitor / ScreenSaver D-Bus only when the method actually exists). Never silently
  degrade to "interactive".
- **Identity model**: desktop file ID (or Flatpak/Snap ID) in `bundle_id`; desktop `Name`;
  icon lookup; `/proc` start time; exe path fallback.
- **Multi-DE coverage**: GNOME extension, KWin script, Sway/niri adapters.
- **Helper packaging and discovery**; a single Linux helper if possible.
- **Private-window handling** end to end.
- **Final identity re-check** after all optional reads.

### Discard

- Title-only association as *sufficient* proof. Keep it as one corroborating signal.
- A single global `active-tab.json` shared by all browser instances.
- X11 fallback on Wayland sessions.
- Assuming `org.freedesktop.ScreenSaver` implies idle support.
- Treating "extension snapshot fresh" as "extension sender is this window".

---

## 7. Work completed on `agent/linux-portability` (2026-12-18)

The branch imports the stack above (`5d561155`) into the primary repository and merges
current `origin/main`. The original `pr/linux-*` branches stay untouched in the StayCool
checkout. The following milestones were then committed:

| Commit subject | What it adds |
| --- | --- |
| Document the Linux portability research base | The eight documents in `docs/project-research/` |
| Make Linux session selection and app identity honest | Session-type dispatch, `linux_identity.py`, stable `bundle_id`, compositor window ID |
| Make Linux idle detection explicit and capability-checked | Mutter IdleMonitor, ScreenSaver method probing, no fake zero |
| Bind Linux browser context to the focused window with v2 metadata | Extension v2 fields, per-PID host snapshots, `linux_browser.py` association, private flag |
| Add Sway, niri and GNOME window adapters | `linux_sway.py`, `linux_niri.py`, GNOME Shell extension + `linux_gnome.py` |
| Package and test Linux builds | `tauri.linux.conf.json`, Linux app icons, Linux CI jobs |
| Add a Wayland idle helper and honest idle capability reporting | `drifty-linux-idle` (`ext-idle-notify-v1`), opt-in after a live measurement |
| Prefer existing Flatpak and Snap browser history roots | Container profile discovery when the native root is absent |

### Defects fixed on top of the stack

1. **X11 was selected under Wayland whenever `DISPLAY` existed.** Selection now uses the
   session type and `WAYLAND_DISPLAY`; native Wayland focus is never read through XWayland.
2. **Helper discovery had an off-by-one repository root** (`parents[3]` is `services/`).
   Fixed in `idle.py` and the existing `linux_browser_proof.py`.
3. **A ScreenSaver bus name was treated as idle support.** The method is now probed.
4. **The macOS-only zombie process-group test ran on every POSIX system.** It is now
   skipped outside macOS.

### Verification actually run

- Linux Python tests: **151 pass**.
- Full Python suite: **2,236 pass, 150 skipped**.
- Extension tests: **12 pass**.
- Rust host tests: **17 pass**; proof tests: **14 pass**; Linux icon tests: **18 pass**.
- Full Rust lib suite: **986 pass, 35 fail, 20 ignored**. The failures are all in
  managed-AI runtime tests ("llama.cpp managed runtime is not available for linux
  x86_64") and screen-context memory tests that index the empty Linux supported-app list.
  They are platform-availability gaps in features this branch does not change, not
  capture regressions.
- Web suite: **842 files / 8,391 tests pass, 1 skipped**, run with
  `NODE_OPTIONS=--no-experimental-webstorage` because the host's Node 26 experimental
  Web Storage shadows jsdom's `localStorage` (CI pins Node 24).
- The Linux tracker sidecar freezes with PyInstaller 6.22.1 (17 MB onefile) and the Tauri
  app links on Linux with the Linux bundle config.

### Still not implemented

- **KWin/KDE capture.** KWin has no readable active-window D-Bus API; its scripting API can
  only push data outbound. A reliable bridge needs a Drifty-owned D-Bus receiver plus a KWin
  script, and no KDE session was available here to verify it.
- Real-browser end-to-end association, Flatpak/Snap native messaging, GNOME extension
  install UX, page-content context, and screen context/Memory on Linux.
- Idle on Hyprland: measured unreliable (`ext-idle-notify` emitted periodic resumed events
  with no user input on Hyprland 0.57.2), so the helper is opt-in.
