// Read-only window reporter for the local Drifty tracker.
//
// GNOME Shell exposes no focused-window API to ordinary clients, so the
// tracker cannot see the active window without an extension. This one writes
// the focused window (and the windows of the same process, for uniqueness
// checks) to a private runtime file. It has no network access, no settings and
// does nothing else.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import { Extension } from 'resource:///org/gnome/shell/extensions/extension.js';

const STATE_VERSION = 1;
const HEARTBEAT_SECONDS = 5;

function statePath() {
  const runtime = GLib.getenv('XDG_RUNTIME_DIR');
  if (!runtime) return null;
  const directory = GLib.build_filenamev([runtime, 'drifty']);
  GLib.mkdir_with_parents(directory, 0o700);
  try {
    Gio.File.new_for_path(directory).set_attribute_uint32(
      'unix::mode', 0o700, Gio.FileQueryInfoFlags.NONE, null);
  } catch {
    // A directory we do not own will fail the tracker's ownership check.
  }
  return GLib.build_filenamev([directory, 'gnome-window.json']);
}

function windowInfo(window) {
  if (!window) return null;
  const rect = window.get_frame_rect();
  return {
    id: window.get_id(),
    title: window.get_title() || '',
    wmClass: window.get_wm_class() || '',
    wmClassInstance: window.get_wm_class_instance() || '',
    pid: window.get_pid() || 0,
    bounds: {
      left: rect.x,
      top: rect.y,
      width: rect.width,
      height: rect.height,
    },
  };
}

export default class DriftyWindowExtension extends Extension {
  enable() {
    this._path = statePath();
    this._focusId = global.display.connect('notify::focus-window', () => this._write());
    this._timer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, HEARTBEAT_SECONDS, () => {
      this._write();
      return GLib.SOURCE_CONTINUE;
    });
    this._write();
  }

  disable() {
    if (this._focusId) {
      global.display.disconnect(this._focusId);
      this._focusId = 0;
    }
    if (this._timer) {
      GLib.source_remove(this._timer);
      this._timer = 0;
    }
    if (this._path) {
      try {
        Gio.File.new_for_path(this._path).delete(null);
      } catch {
        // Already gone.
      }
      this._path = null;
    }
  }

  _write() {
    if (!this._path) return;
    const focused = global.display.focus_window;
    const focusedPid = focused ? focused.get_pid() : 0;
    const windows = focusedPid
      ? global.get_window_actors()
        .map((actor) => actor.meta_window)
        .filter((window) => window && window.get_pid() === focusedPid)
        .map(windowInfo)
      : [];
    const payload = {
      version: STATE_VERSION,
      updatedAt: new Date().toISOString(),
      focused: windowInfo(focused),
      windows,
    };
    try {
      // Atomic replace; the containing directory is 0700, and the file is
      // tightened to 0600 immediately after creation.
      GLib.file_set_contents(this._path, JSON.stringify(payload));
      Gio.File.new_for_path(this._path).set_attribute_uint32(
        'unix::mode', 0o600, Gio.FileQueryInfoFlags.NONE, null);
    } catch {
      // The tracker treats an unreadable state as unavailable.
    }
  }
}
