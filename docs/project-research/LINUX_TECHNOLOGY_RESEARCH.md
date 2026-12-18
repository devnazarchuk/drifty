# Linux Technology Research

**Research date:** 2026-12-18.
**Question:** which Linux interfaces can honestly supply the information Drifty's tracker uses on
macOS and Windows?

This document deliberately separates five categories:

1. **Standardized cross-desktop** - specified and available across environments.
2. **Desktop-specific** - a particular environment's supported interface.
3. **Compositor-specific** - only a particular compositor/protocol implementation.
4. **Workarounds** - fragile, indirect or privilege-dependent.
5. **Fundamentally unavailable** - no supported interface exists.

---

## 0. Summary

| Need | Best honest source | Cross-desktop? | Reliability |
| --- | --- | --- | --- |
| Active window (X11 session) | EWMH `_NET_ACTIVE_WINDOW` | Yes, on X11 | High |
| Active window (Wayland) | Per-compositor IPC/extension | **No** | High per compositor, none generic |
| Process identity | `/proc/<pid>` | Yes | High for same user |
| Stable app identity | Desktop entry ID / Flatpak/Snap ID | Yes | High with resolver |
| App name/icon | Desktop entry + icon theme | Yes | High |
| Browser URL/tab/window | WebExtension + native messaging | Yes (Chromium/Gecko) | High with the extension installed |
| Browser ↔ OS window | PID lineage + bounds + title + sequence | Yes, best effort | Medium - never exact |
| Private browsing | Extension `incognito` flag | Yes if allowed in private windows | High when allowed, none otherwise |
| Idle (X11) | XScreenSaver | Yes on X11 | High |
| Idle (Wayland) | `ext-idle-notify-v1`, Mutter IdleMonitor, ScreenSaver D-Bus | Partly | Medium to high |
| Lock/sleep | systemd-logind | Yes on systemd desktops | High |
| Screen capture | XDG ScreenCast portal + PipeWire | Yes | High with consent |
| Transient overlays | none | **No** | Maximum: compositor-specific heuristics |

---

## 1. The Linux display model

### 1.1 Wayland

**Provides:** a capability-based protocol between a compositor and its clients. A client sees
only the surfaces it created; there is no global window namespace, no `XQueryTree` equivalent,
and no cross-client input.

**Does not provide:** a list of other applications' windows, global coordinates, screen content,
or key events for other windows. Those require an explicit extension protocol granted by the
compositor.

**Desktop support:** every modern desktop (GNOME, KDE, Hyprland, Sway, niri, COSMIC, ...).

**Reliability:** the isolation guarantee is architectural, not a policy toggle.

**Permissions:** none for core Wayland; extension protocols may be unrestricted to same-user
clients or gated by the compositor.

**Suitability for Drifty:** necessary transport for idle/foreign-toplevel protocols, but not
sufficient for active-window detection.

Sources: Wayland protocol documentation and the Xwayland chapter
(<https://wayland.freedesktop.org/docs/book/Xwayland.html>); LWN's summary of the Wayland
security model (<https://lwn.net/Articles/618197/>); Wayland protocol explorer
(<https://wayland.app/protocols/wayland>).

### 1.2 X11

**Provides:** a global window tree. A client can read `_NET_ACTIVE_WINDOW`, `_NET_WM_PID`,
`WM_CLASS`, `_NET_WM_NAME`, geometry, and the window type of any window.

**Does not provide:** isolation from other clients (any client can read input, capture windows,
inject events), and it never sees native Wayland windows. In a Wayland session, X11 only speaks
for XWayland clients.

**Desktop support:** any X11 window manager (Xfwm, Muffin, Mutter X11, KWin X11, i3, Openbox,
bspwm, awesome, dwm, ...).

**Reliability:** high for the properties that are present. `_NET_WM_PID` is voluntary and can be
absent or wrong; the X-Resource extension can provide a server-side client PID as a fallback.

**Permissions:** none beyond access to the display; the X11 security model trusts all clients.

**Suitability for Drifty:** excellent on a true X11 session, dangerous as a fallback under
Wayland. **Observed live on this machine** (Hyprland, native Wayland focus):
`xprop -root _NET_ACTIVE_WINDOW` returned `window id # 0x0`, i.e. no X11 window was active while
the user had a focused Wayland window.

Sources: EWMH specification (<https://specifications.freedesktop.org/wm/latest/>), especially
`_NET_ACTIVE_WINDOW` (§3.8) and `_NET_WM_PID` (§5.13).

### 1.3 XWayland

**Provides:** an X server for X11 applications inside a Wayland session.
**Does not provide:** a view of native Wayland windows. X11 clients under XWayland can see each
other (unless the compositor isolates them) but not Wayland clients.
**Suitability:** fine as a compatibility layer; never as the primary capture source on a
Wayland session.

---

## 2. Standardized cross-desktop interfaces

### 2.1 XDG Desktop Portal

**Provides** (`org.freedesktop.portal.*` over D-Bus): file chooser, open URI, screenshot,
screen cast, remote desktop, input capture, global shortcuts, notifications, inhibit,
background/autostart, settings, secrets, and more.

**Does not provide:** any "active window", "window list", "foreground application" or
"browser tab" interface. The only window-related concept is `parent_window`, an opaque string
(`x11:<XID>` or `wayland:<handle>`) used to position dialogs - it is an argument supplied by the
caller, not a query.

**Verified live on this machine** (Hyprland, xdg-desktop-portal-hyprland + gtk backends): the
introspected interface list of `/org/freedesktop/portal/desktop` contained FileChooser,
OpenURI, Screenshot, ScreenCast, GlobalShortcuts, InputCapture, Inhibit, Notification, Settings,
Secret, and others - and no window/foreground interface.

**Desktop support:** all major desktops, through backends.

**Reliability:** high for its defined interfaces; backend coverage varies by interface.

**Permissions:** user interaction for sensitive resources (screen capture, remote desktop,
input capture). Reading portal state is unprivileged D-Bus.

**Suitability for Drifty:** the correct path for screen capture (ScreenCast + PipeWire) and
possibly global shortcuts. Not a source of window identity.

Sources: portal API reference (<https://flatpak.github.io/xdg-desktop-portal/docs/api-reference>),
window identifiers (<https://flatpak.github.io/xdg-desktop-portal/docs/window-identifiers>),
ArchWiki backend table (<https://wiki.archlinux.org/title/XDG_Desktop_Portal>).

### 2.2 D-Bus

**Provides:** a per-user session bus and a system bus for structured IPC, signals and service ownership.
**Does not provide:** authentication of a peer beyond the bus policy and Unix credentials; a
same-user process can talk to the same services.
**Desktop support:** universal on desktop Linux.
**Reliability:** high.
**Permissions:** none beyond the session; some system services (logind) allow read-only queries
without root.
**Suitability:** essential for logind, desktop-specific helpers (KWin, GNOME extensions) and
Secret Service. It is transport, not a source of window data.

### 2.3 systemd-logind

**Provides:** session/seat/user objects with `LockedHint`, `IdleHint`, `IdleSinceHint`,
`PrepareForSleep` and `PrepareForShutdown` signals, `OnExternalPower`, `LidClosed`, and
inhibitor locks.
**Does not provide:** an authoritative idle duration for graphical sessions. The systemd
documentation itself says graphical sessions should implement real idle logic; `IdleHint` is
only as good as the desktop's `SetIdleHint` calls.
**Desktop support:** systemd-based distributions (the vast majority).
**Reliability:** high for lock and sleep signals when the desktop sets `LockedHint`; medium for idle.
**Permissions:** unprivileged read; some methods are polkit-gated.
**Suitability for Drifty:** yes for lock/sleep; do not use `IdleHint` as the primary idle source.
Source: <https://www.freedesktop.org/software/systemd/man/latest/org.freedesktop.login1.html>.

### 2.4 `/proc`

**Provides:** per-process files visible to the same user (and root): `exe`, `comm`, `cmdline`,
`cwd`, `environ`, `status` (UID/GID), `stat` (start time, parent PID), `fd`, namespaces,
cgroup, and `root`.
**Does not provide:** any window or GUI information, and it does not protect against a
same-user process lying about its own files.
**Desktop support:** universal Linux.
**Reliability:** high for same-user processes; restricted for other users and hardened kernels (`hidepid`).
**Permissions:** none for your own processes.
**Suitability:** the correct source for process identity, executable path, start-time (PID reuse
guard), container detection (`/.flatpak-info`, `SNAP`, `APPIMAGE`), and parent lineage.
Source: <https://man7.org/linux/man-pages/man5/proc.5.html>.

### 2.5 Desktop entries and icon themes

**Provides:** `.desktop` files under `$XDG_DATA_HOME/applications` and
`$XDG_DATA_DIRS/applications` with `Name`, `Exec`, `Icon`, `StartupWMClass`, `Categories`, and a
desktop file ID derived from the path (`org.example.App.desktop`). Icon themes map an icon name
to PNG/XPM/SVG files.
**Does not provide:** a guaranteed mapping from a live window to a desktop entry. `StartupWMClass`
is a hint, not a contract; Wayland `app_id` often equals the desktop ID but not always.
**Desktop support:** universal.
**Reliability:** high when multiple signals agree (app_id, WM_CLASS, exe basename, `Exec`).
**Permissions:** none.
**Suitability:** yes - this is the Linux analogue of `bundle_id` and app display names.
Sources: Desktop Entry Spec (<https://specifications.freedesktop.org/desktop-entry/latest/>),
file naming and desktop file IDs
(<https://xdg.pages.freedesktop.org/xdg-specs/desktop-entry/latest/file-naming.html>),
`StartupWMClass`
(<https://xdg.pages.freedesktop.org/xdg-specs/desktop-entry/latest/recognized-keys.html>),
Icon Theme Spec (<https://specifications.freedesktop.org/icon-theme-spec/latest>),
XDG Base Directory Spec (<https://specifications.freedesktop.org/basedir-spec/latest>).

### 2.6 AT-SPI

**Provides:** an accessibility tree over a dedicated D-Bus bus. Objects expose roles, names,
states (`ACTIVE`, `FOCUSED`, `SHOWING`, ...), attributes (including `process-id`), text, and
actions. It can identify the active window and, in browsers, potentially the address bar or
page document.
**Does not provide:** a guarantee that applications publish a tree. Chromium exposes only an
application/frame skeleton unless accessibility is enabled (`--force-renderer-accessibility`,
`ACCESSIBILITY_ENABLED=1`, or a detected assistive technology); Firefox needs its ATK bridge
enabled. Trees can be expensive to walk.
**Desktop support:** GNOME, KDE, XFCE, and any toolkit with an AT-SPI bridge.
**Reliability:** medium; depends on application cooperation and accessibility being enabled.
**Permissions:** none, but enabling session accessibility changes global behavior.
**Suitability for Drifty:** a fallback, not the primary active-window source. Useful for a
no-extension browser text fallback only with strict identity checks.
Sources: AT-SPI2 wiki (<https://wiki.freedesktop.org/Accessibility/AT-SPI2/>); ArchWiki
Accessibility (<https://wiki.archlinux.org/title/Accessibility>); `atspi-constants.h`
(<https://github.com/GNOME/at-spi2-core/blob/main/atspi/atspi-constants.h>).

### 2.7 Wayland protocol extensions (wayland-protocols / wlr-protocols)

| Protocol | Provides | Does not provide | Compositor support |
| --- | --- | --- | --- |
| `ext-foreign-toplevel-list-v1` (staging) | List of mapped toplevels with title, `app_id`, stable identifier | Focus/active state, PID, geometry, control | Compositors that implement it; no guarantee of focused window |
| `zwlr-foreign-toplevel-management-unstable-v1` | The same list plus state events (`activated`, `fullscreen`, `minimized`) and control requests | PID, exact geometry, platform-wide guarantee | Hyprland 0.57.2, Sway 1.11, niri 26.04, labwc, river (partial), Wayfire, ... **not Mutter 51, not KWin 6.7** |
| `ext-idle-notify-v1` | Idle/resumed events for a requested timeout, per seat | "Seconds since input" directly | KWin 6.7, Hyprland 0.57.2, Sway 1.11, niri 26.04, ...; **Mutter does not** (GNOME uses its own IdleMonitor D-Bus) |
| `xdg-activation-v1` | Activation tokens so an app can raise a window | Query of the active window | Widely supported |

The `activated` state of `wlr-foreign-toplevel-management` is the closest thing to a
standardized "active window" on Wayland, but the two largest desktops do not implement it.
`ext-foreign-toplevel-list-v1` deliberately has no focus state.

Sources: <https://wayland.app/protocols/ext-foreign-toplevel-list-v1>,
<https://wayland.app/protocols/wlr-foreign-toplevel-management-unstable-v1>,
<https://wayland.app/protocols/ext-idle-notify-v1>.

### 2.8 Idle and session state

| Source | Provides | Limits |
| --- | --- | --- |
| XScreenSaver (X11) | Seconds since last input | X11 only; XWayland's counter does not see native Wayland input |
| `ext-idle-notify-v1` | Idle/resumed events | Event-based, not a duration; requires a long-lived Wayland client |
| Mutter IdleMonitor D-Bus | Milliseconds idle (GNOME) | GNOME only |
| `org.freedesktop.ScreenSaver.GetSessionIdleTime` | Milliseconds idle (KDE and some others) | Only if the service implements it. **Verified live: hypridle owns the name on Hyprland but does not implement this method.** |
| logind `IdleHint` | A boolean set by the desktop | Unreliable; not an idle duration |

### 2.9 Desktop environments' standard X11 properties

On X11 sessions, EWMH plus ICCCM are the standard. On Wayland they describe only XWayland
clients.

---

## 3. Desktop- and compositor-specific interfaces

### 3.1 Hyprland

**Provides:** `hyprctl` and two UNIX sockets under
`$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/`:
- command socket (`hyprctl`, JSON with `-j`): `activewindow`, `clients`, `activeworkspace`,
  `monitors`, `layers`, `locked`, ...
- event socket: `activewindow>>class,title`, `activewindowv2>>address`, `openwindow`,
  `closewindow`, `workspace`, ...
- `clients -j` fields include `address`, `mapped`, `hidden`, `at`, `size`, `workspace`,
  `class`, `title`, `pid`, `xwayland`, `stableId`, `tags`, `inhibitingIdle`.

**Does not provide:** a cross-compositor API; `activewindow` can legitimately be empty when no
window has focus (verified here: `{}` / `Invalid`).
**Support:** Hyprland only.
**Reliability:** high for window state; JSON field names are not a formal stable standard.
**Permissions:** none; the runtime directory is user-only (`0700`).
**Integration complexity:** low (socket/CLI).
**Suitability:** excellent first backend.

Sources: <https://wiki.hypr.land/ipc/>, <https://wiki.hypr.land/configuring/core/advanced-configuration/using-hyprctl/>.

### 3.2 KDE Plasma / KWin

**Provides:** the KWin scripting API. `workspace.activeWindow` exposes `caption`,
`resourceClass`, `resourceName`, `pid`, `desktopFileName`, `internalId`, `frameGeometry`,
`active`, and `workspace.windowActivated` fires on focus changes. Scripts can call D-Bus
outbound (`callDBus`) but cannot own a service or receive calls.
**Does not provide:** a readable active-window D-Bus API. `org_kde_plasma_window_management`
exists but its own XML says "Warning! ... Regular clients must not use this protocol", it is
single-client (plasmashell), and it is restricted.

**Practical routes (workarounds):**
- load a persistent KWin script via `org.kde.KWin.Scripting.loadScript` and read its
  `print`/`console.info` output from the journal (`journalctl -f`), as `kdotool` does;
- or have the script `callDBus` to a service the Drifty helper owns (requires a helper).
**Reliability:** medium; journal settings and Plasma version changes can break it.
**Permissions:** none.
**Suitability:** supported but with a helper; not a clean protocol.

Sources: <https://develop.kde.org/docs/plasma/kwin/api/>,
<https://wayland.app/protocols/kde-plasma-window-management>,
<https://github.com/jinliu/kdotool>.

### 3.3 GNOME / Mutter

**Provides:** Gnome Shell runs JavaScript extensions with full Shell access.
`global.display.focus_window` and `notify::focus-window` expose the focused `Meta.Window`, with
`get_pid()`, `get_wm_class()`, `get_title()`, `get_frame_rect()`, `get_id()` and more.
**Does not provide:** any API to ordinary clients. Mutter implements neither
`wlr-foreign-toplevel-management` nor `ext-foreign-toplevel-list` (measured: no), and there is
no focused-window portal. A GNOME Shell extension is required, installed and enabled by the
user (and on Wayland, a newly installed extension loads only after logout/login).
**Reliability:** high once the extension is installed.
**Permissions:** the user must consent to a shell extension - a significant trust and UX cost.
**Suitability:** the only honest GNOME route.

Sources: <https://mutter.gnome.org/meta/method.Display.get_focus_window.html>,
<https://gjs.guide/extensions/>, example read-only extension
<https://github.com/thpoll83/gnome-wayland-winreader>.

### 3.4 wlroots-family compositors

- **Sway:** `SWAYSOCK` i3-style IPC; `get_tree` returns every container with `focused`,
  `pid`, `app_id`, `name`, `window_properties`, `rect`. Event subscription available.
  Foreign-toplevel supported.
- **niri:** `NIRI_SOCKET` JSON IPC; `FocusedWindow` and `Windows` include `id`, `title`,
  `app_id`, `pid`, `is_focused`, layout. Foreign-toplevel supported.
- **labwc, Wayfire, river:** `wlr-foreign-toplevel-management` advertises `activated` on some
  builds, but there is no uniform focus IPC (see the wlr-utils compatibility table:
  Focus IPC for labwc/Wayfire/river is absent). A generic Wayland client is required.
- **COSMIC:** its own `cosmic-toplevel-info` protocol; no `wlr-foreign-toplevel`.

**Suitability:** implement Sway and niri via IPC first; generic foreign-toplevel is a bonus.

Sources: <https://github.com/sjourdois/wlr-utils/blob/main/COMPATIBILITY.md>,
<https://wayland.app/protocols/wlr-foreign-toplevel-management-unstable-v1>,
<https://niri-wm.github.io/niri/IPC.html>, `swaymsg(1)`.

### 3.5 Deepin, LXQt, XFCE, Cinnamon, MATE, Budgie

They use X11 EWMH, KWin, Mutter or wlroots-derived compositors. Treat them as the underlying
technology, not as separate backends. LXQt explicitly chooses a backend per compositor.

---

## 4. Technology comparison for Drifty

Scoring: **A** = primary, **B** = secondary/fallback, **C** = only with a helper, **D** = do not use.

| Technology | Accuracy | Reliability | Cross-desktop | Security | Perf | Dev complexity | Maint. | Score |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| X11 EWMH | High | High | X11 only | Weak by design | High | Low | Low | **A** on X11 |
| Hyprland IPC | High | High | Hyprland | Same-user | High | Low | Medium | **A** |
| Sway IPC | High | High | Sway | Same-user | High | Low | Low | **A** |
| niri IPC | High | High | niri | Same-user | High | Low | Low | **A** |
| GNOME extension | High | High | GNOME | Extension trust | High | Medium | Medium | **A** with consent |
| KWin script + helper | High | Medium | KDE | Same-user | Medium | High | Medium | **B** |
| wlr foreign-toplevel | Medium (no PID) | High | wlroots | Same-user | High | Medium (Wayland client) | Medium | **B** |
| AT-SPI | Medium | Medium | Broad | Broad read access | Low | Medium | High | **B** fallback |
| XDG Portal (window info) | - | - | - | - | - | - | - | **D** (does not exist) |
| `/proc` | High (process only) | High | All | Same-user | High | Low | Low | **A** |
| Desktop entries | High (identity) | High | All | None | High | Low | Low | **A** |
| logind | High (lock/sleep) | High | systemd | None | High | Low | Low | **A** |
| ext-idle-notify | High (idle events) | High | Many Wayland | None | High | Medium | Medium | **A** for idle |

---

## 5. What is fundamentally unavailable

1. **A cross-desktop active-window API on Wayland.** No portal, no core protocol, no standard
   extension that GNOME, KDE and wlroots all implement. Every solution is per-compositor or an
   extension.
2. **An OS window identifier inside a browser extension.** WebExtension APIs expose browser
   window IDs, not compositor window IDs. No browser exposes the latter on Linux.
3. **Reliable private-window detection without extension cooperation.** Title heuristics are
   localized and browser-specific.
4. **Transient-overlay detection (Mission Control / app switcher analogues) across Wayland
   compositors.**
5. **Silent screen capture on Wayland.** The ScreenCast portal requires user consent.
6. **Reading native Wayland window state through X11/EWMH.** Verified: `_NET_ACTIVE_WINDOW` is
   `0x0` while native Wayland windows have focus.

Everything else in Drifty's capture contract has a realistic Linux path.

---

## 6. Measurements added during implementation (2026-12-18)

Environment: Arch Linux, Hyprland 0.57.2 (Wayland), xdg-desktop-portal-hyprland.
These are single-machine observations; recheck them on other versions before treating
them as permanent.

| # | Measurement | Consequence |
| --- | --- | --- |
| 1 | `hyprctl -j activewindow` returned `{}` and plain `hyprctl activewindow` returned `Invalid` while no window had focus (empty workspace / layer focus). | No focused window is a capture gap. Never reuse the previous app. |
| 2 | `hyprctl -j clients` exposed `address`, `class`, `title`, `pid`, `at`, `size`, `xwayland`, `stableId`, `focusHistoryID`. | Hyprland provides everything needed for identity, bounds and uniqueness. |
| 3 | `xprop -root _NET_ACTIVE_WINDOW` returned `0x0` while native Wayland windows were focused. | X11/EWMH is blind to native Wayland focus; never use it as a Wayland fallback. |
| 4 | The live portal interface list contained FileChooser, OpenURI, Screenshot, ScreenCast, GlobalShortcuts, InputCapture, Inhibit, Notification, Settings, Secret, ... and no window/foreground interface. | Active-window data through XDG Portal does not exist. |
| 5 | `org.freedesktop.portal.ScreenCast` on this machine advertised `AvailableSourceTypes = 7` (monitor, window, virtual) and version 6. | Screen context is feasible through the portal, with user consent and PipeWire. |
| 6 | `hypridle` owned `org.freedesktop.ScreenSaver`, but introspection showed only `GetActive`, `Inhibit`, `UnInhibit` - no `GetSessionIdleTime`. | Owning the bus name is not evidence of idle support; probe the method. |
| 7 | `ext-idle-notify-v1` on Hyprland 0.57.2 emitted periodic `resumed` events with no observed user input, for both 1 s and 5 s timeouts, in v2 (input-only). The v1 notification followed inhibitors and stayed non-idle. | The Wayland idle helper is opt-in (`DRIFTY_ENABLE_WAYLAND_IDLE_HELPER=1`), not a default. Idle remains unavailable on Hyprland. |
| 8 | KWin's `org.kde.KWin` D-Bus interface exposes `getWindowInfo(uuid)` (needs a known UUID) and `queryWindowInfo()` (interactive picker). There is no active-window getter. | KWin needs a script-based push bridge; a plain D-Bus read is impossible. |
| 9 | `org_kde_plasma_window_management` is single-client and its XML says "Regular clients must not use this protocol." | Do not build on it. |
| 10 | KWin scripts can `callDBus` outbound but cannot own a bus name or receive calls; `print`/`console.info` output reaches the journal. | The practical KWin bridge is a script plus either a D-Bus receiver owned by Drifty or journal tailing. |

Measurement 7 is the reason the roadmap keeps Hyprland idle as a documented blocker
instead of claiming success from the protocol's existence.
