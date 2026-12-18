// Local-only bridge: the only destination is the stdio native host installed
// next to Drifty. No fetch, no remote endpoints, no analytics.
const HOST_NAME = 'so.drifty.browser_bridge';
const PROTOCOL_VERSION = 1;
const HEARTBEAT_MS = 2_000;
const RECONNECT_MS = 1_000;
const MAX_TITLE_LENGTH = 512;

// Firefox provides both namespaces; its `chrome` namespace keeps the callback
// form, so preferring it gives one calling convention in both browsers. The
// promise-only `browser` namespace is a fallback for engines that lack `chrome`.
const api = typeof chrome !== 'undefined' ? chrome : browser;
const PROMISE_API = typeof chrome === 'undefined';

// Identifies this extension process so a restarted service worker's sequence
// numbers are never mistaken for a replay of the previous epoch.
const SESSION_ID = (() => {
  try {
    if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  } catch {
    // Older engines without crypto.randomUUID fall through.
  }
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
})();

let port = null;
let sequence = 0;
let reconnectTimer = null;

function invoke(fn, ...args) {
  if (PROMISE_API) return fn(...args);
  return new Promise((resolve, reject) => {
    fn(...args, (value) => {
      const error = api.runtime.lastError;
      if (error) reject(new Error(error.message));
      else resolve(value);
    });
  });
}

function scheduleConnect() {
  if (reconnectTimer !== null) return;
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    connect();
  }, RECONNECT_MS);
}

function connect() {
  if (port) return;
  try {
    port = api.runtime.connectNative(HOST_NAME);
  } catch {
    // The host has not been registered yet. Retry without losing tab events.
    scheduleConnect();
    return;
  }
  port.onMessage.addListener(handleNativeMessage);
  port.onDisconnect.addListener(() => {
    // The host clears its snapshot when the port closes.
    port = null;
    scheduleConnect();
  });
}

function send(message) {
  if (!port) return false;
  try {
    port.postMessage(message);
    return true;
  } catch {
    port = null;
    scheduleConnect();
    return false;
  }
}

async function browserFamily() {
  const getInfo = api.runtime.getBrowserInfo;
  if (typeof getInfo === 'function') {
    try {
      const info = await invoke(getInfo.bind(api.runtime));
      if (info && /firefox|librewolf|waterfox|floorp|zen/i.test(info.name || '')) return 'firefox';
    } catch {
      // Chromium has no getBrowserInfo; its default family is enough.
    }
  }
  return 'chromium';
}

async function browserProduct(family) {
  if (family === 'firefox') {
    try {
      const info = await invoke(api.runtime.getBrowserInfo.bind(api.runtime));
      const name = String(info?.name || 'firefox').toLowerCase().replace(/[^a-z0-9]+/g, '-');
      return name.replace(/^-+|-+$/g, '').slice(0, 64) || 'firefox';
    } catch {
      return 'firefox';
    }
  }
  const agent = globalThis.navigator?.userAgent || '';
  if (/\bEdg\//.test(agent)) return 'edge';
  if (/\bOPR\//.test(agent)) return 'opera';
  if (/\bVivaldi\//.test(agent)) return 'vivaldi';
  if (/\bBrave\//.test(agent)) return 'brave';
  if (/\bChrome\//.test(agent)) return 'chrome';
  return 'chromium';
}

// Bounds are corroboration for the tracker's OS-window association, never an
// OS window handle: a browser window ID is internal to the browser.
function browserWindow(win) {
  const numberOrNull = (value) => (typeof value === 'number' && Number.isFinite(value) ? value : null);
  return {
    id: win.id,
    focused: win.focused === true,
    incognito: win.incognito === true,
    state: typeof win.state === 'string' ? win.state.slice(0, 32) : null,
    left: numberOrNull(win.left),
    top: numberOrNull(win.top),
    width: numberOrNull(win.width),
    height: numberOrNull(win.height),
  };
}

async function publish() {
  connect();
  if (!port) return;
  let win;
  try {
    win = await invoke(api.windows.getLastFocused, { populate: true, windowTypes: ['normal'] });
  } catch {
    return;
  }
  if (!win || typeof win.id !== 'number') return;
  const family = await browserFamily();
  const product = await browserProduct(family);
  const window = browserWindow(win);
  const tab = Array.isArray(win.tabs) ? win.tabs.find((candidate) => candidate.active) : null;
  const observedAt = new Date().toISOString();

  // Private context is a flag, never a page. No URL or title is read here, so
  // a private tab cannot leak even if the rest of this function is wrong.
  if (window.incognito || tab?.incognito === true) {
    send({
      version: PROTOCOL_VERSION,
      type: 'private-window',
      sequence: ++sequence,
      observedAt,
      browserFamily: family,
      product,
      session: SESSION_ID,
      window,
    });
    return;
  }

  // The host accepts http(s) tabs only; never send a file, extension or
  // internal page as a site visit.
  if (!tab || !tab.url || !/^https?:\/\//i.test(tab.url)) {
    send({
      version: PROTOCOL_VERSION,
      type: 'active-tab-cleared',
      sequence: ++sequence,
      observedAt,
      reason: 'no-http-tab',
    });
    return;
  }
  let domain;
  try {
    domain = new URL(tab.url).hostname.replace(/^www\./i, '');
  } catch {
    return;
  }
  send({
    version: PROTOCOL_VERSION,
    type: 'active-tab',
    sequence: ++sequence,
    observedAt,
    browserFamily: family,
    product,
    session: SESSION_ID,
    window,
    tab: {
      id: tab.id,
      windowId: tab.windowId,
      url: tab.url,
      domain,
      title: String(tab.title || '').slice(0, MAX_TITLE_LENGTH),
    },
  });
}

function commandResult(requestId, ok, error) {
  send({
    version: PROTOCOL_VERSION,
    type: 'command-result',
    requestId: String(requestId || '').slice(0, 128),
    ok,
    error: error ? String(error).slice(0, 128) : null,
  });
}

function handleNativeMessage(message) {
  if (!message || message.version !== PROTOCOL_VERSION) return;
  if (message.type !== 'activate-tab' && message.type !== 'close-tab') return;
  void (async () => {
    try {
      // The host's command carries an exact expected URL. Refuse a tab whose
      // address changed since the command was issued.
      const tab = await invoke(api.tabs.get, message.tabId);
      if (!tab || tab.url !== message.expectedUrl) {
        commandResult(message.requestId, false, 'tab-url-mismatch');
        return;
      }
      if (message.type === 'activate-tab') {
        await invoke(api.tabs.update, tab.id, { active: true });
      } else {
        await invoke(api.tabs.remove, tab.id);
      }
      commandResult(message.requestId, true, null);
    } catch {
      commandResult(message.requestId, false, 'command-failed');
    }
  })();
}

api.tabs.onActivated.addListener(() => { void publish(); });
api.tabs.onUpdated.addListener((_tabId, changeInfo) => {
  if (changeInfo.status === 'complete' || 'url' in changeInfo || 'title' in changeInfo) {
    void publish();
  }
});
api.windows.onFocusChanged.addListener((windowId) => {
  if (windowId !== api.windows.WINDOW_ID_NONE) void publish();
});
// Not every engine has these events; a missing listener must not break capture.
api.windows.onBoundsChanged?.addListener(() => { void publish(); });
api.windows.onRemoved?.addListener(() => { void publish(); });
api.tabs.onRemoved?.addListener(() => { void publish(); });
setInterval(() => { void publish(); }, HEARTBEAT_MS);
void publish();
