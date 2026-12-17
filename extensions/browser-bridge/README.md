# Drifty Browser Bridge (Linux)

A local-only WebExtension that reports the active http(s) tab to the Drifty
native messaging host. It has no network permissions and sends nothing anywhere
except the stdio host on this machine.

This is separate from the macOS/Windows browser helpers: it speaks the same v1
native messaging protocol, but the Linux host and its manifest registration are
built from source here.

## Build and register the host

From the repository root:

```bash
npm run build:browser-host
src-tauri/target/release/drifty-browser-host --install-manifests
```

The second command writes manifests for Firefox (also used by Zen, Floorp and
other Gecko forks) under `~/.mozilla`, and for Chrome, Chromium and Brave under
`$XDG_CONFIG_HOME` (or `~/.config`). It embeds the host's absolute path and
refuses to overwrite a manifest that points to another executable.

## Load the extension

**Chrome / Chromium**

1. Open `chrome://extensions`, enable *Developer mode*.
2. Choose *Load unpacked* and select this directory.
3. The extension keeps a native port open and reconnects if the host restarts.

**Firefox / Zen**

Firefox needs its own manifest because it uses a different background key and a
fixed add-on id. Copy this directory somewhere stable, replace `manifest.json`
with `manifest-firefox.json`, then load the copied `manifest.json` from
`about:debugging#/runtime/this-firefox` (*Load Temporary Add-on*). Temporary add-ons are
removed when the browser restarts; a persistent install would need a signed
build, which this repository does not ship. Some Gecko builds restrict native
messaging for temporary add-ons; if `connectNative` fails, use a signed build
or a browser that accepts unpacked Chromium extensions.

## Check that it works

The host writes `active-tab.json` under `$XDG_STATE_HOME/drifty/browser-bridge`
(or `~/.local/state/drifty/browser-bridge`). With a browser tab focused:

```bash
src-tauri/target/debug/drifty-browser-proof
```

It prints the focused window and, only when the bridge tab is proven to belong
to it, a `browser` object with the site. Without proof it prints
`"browser": null` and a reason — no URL is guessed.

## Remove

Use `drifty-browser-host --uninstall-manifests`, then remove the extension from
the browser. The host deletes its snapshot when the native port closes.

## Scope

Manifest registration covers Firefox (and Gecko forks such as Zen that read
`~/.mozilla`), Chrome, Chromium and Brave. Edge, Vivaldi, Opera and Flatpak
builds use other locations and are not claimed yet. The extension sends the
tab title, URL, domain, tab id and browser window
id; the Rust proof additionally checks the focused window's class, pid and
`/proc/<pid>/exe` before that URL becomes a site visit.
