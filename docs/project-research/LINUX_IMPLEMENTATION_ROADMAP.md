# Linux Implementation Roadmap

**Based on:** [EXISTING_LINUX_IMPLEMENTATION.md](EXISTING_LINUX_IMPLEMENTATION.md),
[LINUX_TECHNOLOGY_RESEARCH.md](LINUX_TECHNOLOGY_RESEARCH.md),
[BROWSER_INTEGRATION.md](BROWSER_INTEGRATION.md), 2026-12-18.

**Ordering principle:** technical correctness and data quality first, then coverage, then
optional context, then packaging polish. Each phase is one concern and should be one PR (or a
short stack of PRs). Do not merge the existing stacked branches as one change.

**Complexity:** S = days, M = 1-2 weeks, L = 2-4 weeks, XL = a separate project.

---

## Progress (2026-12-18, `agent/linux-portability`)

| Phase | Status | What is done / what blocks it |
| --- | --- | --- |
| 0 - Integrate the existing stack | Done | Imported at `5d561155` and merged with `origin/main`; original branches untouched. |
| 1 - Session honesty | Done | Session-type dispatch; no X11 under Wayland; no macOS fallthrough; tests. |
| 2 - Linux identity | Done | `/proc` identity, desktop entries, Flatpak/Snap/AppImage IDs, `bundle_id`, display names; tests. |
| 3 - Idle and session boundaries | Partial | X11, GNOME and KDE idle paths; logind lock; `CLOCK_BOOTTIME` sleep gap. Hyprland idle is blocked by measured `ext-idle-notify` noise; power/clamshell suppression not wired. |
| 4 - Browser bridge v2 | Partial | Extension v2, per-PID host snapshots, private flag, conservative association and tests. No real-browser end-to-end run; private access without permission unmeasured. |
| 5 - Desktop coverage | Partial | Hyprland, X11, Sway, niri, GNOME extension. KWin is not implemented: no readable active-window API and no KDE test session. |
| 6 - Packaging and CI | Partial | `tauri.linux.conf.json`, deb/rpm/AppImage targets, sidecar frozen, Linux CI jobs. No installer produced or installed in this environment. |
| 7 - History, metadata, UX | Partial | Linux app icons and Flatpak/Snap history root preference. Multi-root history, Linux exclusion IDs and extension install UX remain. |
| 8 - Page content context | Not started | Needs an extension DOM collector or AT-SPI reader. |
| 9 - Screen context | Not started | Separate portal/PipeWire epic. |

The "Recommended first PR" below was Phase 1; it is complete. The next smallest
high-value PRs are KWin support (needs a KDE session) and a real-browser end-to-end test
of the v2 association.

---

## Phase 0 - Integrate the existing Linux foundation stack

**Objective:** get the existing, reviewed Linux work onto current `main` as separate PRs
without adding new behavior.

**Technical approach:** rebase each `pr/*` branch in dependency order (see
[EXISTING_LINUX_IMPLEMENTATION.md](EXISTING_LINUX_IMPLEMENTATION.md) §2) and open them
individually. Preserve authorship. Resolve conflicts against current `main`. Do not squash
unrelated Linux work into one PR.

**Files likely to change:** the branch contents listed in the existing-implementation doc
(`services/tracker-python/app/tracker/linux_workspace.py`, `idle.py`, `linux_browser_history.py`,
`src-tauri/src/bin/*`, capabilities, `startup_settings.rs`, pet/workspace commands, tests).

**Dependencies:** none, but the stack assumes a newer `origin/main` than the primary checkout's
stale ref.

**Acceptance criteria:**
- Each PR builds on Linux and passes the Linux Python tests.
- macOS and Windows tests still pass.
- No behavior change on macOS/Windows.
- The untracked `docs/linux-support/` files in the StayCool checkout are preserved.

**Tests:** `npm run test:python` on Linux and macOS; `cargo test` on Linux; web tests.

**Risks:** a large pet/layer-shell surface; Tauri/Wayland differences; rebase conflicts.

**Complexity:** M (integration, not new code).

**Explicit exclusions:** no new backends, no browser protocol changes.

---

## Phase 1 - Session honesty and dispatch guard

**Objective:** never read X11 as a fallback under Wayland, and never fall through to macOS
capture on Linux.

**Technical approach:**
- `platform_workspace.current_snapshot` gets an explicit Linux branch that returns an
  unavailable snapshot until a Linux backend is selected. It must never import
  `macos_workspace`.
- `select_backend` decides from `XDG_SESSION_TYPE` and `WAYLAND_DISPLAY`, not `DISPLAY`:
  - X11 only when the session is X11 (`XDG_SESSION_TYPE=x11` or no Wayland display).
  - Wayland backends only when `WAYLAND_DISPLAY` is set.
  - `DISPLAY` alone must not select X11.
- Record `frontmost_capture_error` with a typed reason when unsupported.
- Add Linux source literals to `FrontmostCaptureSource` (e.g. `hyprland-ipc`, `x11-ewmh`,
  `gnome-extension`, `kwin-script`, `sway-ipc`, `niri-ipc`) instead of borrowing macOS names.

**Files likely to change:** `platform_workspace.py`, `linux_workspace.py`,
`capture_contract.py`, `tests/test_linux_workspace.py`, `tests/test_platform_workspace.py`.

**Dependencies:** Phase 0.

**Acceptance criteria:**
- On a Wayland session with `DISPLAY` set, X11 is not selected.
- On a Linux session with no supported compositor, the daemon records a gap, not an app.
- macOS/Windows dispatch is unchanged.

**Tests:** unit tests for every environment combination; a live manual check on Hyprland,
GNOME Wayland and an X11 session.

**Risks:** some X11 users set `XDG_SESSION_TYPE` incorrectly; keep a documented override.

**Complexity:** S.

**Explicit exclusions:** new capture backends.

---

## Phase 2 - Linux application identity

**Objective:** give Linux rows the equivalent of `bundle_id`, a human app name, and a
PID-reuse-safe process identity.

**Technical approach:**
- `linux_identity.py`:
  - read `/proc/<pid>/exe`, `comm`, `status` (UID), `stat` (start time, ppid);
  - detect Flatpak (`/.flatpak-info` or `FLATPAK_ID`), Snap (`SNAP`), AppImage (`APPIMAGE`);
  - resolve a desktop entry from `$XDG_DATA_HOME`/`$XDG_DATA_DIRS`:
    exact app_id → `StartupWMClass` → `Exec` basename → exe basename;
  - return `{desktop_id, name, icon, exec, source}`.
- Set `Snapshot.bundle_id` to the desktop file ID (e.g. `org.mozilla.firefox`) or the
  Flatpak/Snap ID; fall back to the lowercased exe path, never to a bare class name.
- Set `app_name` to the desktop `Name`; fall back to `comm`.
- Carry the process start time internally to reject PID reuse between reads.
- Extend the canonical app-name mapping for Linux instead of reusing macOS/Windows tables.

**Files likely to change:** new `linux_identity.py`, `linux_workspace.py`,
`activity_segment_serialization.py`, `app_exclusion.py`, tests and fixtures with invented
desktop files.

**Dependencies:** Phase 1.

**Acceptance criteria:**
- Hyprland and X11 snapshots have a stable `bundle_id` for common apps.
- Two windows of the same app share the ID; two different apps never do.
- Unknown apps remain honest (`None` or exe path), not guessed.
- Existing macOS/Windows identity tests pass unchanged.

**Tests:** fixture desktop-entry trees, Flatpak/Snap fake roots, current-process `/proc`
reads, serialization tests.

**Risks:** desktop entries are inconsistent; `StartupWMClass` is only a hint; sandboxed
processes expose different paths.

**Complexity:** M.

**Explicit exclusions:** icon rendering (Phase 7), browser association.

---

## Phase 3 - Idle and session boundaries that tell the truth

**Objective:** idle detection works on the supported desktops, and "unknown" is visible
instead of silently meaning "active".

**Technical approach:**
- X11: XScreenSaver (already implemented).
- GNOME: `org.gnome.Mutter.IdleMonitor.GetIdletime` over `gdbus`.
- KDE: `org.freedesktop.ScreenSaver.GetSessionIdleTime` only after introspecting the method;
  otherwise report unsupported.
- Hyprland / wlroots: a small long-lived helper speaking `ext-idle-notify-v1`, exposing
  "seconds since resumed" over a Unix socket. Reuse one helper for foreign-toplevel if built.
  Do not shell out per sample.
- Never treat a missing idle method as zero idle. Return `None` and surface
  `idle_detection_unavailable` in status; keep the existing engagement fallback but make it
  observable.
- Lock/sleep: keep logind `LockedHint`; add `PrepareForSleep`/`PrepareForShutdown` monitoring
  and keep `CLOCK_BOOTTIME` gap detection.
- Power: at minimum do not suppress capture incorrectly; document that Linux uses logind and
  the sleep gap instead of the macOS IOKit policy.

**Files likely to change:** `idle.py`, new `linux_idle.py` or Rust helper, `main.py`,
`power_state.py`, `capture_contract.py`, tests.

**Dependencies:** Phase 1.

**Acceptance criteria:**
- On Hyprland, idle seconds decrease after input and grow while idle (verified with
  `ext-idle-notify-v1`).
- On X11, XScreenSaver is used.
- On GNOME/KDE, the D-Bus method is used only if present.
- A machine left alone stops recording after the idle threshold.
- A missing idle source is reported, not silently recorded as activity.

**Tests:** parser tests; fake D-Bus replies; a Wayland helper integration test with a mock
compositor if practical; a manual idle test on each desktop.

**Risks:** `ext-idle-notify` is event-based and version-dependent; idle inhibitors (video
players) affect v1 semantics; the helper must survive compositor restarts.

**Complexity:** M to L.

**Explicit exclusions:** passive audio engagement (separate, PipeWire).

---

## Phase 4 - Browser bridge v2 and honest window association

**Objective:** a browser URL is either bound to the focused window with documented
corroboration, or it is not recorded at all.

**Technical approach:** implement [BROWSER_INTEGRATION.md](BROWSER_INTEGRATION.md) §4-5:
- extension v2: `windowId`, `tabId`, `focused`, bounds, state, `incognito`, sequence,
  observedAt; no URL/title for private windows;
- host: validate origin/parent, resolve browser PID and start time, write one snapshot per
  browser PID under `$XDG_RUNTIME_DIR/drifty/browser-bridge/` with `0700`/`0600`, enforce
  sequence, clear on EOF;
- tracker association: PID lineage + bounds + title + incognito + uniqueness + cache +
  final foreground re-read; confidence 0.8 only when all pass;
- capture policy: `private_window=True` only from a browser-reported flag; default skip.

**Files likely to change:** `extensions/browser-bridge/*`, `drifty-browser-host.rs`,
`drifty-browser-proof.rs` (retire or extend), `linux_workspace.py`,
`linux_browser_association.py`, `capture_contract.py`, `capture_policy.py`, tests.

**Dependencies:** Phase 2 (identity), Phase 0 (existing bridge).

**Acceptance criteria:**
- Multiple windows of one browser with different active tabs: the correct URL is chosen
  when unique; no URL when ambiguous.
- Same-title windows: fail closed.
- Private window with extension access: `private_window=True`, no URL stored, skipped by
  default.
- Extension without private access: no false private claim, and no stale URL attributed if
  focus can be shown to be elsewhere.
- Sequence replay and stale snapshots rejected.
- No URL ever comes from title-only matching.

**Tests:** extension VM tests; host protocol tests with temp dirs and real frames;
association unit tests with synthetic window/bridge fixtures; one real-process integration
test (host + snapshot file + association) that does not require a browser.

**Risks:** browser API differences; Wayland bounds semantics; Chromium extension store
policy; the association can still be ambiguous in pathological cases.

**Complexity:** L.

**Explicit exclusions:** page content extraction; history fallback.

---

## Phase 5 - Multi-desktop active-window coverage

**Objective:** add GNOME, KWin, Sway and niri without weakening the honesty rules.

**Technical approach:**
- Sway: `SWAYSOCK` i3 IPC `get_tree` / subscribe; use `focused`, `pid`, `app_id`, `name`,
  `rect`, `window_properties`.
- niri: `NIRI_SOCKET` JSON `FocusedWindow`/`Windows`.
- GNOME: bundle a minimal Shell extension (no network, no data beyond the focused window)
  that writes JSON to `$XDG_RUNTIME_DIR/drifty/gnome-focus.json` on
  `notify::focus-window`; app offers install/enable, explains the logout requirement, and
  reads the file with ownership/mode checks.
- KWin: bundle a small KWin script that `callDBus`es focus changes to a Drifty helper-owned
  bus name. If a helper is unacceptable for the first PR, use the `journalctl -f` workaround
  with an explicit "fragile" label. Do not use `plasma-window-management` (single-client,
  "regular clients must not use").
- Generic wlroots: optional `wlr-foreign-toplevel-management` client in the helper.
- Each backend reports its own source literal and typed error.

**Files likely to change:** `linux_workspace.py`, new `linux_gnome.py`/`linux_kwin.py`/
`linux_sway.py`/`linux_niri.py`, extension and KWin script resources, `tauri.conf.json`
resources, helper if used, tests.

**Dependencies:** Phase 1 and Phase 3 (idle helper can be shared).

**Acceptance criteria:**
- Each backend returns class, title, PID and a stable compositor window ID.
- Missing extension/script yields an unavailable snapshot with an actionable message, never a
  wrong app.
- No backend shells out more than once per sample (event-driven preferred).
- The GNOME extension can be disabled without breaking the app.

**Tests:** parser fixtures from sanitized real outputs; fake sockets; extension unit tests
with mocked Gio; a manual matrix (GNOME, KDE, Sway, niri, Hyprland, X11).

**Risks:** GNOME extension review/installation; KWin scripting fragility; compositor version
changes; niri/Sway JSON schema drift.

**Complexity:** L.

**Explicit exclusions:** browser context; COSMIC (add later via its own protocol).

---

## Phase 6 - Packaging, CI and install experience

**Objective:** a person can install and run Drifty on Linux without a source checkout.

**Technical approach:**
- Add `src-tauri/tauri.linux.conf.json` (identifier `so.drifty.linux`, bundle targets
  `deb`, `rpm`, `appimage`).
- Bundle: tracker sidecar (PyInstaller onedir or onefile per measurement), native helper(s),
  browser host manifests, GNOME extension/KWin script resources.
- Install/uninstall lifecycle: native messaging manifests, autostart file, extension hints,
  no orphan daemons, no leftover sockets.
- CI: Ubuntu job with `libwebkit2gtk-4.1-dev`, `libappindicator`, `librsvg`, Python and Rust;
  run the Linux Python tests, `cargo test`, and a frontend build. Keep macOS jobs.
- Updater: AppImage only; `.deb`/`.rpm` update through the package manager. Document it.
- Add a Linux section to the README and packaging docs.

**Files likely to change:** `tauri.linux.conf.json`, `tauri.conf.json`, build scripts,
`.github/workflows/ci.yml`, `scripts/build-tracker-sidecar.mjs`, README.

**Dependencies:** Phases 0-4 for a useful app; can start after Phase 1.

**Acceptance criteria:**
- `npm run tauri:build` produces the three artifacts on a supported Ubuntu baseline.
- A clean VM installs the `.deb`, starts the app, tracks, and uninstalls cleanly.
- CI fails on Linux regressions.
- No macOS/Windows release behavior changes.

**Tests:** CI build; a VM install/uninstall smoke; a package content check.

**Risks:** glibc baseline, WebKitGTK versions, tray under Wayland, AppImage sandboxing.

**Complexity:** L.

**Explicit exclusions:** automatic extension installation (browsers forbid it).

---

## Phase 7 - History, metadata, icons and exclusions

**Objective:** close the non-browser-context parity gaps.

**Technical approach:**
- Add Flatpak (`~/.var/app/<id>/config/...`) and Snap profile roots; default-browser
  detection via `xdg-settings`/`mimeapps.list`.
- Wire the history fallback only where its confidence is honest (do not let it override a
  focused-window URL; consider it a low-confidence source like macOS's 0.45).
- App icon: resolve the desktop `Icon` through the icon theme; convert SVG to PNG in the
  native layer or frontend.
- Linux default excluded apps (password managers, keyring UIs) by desktop ID; keep name rules.
- Canonical app names for Linux; YouTube metadata uses the same URL parser.

**Files likely to change:** `linux_browser_history.py`, `browser_history.py`,
`app_exclusion.py`, `app_icons*`, `src-tauri` icon commands, tests.

**Dependencies:** Phase 2.

**Acceptance criteria:**
- Imported history from a Flatpak Firefox is found.
- Icons appear for common Linux apps.
- Excluding KeePassXC/Bitwarden works by desktop ID.
- No title-based URL is presented as foreground truth.

**Tests:** temp profile fixtures (invented data), icon theme fixtures, exclusion tests.

**Risks:** container path diversity; SVG rendering; localized desktop names.

**Complexity:** M.

**Explicit exclusions:** page content.

---

## Phase 8 - Page content context (optional, privacy-gated)

**Objective:** bring the Content context feature to Linux without weakening privacy.

**Technical approach:** prefer an extension content script that collects bounded
headings/topic text from the already-associated tab, with the existing excluded-host/path
policy, password-field refusal, 240 UTF-16 budget, and policy snapshot before/after. AT-SPI is
a fallback only. Never read content from an unassociated window.

**Files likely to change:** extension collector, host protocol, `linux_browser_association.py`,
`browser_content.py`, policy, tests.

**Dependencies:** Phase 4.

**Acceptance criteria:**
- Content is captured only for the associated focused tab.
- Excluded/sensitive pages yield nothing.
- Turning the setting off mid-read discards the sample.
- No content leaves the machine except through the existing AI consent path.

**Tests:** collector DOM fixture tests, host validation, policy revocation, integration with
a fake extension.

**Risks:** extension permissions; DOM variability; privacy review.

**Complexity:** L.

**Explicit exclusions:** screen capture.

---

## Phase 9 - Screen context / Memory on Linux (separate epic)

**Objective:** capture screen evidence through the XDG ScreenCast portal.

**Technical approach:** create a portal session with `CreateSession`/`SelectSources`/
`Start`, store the restore token, consume the PipeWire stream, and reuse the existing
screen-context-core pipeline only where its macOS/Windows-specific capture is abstracted
away. OCR runtime on Linux is a separate dependency question.

**Files likely to change:** `src-tauri/crates/screen-context-core`, Tauri commands,
capabilities, packaging.

**Dependencies:** Phase 6.

**Acceptance criteria:**
- No capture without an explicit portal consent.
- Restore token works across restarts.
- Excluded windows/sites are respected.
- The app degrades cleanly when the portal or PipeWire is missing.

**Tests:** portal mock, integration on GNOME/KDE/Hyprland, privacy tests.

**Risks:** portal backend differences, PipeWire buffering, OCR runtime size, permissions.

**Complexity:** XL.

**Explicit exclusions:** silent capture, screen reading under a locked session.

---

## Recommended first PR

**Phase 1** (session honesty and dispatch guard), immediately after rebasing the Phase 0
stack. It is small, closes a real misattribution bug, and makes every later backend testable
without changing macOS or Windows.
