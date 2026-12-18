# Building and Packaging Drifty on Linux

Linux support is in development. This page describes the source build; the
architecture and limitations are in
[project-research/](project-research/README.md).

## Supported capture environments

| Environment | Mechanism | Status |
| --- | --- | --- |
| Hyprland | `hyprctl` / IPC | Implemented |
| X11 session | EWMH through libX11 | Implemented |
| Sway | i3 IPC (`SWAYSOCK`) | Implemented |
| niri | JSON IPC (`NIRI_SOCKET`) | Implemented |
| GNOME (Wayland) | Drifty Shell extension | Implemented |
| KDE Plasma (Wayland) | not yet | Not implemented |

Wayland sessions never fall back to XWayland: `DISPLAY` alone does not select
the X11 backend. An unsupported compositor records a gap rather than an app.

## Prerequisites

Rust 1.90+, Node.js 24+, Python 3, and the Tauri Linux libraries. On Debian/Ubuntu:

```bash
sudo apt install libwebkit2gtk-4.1-dev libayatana-appindicator3-dev \
  librsvg2-dev libxdo-dev libssl-dev patchelf
```

On Arch:

```bash
sudo pacman -S --needed webkit2gtk-4.1 libappindicator-gtk3 librsvg xdotool
```

## Build the native binaries

Tauri expects them at compile time (the same rule as the macOS build):

```bash
python3 -m venv .venv
.venv/bin/pip install -r services/tracker-python/requirements-build.txt

DRIFTY_TRACKER_BUILD_PYTHON="$PWD/.venv/bin/python" npm run build:tracker-sidecar
npm run build:browser-host
cargo build --manifest-path src-tauri/Cargo.toml --bin drifty-linux-idle
```

Copy the idle helper to `src-tauri/binaries/drifty-linux-idle-<target-triple>`
before a bundle build, like the browser host.

`build:tracker-sidecar` writes
`src-tauri/binaries/drifty-tracker-<target-triple>`; `build:browser-host`
writes `src-tauri/target/{debug,release}/drifty-browser-host`. Copy the host to
`src-tauri/binaries/drifty-browser-host-<target-triple>` when Tauri asks for it
(the bundle build does).

## Run

```bash
npm run tauri:dev
```

## Package

```bash
npm run tauri:build
```

`src-tauri/tauri.linux.conf.json` selects the identifier `so.drifty.linux` and
the `deb`, `rpm` and `appimage` targets. The tracker and browser host are
declared as `externalBin`, so both must exist for the target triple first.

- `.deb`/`.rpm`: installed by the package manager; update them through it.
- AppImage: the only Linux format Tauri's updater can update in place. A Linux
  update feed (`latest-linux.json`) is not published yet, so Linux builds set
  `createUpdaterArtifacts` to false. Re-enable it together with a Linux feed and
  a signing key when AppImage updates are actually served.

A `.deb` was produced in this repository's development environment
(`drifty_1.25.7_amd64.deb`, about 67 MB) containing `/usr/bin/drifty`,
`drifty-tracker`, `drifty-browser-host`, `drifty-linux-idle`, the GNOME
extension resource, icons and the desktop entry.

## Browser bridge

The host and extension are separate pieces:

```bash
drifty-browser-host --install-manifests    # per-user manifests for each browser
drifty-browser-host --uninstall-manifests
```

Load `extensions/browser-bridge` in each browser (Chrome/Chromium/Brave/Edge/
Vivaldi/Opera/Whale through their extension pages, Firefox-family through
`about:debugging`). Firefox temporary add-ons disappear at restart; a signed
build is needed for a persistent install. Flatpak/Snap browsers are sandboxed
and cannot read these manifests without an explicit filesystem override.

Private windows are only visible to the extension if the user grants
"Allow in incognito" (Chromium) or "Run in Private Windows" (Firefox). When
granted, Drifty records only a private flag and never the URL or title.

## GNOME extension

GNOME exposes no focused-window API to ordinary clients, so the extension is
required:

```bash
mkdir -p ~/.local/share/gnome-shell/extensions/drifty-window@drifty.so
cp src-tauri/linux/gnome-extension/* \
  ~/.local/share/gnome-shell/extensions/drifty-window@drifty.so/
gnome-extensions enable drifty-window@drifty.so
```

On Wayland, log out and back in before GNOME loads a new extension.

## Known Linux limitations

- No KDE/KWin capture yet.
- No page-content context or browser-history container paths yet.
- Screen context/Memory is not available on Linux.
- Idle detection needs a desktop service: X11, GNOME (Mutter IdleMonitor) and
  KDE (ScreenSaver idle) work. On Hyprland it is unavailable by default:
  `hypridle` does not expose idle time, and Hyprland 0.57.2's
  `ext-idle-notify-v1` emits periodic `resumed` events with no user input
  (measured 2026-12-18). The experimental `drifty-linux-idle` helper can be
  enabled with `DRIFTY_ENABLE_WAYLAND_IDLE_HELPER=1` for testing on other
  compositors.
- The tray needs an AppIndicator host (stock GNOME does not provide one).
