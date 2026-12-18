# Browser Integration

**Question:** how do we obtain browser URLs, tab identity, window identity and private state
on Linux, and bind them to the correct operating-system window?

**Short answer:** a WebExtension is the only reliable source of tab/window/private metadata.
A native messaging host can bind the extension to a browser process. Binding that to an exact
OS window is bounded corroboration - PID lineage + window bounds + title + sequence + a learned
window mapping - never an exact handle match. The current title-only proof is not enough.

---

## 1. What the existing platforms do (baseline)

| Platform | URL source | Association | Private signal |
| --- | --- | --- | --- |
| macOS | AppleScript tab matching, AX address bar, Swift AX helper, history fallback | Exact frontmost app/PID/bundle, AX window identity before/after, bounds ±2 px in the native host | Scripting window `mode`, Dia identifier, Safari/Gecko AX markers, title labels |
| Windows | PowerShell UI Automation Document `ValuePattern` from the focused HWND | HWND-local: focused Document must descend from the exact foreground window; final HWND/PID/title re-check | Gecko indicator, Vivaldi indicator, profile-button labels, Edge title, Chromium root-view label for clue refusal |
| Linux stack | Extension `active-tab.json` only | Class + `/proc/<pid>/exe` family + exact title/suffix + 5 s freshness | None |

Details in [CROSS_PLATFORM_FEATURE_MATRIX.md](CROSS_PLATFORM_FEATURE_MATRIX.md) and
[EXISTING_LINUX_IMPLEMENTATION.md](EXISTING_LINUX_IMPLEMENTATION.md).

The existing Linux proof (`src-tauri/src/bin/drifty-browser-proof.rs:379-438`) is a useful
validator but its guarantee stops at "the focused window is the same browser product family
and its title is consistent with the tab". It cannot distinguish two windows of the same
product showing the same title.

---

## 2. The WebExtension layer

### 2.1 One extension, two engines

The current Linux extension (`extensions/browser-bridge`, branch `pr/linux-browser-extension`)
uses only `tabs` and `nativeMessaging` and is written against the `chrome` namespace with a
`browser` fallback (`background.js:9-13`). This is the right compatibility shape.

| Concern | Chromium (Chrome, Chromium, Brave, Edge, Vivaldi, Opera, Whale) | Gecko (Firefox, Zen, LibreWolf, Floorp, Waterfox) |
| --- | --- | --- |
| Background | MV3 service worker (`"background": {"service_worker": ...}`) | MV3 service worker or MV2 background scripts; the stack uses `background.js` scripts for Firefox |
| Promise style | `chrome.*` callbacks (MV3 also supports promises in many APIs) | `browser.*` promises; `chrome.*` callbacks also exist |
| Extension ID | Derived from the public `key` in the manifest | `browser_specific_settings.gecko.id` (`browser-bridge@drifty.so`) |
| Native host manifest | `allowed_origins: ["chrome-extension://<id>/"]` | `allowed_extensions: ["browser-bridge@drifty.so"]` |
| Private mode | User must enable "Allow in incognito"; `incognito` on `windows.Window` and `tabs.Tab` | User must grant "Run in Private Windows"; `incognito` on window/tab |
| Product identity | No browser-info API; use UA or manifest | `runtime.getBrowserInfo()` gives name/version |

Sources: <https://developer.chrome.com/docs/extensions/reference/api/windows>,
<https://developer.chrome.com/docs/extensions/reference/api/tabs>,
<https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions/API/windows/Window>,
<https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions/manifest.json/incognito>,
<https://support.mozilla.org/en-US/kb/extensions-private-browsing>.

### 2.2 What the extension can actually know

Available with the `tabs` permission (and window APIs):

- active tab: `id`, `windowId`, `url`, `title`, `incognito`, `active`, `status`, `favIconUrl`
- browser window: `id`, `focused`, `incognito`, `state`, `type`, `left`, `top`, `width`,
  `height` (Chrome and Firefox document these properties, with "may not be assigned" caveats),
  and Firefox additionally exposes `title`
- events: `tabs.onActivated`, `tabs.onUpdated`, `windows.onFocusChanged`, `tabs.onRemoved`,
  `windows.onBoundsChanged` (Chrome 86+)

**Not available:** the OS/compositor window handle, the X11 XID or Hyprland address, the
process ID of the browser, global screen coordinates on Wayland (Wayland clients are not told
where their windows are), or a guarantee that a message came from a particular tab object.

Sources: Chrome `windows` API (<https://developer.chrome.com/docs/extensions/reference/api/windows>),
Firefox `windows.Window`
(<https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions/API/windows/Window>).

---

## 3. Native messaging

### 3.1 Transport

The browser launches the native host as a child process and speaks 4-byte native-endian length
+ JSON over stdin/stdout. The Rust host already implements and bounds this
(`src-tauri/src/bin/drifty-browser-host.rs:11-12, 362-388`).

### 3.2 Manifest locations on Linux

| Browser | Per-user manifest directory |
| --- | --- |
| Chrome | `~/.config/google-chrome/NativeMessagingHosts/` |
| Chrome for Testing | `~/.config/google-chrome-for-testing/NativeMessagingHosts/` |
| Chromium | `~/.config/chromium/NativeMessagingHosts/` |
| Brave | `~/.config/BraveSoftware/Brave-Browser/NativeMessagingHosts/` |
| Edge | `~/.config/microsoft-edge/NativeMessagingHosts/` |
| Vivaldi | `~/.config/vivaldi/NativeMessagingHosts/` |
| Opera | `~/.config/opera/NativeMessagingHosts/` |
| Firefox family | `~/.mozilla/native-messaging-hosts/` (Firefox 164+ may also read `$XDG_CONFIG_HOME/mozilla/native-messaging-hosts/`) |

System-wide: `/etc/opt/chrome/native-messaging-hosts/`, `/etc/chromium/native-messaging-hosts/`,
`/usr/lib/mozilla/native-messaging-hosts/`.

Sources: <https://developer.chrome.com/docs/extensions/develop/concepts/native-messaging>,
<https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions/Native_manifests>.

### 3.3 Security properties

- The manifest is user-writable; the host executable path is absolute. A same-user process can replace either.
- Chromium passes the caller origin to the host; the host should verify it. Firefox enforces `allowed_extensions`.
- The host can inspect `/proc/<ppid>` ancestry to identify the browser process. **This must be measured on Linux** for Chrome and Firefox; do not assume the direct parent is the browser process.
- Directory `0700` and files `0600` protect against *other users*, not against same-user malware. No cryptographic scheme can fix that while the key lives in the same user's session.
- Flatpak and Snap browsers are sandboxed and generally cannot execute a host binary or read manifests outside their sandbox without explicit overrides. Treat them as unsupported unless the user adds a filesystem override.

The existing host's manifest ownership check is good
(`drifty-browser-host.rs:565-614`); the missing piece is file-mode enforcement and browser
parent validation.

---

## 4. Identity and association

### 4.1 Identifier inventory

| Identifier | Produced by | Available to tracker | Available to extension | Available to host | Maps to OS window? |
| --- | --- | --- | --- | --- | --- |
| Compositor window ID (Hyprland address, KWin UUID, GNOME Meta.Window id, Sway con_id, niri id, X11 XID) | compositor | Yes | No | No | It *is* the OS window |
| PID | compositor / `/proc` | Yes | No | Yes (parent lineage) | Yes, process level |
| Executable path / start time | `/proc` | Yes | No | Yes | Yes, process level |
| Browser window ID | browser | Via bridge | Yes | Yes | No |
| Tab ID | browser | Via bridge | Yes | Yes | No |
| Window title | compositor and browser | Yes | Yes (tab/title) | No | No, but correlated |
| Window bounds | compositor | Yes | Yes (browser window) | No | Correlated, not exact |
| `focused` | browser | Via bridge | Yes | Yes | Correlated |
| `incognito` | browser | Via bridge | Yes | Yes | Window-level |
| Sequence / timestamps | host/extension | Yes | Yes | Yes | No |

### 4.2 What can genuinely be correlated

1. **Browser process ↔ OS window:** strong. The compositor names the focused window's PID;
   the host can resolve the browser PID from its parent chain. If they are the same process
   (or one is an ancestor), the extension belongs to that browser instance.
2. **Browser window ↔ OS window:** probabilistic. Bounds (width/height, plus position on X11)
   and title are shared properties. When a single OS window of that browser PID matches, the
   evidence is strong. When several match, it is not proof.
3. **Tab ↔ browser window:** exact inside the browser (`tab.windowId`, `tab.active`).
4. **Private state:** exact when the extension is allowed in private windows (`incognito`).

### 4.3 What cannot be correlated reliably

- The exact OS window handle from inside the extension. No browser API exposes it.
- Two same-sized, same-titled windows of the same browser. Geometry and title cannot separate them.
- A private window's identity when the extension is not allowed in private mode.
- Global window position on Wayland. The browser does not know it; only size and state are usable.
- That a message came from a specific tab object rather than the extension's single background
  context. Sequence numbers and re-validation mitigate staleness, not identity.

Do not claim exact window attribution. The honest contract is: "URL belongs to the focused
browser window with high confidence when all corroborating signals agree; otherwise app-only."

### 4.4 Recommended association algorithm (Linux)

```
inputs:
  W  = focused OS window {class, title, pid, start_time, window_id, bounds, xwayland}
  S  = bridge snapshot {browser_pid, product, family, window_id, tab_id, focused,
                        bounds, state, incognito, url, domain, title, sequence, received_at}

1. reject unless S is fresh (<= 2 s) and sequence is greater than the last accepted one
2. reject unless W.pid and S.browser_pid share an ancestry (same UID, bounded depth,
   /proc start times consistent)
3. if S.incognito: mark private_window = true; never read or store url/title; stop
4. reject unless S.focused and S.window_id is present
5. title: W.title == S.title, or W.title starts with S.title + a known product separator
   (" - ", " — ", " – ") and a known product suffix
6. bounds: if both width/height are known, require |Δ| <= tolerance
   (frame vs client and HiDPI differences require measurement; start at 8 px).
   On X11 also compare left/top (<= 8 px). On Wayland never trust left/top.
7. uniqueness: enumerate OS windows of the browser process; accept only if exactly one
   matches title+bounds (or a validated cache entry resolves it)
8. cache the mapping (browser_pid, browser_window_id) <-> (compositor window_id) for the
   lifetime of both; invalidate on process exit, sequence reset, bounds change or title change
   that no longer matches
9. re-read W after the association; discard the whole sample if it changed
10. confidence: 0.8 when steps 1-9 pass; 0 when any fails. Never guess a URL from the title.
```

Step 7 can borrow the macOS host's proven idea: three owner snapshots must agree and exactly
one window must match the extension's bounds
(`services/tracker-python/app/tracker/browser_content_host.py:49-77`).

### 4.5 Protocol v2 (recommended)

Keep the v1 fields and add:

```json
{
  "version": 2,
  "type": "active-tab",
  "sequence": 42,
  "observedAt": "2026-12-18T10:00:00Z",
  "browserFamily": "chromium",
  "product": "brave",
  "window": {
    "id": 7, "focused": true, "incognito": false,
    "state": "normal", "left": 100, "top": 80, "width": 1280, "height": 800
  },
  "tab": {
    "id": 19, "active": true, "url": "https://example.com/",
    "domain": "example.com", "title": "Example"
  }
}
```

Host-enriched snapshot file (one file per browser PID, `0700` directory, `0600` file):

```json
{
  "version": 2,
  "sequence": 42,
  "receivedAtEpochMs": 1766000000000,
  "browserPid": 1234,
  "browserStartTime": 987654,
  "product": "brave",
  "browserFamily": "chromium",
  "window": { "...": "as above" },
  "tab": { "...": "as above" }
}
```

Backward compatibility: the host keeps reading v1 messages, writes them with
`"association": "title-only"`, and the consumer gives them lower confidence.

---

## 5. Private / incognito handling

### What is possible

- If the extension is allowed in private windows, `incognito` is authoritative on both
  Chromium and Gecko. The extension should send the private flag and **no URL or title**.
- The tracker sets `private_window = True`; `capture_policy` then skips the sample by default
  (`capture_policy.py:149-155`).
- If the user chooses "record private windows", decide deliberately whether to record only
  app/time or also the URL. **Recommendation:** never transmit private URLs from the extension;
  record app/time only. This is stricter than macOS and should be an explicit product decision
  ([DECISIONS_AND_OPEN_QUESTIONS.md](DECISIONS_AND_OPEN_QUESTIONS.md)).

### What is not possible

- Detecting private windows when the extension is not allowed there. Title labels are
  localized and inconsistent; they are a hint, never authority.
- Guaranteeing that a stale normal-window snapshot is not attributed to a private window.
  Mitigations: require `focused`, title prefix and PID lineage; if the private window is
  invisible to the extension, its focus should yield no matching focused window. **Measure**
  `windows.onFocusChanged` behavior in this case; do not assume.

### Extension install-time consent

Chromium "Allow in incognito" and Firefox "Run in Private Windows" are user choices. The app
should explain why private access is requested and what is sent (only a flag), and it must
work correctly when the user declines.

---

## 6. Snapshot lifecycle and races

| Event | Desired behavior |
| --- | --- |
| Extension connects | Host validates origin, resolves browser PID, writes a fresh snapshot |
| Tab activates / navigates / title changes | Extension publishes with a monotonically increasing sequence |
| Window focus changes | Extension publishes the focused window (`WINDOW_ID_NONE` clears the focused field) |
| Browser window closes | Extension clears or publishes the new focused window |
| Extension disconnects / browser exits | Host clears the snapshot on stdin EOF |
| Host crashes | Snapshot remains but goes stale; consumer rejects after 2-5 s |
| Browser restarts | New PID and new sequence epoch; old files are invalidated by PID/start time |
| Two browser instances | Separate per-PID snapshots; association uses the focused window's PID |
| Clock changes | Use `receivedAtEpochMs` with a small future-skew allowance, as v1 does |
| Rapid tab switch | Consumer requires sequence monotonicity and re-reads the OS window |

The v1 stack only has the age check and a global file; v2 closes the rest.

---

## 7. Browser-specific notes

- **Chrome / Chromium / Brave / Edge / Vivaldi / Opera / Whale:** Chromium native messaging;
  incognito is opt-in. Private windows are labeled inconsistently in titles. Chromium exposes
  the `incognito` flag when allowed.
- **Firefox / Zen / LibreWolf / Floorp / Waterfox:** Gecko manifests in `~/.mozilla`; private
  access is opt-in; unsigned temporary extensions disappear on restart. AMO signing is needed
  for a real install.
- **Flatpak / Snap browsers:** sandboxed; native messaging requires filesystem overrides or is
  impossible. Document as unsupported or provide explicit instructions.
- **Browser multiple profiles:** each profile can run its own browser process or share one.
  The host is launched per browser process, so PID-based snapshots handle this; profile names
  are available through the extension only if it asks the right APIs.

---

## 8. Recommended architecture

1. **One WebExtension** for Chromium and Gecko, v2 protocol, minimal permissions, no network.
2. **One native host** (`drifty-browser-host`) per browser process, writing
   `$XDG_RUNTIME_DIR/drifty/browser-bridge/<browser-pid>.json` with `0700`/`0600`.
3. **Association in the Linux capture layer**, which already owns the focused-window
   snapshot: PID lineage + bounds + title + incognito + sequence + learned mapping.
4. **Private windows:** flag only; no URL; capture policy applies.
5. **Install UX:** the app installs host manifests for every detected browser and links to
   the extension store page; it never silently installs an extension.
6. **No CDP, no debug ports, no title-only acceptance.** See
   [DECISIONS_AND_OPEN_QUESTIONS.md](DECISIONS_AND_OPEN_QUESTIONS.md).

---

## 9. Implementation status (2026-12-18)

The v2 design above is implemented on `agent/linux-portability`:

- **Extension (`extensions/browser-bridge/background.js`):** reads
  `windows.getLastFocused({populate: true})`, reports the focused window's ID, bounds,
  state, incognito flag, product and a per-process session ID. A private window sends
  `private-window` with no tab, URL or title. A background window is sent with
  `focused: false` so the host can ignore it.
- **Host (`src-tauri/src/bin/drifty-browser-host.rs`):** resolves the browser process from
  `/proc` ancestry (main process only, not zygotes), writes one snapshot per browser PID
  under `$XDG_RUNTIME_DIR/drifty/browser-bridge` (0700 directory, 0600 file), records the
  browser PID/start time, rejects background-window overwrites, tracks sequence numbers,
  and clears its snapshot at disconnect. Manifests are registered for Firefox-family,
  Chrome, Chromium, Brave, Edge, Vivaldi, Opera and Whale.
- **Association (`services/tracker-python/app/tracker/linux_browser.py`):** strict
  snapshot parsing and freshness (3 s), PID lineage through `/proc`, executable family
  check, tab/window agreement, URL/domain agreement, title + product suffix, bounds
  (size always; position only on X11), uniqueness among the browser's windows, and a
  bounded learned mapping. Confidence is 0.8 for a unique match and 0.7 for a learned
  mapping; ambiguity returns no URL.
- **Private policy:** a positive `incognito` flag sets `private_window=True`, never
  carries page data, and is skipped by the default capture policy.

### Tested

- 12 extension tests with mocked browser APIs and a mocked native port.
- 17 host Rust tests, including per-PID paths, private messages, background-window
  rejection and file/directory modes.
- Python association tests for stale/future snapshots, domain and window mismatches,
  incognito misuse, PID lineage, title matching, bounds, ambiguity, learned mapping and
  private handling.

### Not tested / remaining

- No real browser end-to-end run (extension → host → snapshot → association).
- Private-window behavior when the extension is *not* allowed in private windows has not
  been measured; it must fail closed by title/bounds/PID checks and could in principle
  still mis-associate a same-titled, same-sized private window.
- Wayland `left/top` from the extension is not trusted; only size is compared.
- Flatpak/Snap browsers cannot reach the host manifests without overrides.
- The extension is unsigned/unpacked; store distribution and a persistent Firefox install
  are future work.
- The consumer does not persist the last accepted sequence across samples; the atomic
  per-PID file plus freshness and the learned cache are the current replay bounds.
