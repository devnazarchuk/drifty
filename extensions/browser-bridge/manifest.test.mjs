import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const directory = dirname(fileURLToPath(import.meta.url));
const repository = resolve(directory, '../..');
const chromium = JSON.parse(readFileSync(resolve(directory, 'manifest.json'), 'utf8'));
const firefox = JSON.parse(readFileSync(resolve(directory, 'manifest-firefox.json'), 'utf8'));
const hostSource = readFileSync(
  resolve(repository, 'src-tauri/src/bin/drifty-browser-host.rs'),
  'utf8',
);
const backgroundSource = readFileSync(resolve(directory, 'background.js'), 'utf8');

function extensionIdFromKey(key) {
  const digest = createHash('sha256').update(Buffer.from(key, 'base64')).digest().subarray(0, 16);
  return [...digest].flatMap((byte) => [byte >> 4, byte & 0xf]).map((nibble) => String.fromCharCode(97 + nibble)).join('');
}

test('the Chromium origin is derived from the manifest key', () => {
  const id = extensionIdFromKey(chromium.key);
  assert.equal(id, 'ckicgbfoifnogcffhhokpfkbmfkadaah');
  assert.ok(hostSource.includes(`chrome-extension://${id}/`));
});

test('the Firefox id matches the host manifest constant', () => {
  const id = firefox.browser_specific_settings?.gecko?.id;
  assert.equal(id, 'browser-bridge@drifty.so');
  assert.ok(hostSource.includes(`const FIREFOX_EXTENSION_ID: &str = "${id}"`));
});

test('both manifests ask for the minimum local-only permissions', () => {
  for (const manifest of [chromium, firefox]) {
    assert.equal(manifest.manifest_version, 3);
    assert.deepEqual(manifest.permissions, ['tabs', 'nativeMessaging']);
    assert.equal(manifest.host_permissions, undefined);
  }
  assert.equal(chromium.background.service_worker, 'background.js');
  assert.deepEqual(firefox.background.scripts, ['background.js']);
  assert.equal(chromium.browser_specific_settings, undefined);
});

test('the background page talks only to the native host', () => {
  assert.match(backgroundSource, /connectNative\(HOST_NAME\)/);
  assert.match(backgroundSource, /so\.drifty\.browser_bridge/);
  assert.doesNotMatch(backgroundSource, /\bfetch\s*\(|XMLHttpRequest|WebSocket/);
});
