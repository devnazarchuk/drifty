# Decisions and Open Questions

**Status vocabulary:** Accepted (a decision to follow), Proposed (recommended, needs owner
confirmation), Rejected (do not revisit without new evidence), Open (needs measurement or a
product decision).

This file is authoritative. If another document disagrees with an Accepted or Rejected item
here, this file wins.

---

## 1. Architectural decisions

| ID | Decision | Status | Reason |
| --- | --- | --- | --- |
| D1 | Linux support is implemented in the same Python tracker and Snapshot contract as macOS/Windows, not as a fork. | Accepted (existing stack follows it) | One storage, policy, classification and sync path; Linux is `capture_platform() = "linux"`. |
| D2 | Browser DevTools Protocol / remote-debugging ports are not used for context capture. | Rejected | Requires restarting the browser with flags; grants full browser control; Chrome 136+ refuses the default profile without `--user-data-dir`; documented as an infostealer vector. |
| D3 | A WebExtension + native messaging host is the only reliable source of tab/window/private metadata. | Accepted | Only browser-side API that exposes tab IDs, window IDs, `incognito`, focus and bounds. |
| D4 | Private windows are detected only from a positive browser signal; title heuristics are never authoritative. | Accepted | Localized, browser-specific labels produce false positives and false negatives. |
| D5 | A browser URL is accepted only when several independent signals agree (PID lineage, bounds, title, incognito, sequence, uniqueness); title alone is never sufficient. | Proposed | The current proof can attach a tab to the wrong same-titled window. |
| D6 | Linux `bundle_id` is the desktop file ID (or Flatpak/Snap ID), falling back to the lowercased executable path. | Proposed | Analogous to a macOS bundle ID; stable across windows and versions. |
| D7 | There is no cross-desktop Wayland active-window API; Drifty uses per-compositor integration. | Accepted (verified) | No portal or standard protocol provides it; GNOME/KDE do not implement foreign-toplevel. |
| D8 | The X11 backend is used only on true X11 sessions, never merely because `DISPLAY` is set. | Accepted | Under Wayland, EWMH sees only XWayland; live check showed `_NET_ACTIVE_WINDOW = 0x0` with native focus. |
| D9 | Idle detection must come from a real idle source; "unknown" must remain visible and must not silently mean "active". | Proposed | The existing ScreenSaver path is absent on Hyprland/hypridle, so idle is unknown today. |
| D10 | Everything runs unprivileged as the logged-in user. No root, no setuid, no kernel modules. | Accepted | All required data is available per-user; root would add risk without capability. |
| D11 | GNOME support requires a user-installed and enabled Shell extension. | Accepted (fundamental) | Mutter exposes no client API and implements no foreign-toplevel protocol. |
| D12 | KWin support uses a KWin script plus a Drifty receiver (or the journal workaround); `plasma-window-management` is not used. | Accepted | That protocol is single-client and explicitly not for regular clients. |
| D13 | AppImage is the Linux format with in-app auto-update; `.deb`/`.rpm` update through the package manager. | Proposed | Tauri's updater on Linux produces an AppImage updater artifact. |
| D14 | Keep the existing Python capture/orchestration architecture; add a native helper only where Python's stdlib cannot reach (Wayland protocols, D-Bus service ownership). | Proposed | Avoids a rewrite of working code while acknowledging the gaps. |
| D15 | A bridge-derived URL never has confidence 1.0; 0.8 is the ceiling until exact OS-window binding exists. | Proposed | Matches the Windows bridge precedent and the macOS bounds-proof philosophy. |
| D16 | Every Linux behavior change needs a test; at least one real-process integration test is required for the browser pipeline. | Proposed | Current tests are all synthetic and missed real-world gaps. |
| D17 | Screen context on Linux is a separate epic using the ScreenCast portal and PipeWire. | Proposed | It needs consent, a restore token, frame handling and OCR runtime work. |

---

## 2. Rejected approaches (do not repeat without new evidence)

| Approach | Why rejected |
| --- | --- |
| Chrome DevTools Protocol / `--remote-debugging-port` | Security (full browser control, cookie theft), requires browser restart and flags, blocked for the default profile since Chrome 136. |
| Reading Chrome `Sessions/` files or encrypted cookies | Undocumented, unstable, encrypted, and no tab focus guarantee. |
| Title-only browser association | Cannot distinguish same-title windows; already a known defect. |
| X11/EWMH as the universal active-window source | Blind to native Wayland windows; verified `0x0` under Hyprland. |
| XDG Portal for active-window data | The interface does not exist; verified by introspection. |
| `plasma-window-management` as a general API | Single client, explicitly "regular clients must not use this protocol". |
| LD_PRELOAD / ptrace / input injection into the browser | Fragile, invasive, security-sensitive, and unnecessary with an extension. |
| AT-SPI as the primary source | Requires session accessibility, browsers expose only a skeleton without extra flags, and trees are expensive. |
| Root daemon, eBPF or kernel module | Unnecessary privilege; no capability gain for window metadata. |
| logind `IdleHint` as the primary idle source | It is only a hint set by the desktop; graphical sessions may never set it. |
| Browser history as foreground URL truth | Navigation evidence, not dwell time; ambiguous titles and background tabs. |
| One global `active-tab.json` for all browser instances | Last writer wins; cannot bind to a browser process. |

---

## 3. Open questions

### Must be measured before Phase 4

1. **Wayland bounds semantics.** Are `windows.Window.width/height` in device-independent pixels that match Hyprland/KWin/GNOME logical geometry? Are `left/top` zero or meaningless on Wayland?
2. **Native host parentage.** On Linux Chrome and Firefox, is the native host's parent the browser process, a zygote, or a utility process? What ancestry depth identifies the browser?
3. **Private-window invisibility.** When the extension is not allowed in private windows, what does `windows.onFocusChanged` report while a private window is focused? If it reports `WINDOW_ID_NONE`, the association can fail closed. If it keeps the last normal window, a stale URL remains possible.
4. **Firefox window title.** Does `windows.Window.title` exactly equal the compositor window title on Linux, including the product suffix?
5. **Frame vs client geometry.** How many pixels differ between the extension's window size and the compositor's reported size under CSD/SSD and HiDPI?
6. **Hyprland empty active window.** Which states produce `{}` / `Invalid` (empty workspace, layer surface, overview, fullscreen)? The capture must treat all as a gap.

### Must be measured before Phase 5

7. **KWin journal reliability.** Does `journalctl --user -u plasma-kwin_wayland -f` work on Plasma 6.x across distributions and under systemd? Is a D-Bus receiver required for acceptable latency?
8. **GNOME extension UX.** Is a bundled install plus `gnome-extensions enable` acceptable, or is extensions.gnome.org required? How is the logout requirement presented?
9. **Sway/niri field stability.** Confirm `focused`, `pid`, `app_id`, `name`, `rect` across current versions.

### Must be measured before Phase 6

10. **Tray behavior.** Does the Tauri tray work on GNOME Wayland (needs the AppIndicator extension), KDE, Hyprland?
11. **Secret Service availability.** What happens on a headless or keyring-less session?
12. **AppImage and `.deb` coexistence.** One data directory, one autostart entry, one native host manifest?
13. **PyInstaller sidecar shape.** onefile vs onedir on Linux; measure startup like the Windows decision.

### Product decisions still needed

14. **Record-private mode.** If the user chooses to record private windows, do we record app/time only, or also the URL? Recommendation: never transmit private URLs; app/time only.
15. **GNOME extension trust.** Are users expected to install a Drifty extension, and how is it reviewed/updated?
16. **Browser extension distribution.** Chrome Web Store + AMO, or developer-only unpacked for the first Linux release?
17. **Scope of "parity".** Is screen context/Memory part of the Linux v1, or a later epic?

### Assumptions that still need verification

- `XDG_SESSION_TYPE` is reliable on all target desktops (it is the documented signal, but some sessions omit it).
- Desktop entry resolution covers most installed apps; containerized apps need special cases.
- Hyprland JSON field names remain stable across releases.
- `ext-idle-notify-v1` is exposed on the target compositor versions (confirmed for Hyprland 0.57.2 and others via wayland.app).
- The extension's `tabs` permission is enough for URL/title on both engines (it is, per Chrome/MDN docs).

---

## 4. Research that should not be repeated

These were verified in this investigation; a future agent can trust the conclusion but should
re-check versions if the environment changes.

1. XDG Desktop Portal has no active-window/foreground interface. Verified by D-Bus introspection on a live session and by the official API reference.
2. Mutter and KWin do not implement `wlr-foreign-toplevel-management` or `ext-foreign-toplevel-list`. Verified via wayland.app support tables and KDE bug reports.
3. GNOME requires a Shell extension for focus data. Verified via Mutter docs and multiple working extensions.
4. KWin has no readable active-window D-Bus API. Verified via KWin docs, `plasma-window-management` XML and community implementations.
5. Hyprland exposes active window and per-window PID/geometry over its IPC. Verified live on Hyprland 0.57.2.
6. EWMH cannot see native Wayland focus. Verified live: `_NET_ACTIVE_WINDOW = 0x0`.
7. `hypridle` owns `org.freedesktop.ScreenSaver` but does not implement `GetSessionIdleTime`. Verified live; therefore the existing Linux idle reader is unavailable on Hyprland.
8. Chrome remote debugging is not an acceptable integration. Verified via Chrome's own security documentation.
9. Native messaging manifest locations for Chrome/Chromium/Brave/Edge/Firefox on Linux. Verified via Chrome and MDN documentation.
10. Extensions are not allowed in private browsing by default on either engine. Verified via Chrome/MDN docs.

---

## 5. Provenance of earlier Linux decisions

Three prior documents exist in the StayCool checkout (untracked):
`docs/linux-support/cross-platform-parity-audit.md`,
`browser-association-review.md`, `next-implementation-plan.md`.

Their conclusions remain valid where this document agrees with them. This knowledge base
supersedes their *planning* by adding: cross-desktop technology research, a verified
technology matrix, a v2 browser protocol, an identity model, and a packaging plan. Their
detailed line-level evidence should be preserved until the corresponding PRs land.
