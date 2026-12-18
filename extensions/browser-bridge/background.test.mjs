import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { setImmediate } from 'node:timers/promises';
import { dirname, resolve } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const directory = dirname(fileURLToPath(import.meta.url));
const source = readFileSync(resolve(directory, 'background.js'), 'utf8');

const PAGE_TAB = {
  id: 17,
  windowId: 3,
  active: true,
  url: 'https://www.example.com/watch?v=abc123def45',
  title: 'Example Docs',
};

async function harness({
  browserName = 'Firefox',
  tabs = [PAGE_TAB],
  incognito = false,
  focused = true,
} = {}) {
  const posted = [];
  const calls = { getLastFocused: [], query: [], get: [], update: [], remove: [], connectNative: [] };
  const nativeListeners = [];
  const port = {
    postMessage(message) {
      // The browser serialises port messages; mirror that so a non-JSON field
      // cannot pass the test by accident.
      posted.push(JSON.parse(JSON.stringify(message)));
    },
    onMessage: { addListener(listener) { nativeListeners.push(listener); } },
    onDisconnect: { addListener() {} },
  };
  const chrome = {
    runtime: {
      lastError: undefined,
      connectNative(host) {
        calls.connectNative.push(host);
        return port;
      },
      getBrowserInfo(callback) {
        callback({ name: browserName });
      },
    },
    tabs: {
      query(info, callback) { calls.query.push(info); callback(tabs); },
      get(id, callback) { calls.get.push(id); callback(tabs.find((tab) => tab.id === id)); },
      update(id, info, callback) {
        calls.update.push([id, JSON.parse(JSON.stringify(info))]);
        callback?.();
      },
      remove(id, callback) { calls.remove.push(id); callback?.(); },
      onActivated: { addListener() {} },
      onUpdated: { addListener() {} },
      onRemoved: { addListener() {} },
    },
    windows: {
      WINDOW_ID_NONE: -1,
      getLastFocused(info, callback) {
        calls.getLastFocused.push(info);
        callback({
          id: 3, focused, incognito, state: 'normal',
          left: 10, top: 20, width: 1200, height: 800, tabs,
        });
      },
      onFocusChanged: { addListener() {} },
      onBoundsChanged: { addListener() {} },
      onRemoved: { addListener() {} },
    },
  };
  const context = vm.createContext({
    chrome,
    console,
    URL,
    Date,
    setTimeout: () => 1,
    setInterval: () => 1,
    clearTimeout: () => {},
  });
  vm.runInContext(source, context, { filename: 'background.js' });
  // The script publishes on load; let that async call settle before dropping
  // its message so each assertion sees exactly what its own call produced.
  await setImmediate();
  posted.length = 0;
  calls.query.length = 0;
  return { context, posted, calls, nativeListeners };
}

test('connects only to the local native host', async () => {
  const { calls } = await harness();
  await setImmediate();
  assert.deepEqual(calls.connectNative, ['so.drifty.browser_bridge']);
});

test('publishes the exact active-tab shape the host deserialises', async () => {
  const { context, posted } = await harness();
  await context.publish();
  assert.equal(posted.length, 1);
  const message = posted[0];
  assert.deepEqual(Object.keys(message).sort(), [
    'browserFamily', 'observedAt', 'product', 'sequence', 'session', 'tab', 'type',
    'version', 'window',
  ]);
  assert.equal(message.version, 1);
  assert.equal(message.type, 'active-tab');
  assert.equal(message.browserFamily, 'firefox');
  assert.equal(message.product, 'firefox');
  assert.match(message.observedAt, /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d\d\dZ$/);
  assert.match(message.session, /\S/);
  assert.deepEqual(message.window, {
    id: 3, focused: true, incognito: false, state: 'normal',
    left: 10, top: 20, width: 1200, height: 800,
  });
  assert.deepEqual(message.tab, {
    id: 17,
    windowId: 3,
    url: PAGE_TAB.url,
    domain: 'example.com',
    title: 'Example Docs',
  });
});

test('a private window publishes a flag and no page at all', async () => {
  const { context, posted } = await harness({ incognito: true });
  await context.publish();
  assert.equal(posted.length, 1);
  assert.equal(posted[0].type, 'private-window');
  assert.equal(posted[0].window.incognito, true);
  assert.equal(posted[0].tab, undefined);
  const serialized = JSON.stringify(posted[0]);
  assert.ok(!serialized.includes(PAGE_TAB.url));
  assert.ok(!serialized.includes(PAGE_TAB.title));
});

test('a background browser window is reported as not focused', async () => {
  const { context, posted } = await harness({ focused: false });
  await context.publish();
  assert.equal(posted[0].window.focused, false);
});

test('a non-http tab clears the snapshot instead of guessing a site', async () => {
  const { context, posted } = await harness({
    tabs: [{ id: 18, windowId: 3, active: true, url: 'file:///etc/passwd', title: 'local' }],
  });
  await context.publish();
  assert.equal(posted[0].type, 'active-tab-cleared');
  assert.equal(posted[0].reason, 'no-http-tab');
  assert.equal(posted[0].tab, undefined);
});

test('a Chromium browser reports the chromium family', async () => {
  const { context, posted } = await harness({ browserName: 'Chromium' });
  await context.publish();
  assert.equal(posted[0].browserFamily, 'chromium');
});

test('a requested tab action reports a command-result the host accepts', async () => {
  const { context, posted, calls, nativeListeners } = await harness();
  assert.equal(nativeListeners.length, 1);
  nativeListeners[0]({
    version: 1,
    type: 'activate-tab',
    requestId: 'request-1',
    tabId: 17,
    expectedUrl: PAGE_TAB.url,
  });
  await setImmediate();
  assert.deepEqual(calls.get, [17]);
  assert.deepEqual(calls.update, [[17, { active: true }]]);
  assert.deepEqual(calls.remove, []);
  assert.equal(posted.length, 1);
  assert.deepEqual(Object.keys(posted[0]).sort(), ['error', 'ok', 'requestId', 'type', 'version']);
  assert.deepEqual(posted[0], {
    version: 1,
    type: 'command-result',
    requestId: 'request-1',
    ok: true,
    error: null,
  });
});

test('a tab whose URL changed refuses the command', async () => {
  const { posted, nativeListeners, calls } = await harness();
  nativeListeners[0]({
    version: 1,
    type: 'close-tab',
    requestId: 'request-2',
    tabId: 17,
    expectedUrl: 'https://other.example/',
  });
  await setImmediate();
  assert.deepEqual(calls.remove, []);
  assert.equal(posted[0].ok, false);
  assert.equal(posted[0].error, 'tab-url-mismatch');
  assert.equal(posted[0].type, 'command-result');
});
