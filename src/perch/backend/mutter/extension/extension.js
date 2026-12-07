/*
 * Perch — GNOME Shell extension bridge.
 *
 * Authoritative design: docs/06-backend-stubs.md §Mutter / GNOME Shell.
 *
 * Responsibilities:
 *   - Export io.github.milnet01.Perch.Mutter1 on the session bus.
 *   - Enumerate windows + outputs, translating Mutter's shape into the
 *     JSON envelope that perch.backend.mutter._decode_window / _decode_output
 *     consume.
 *   - Implement set_geometry / set_state / close_window via
 *     Meta.Window.move_resize_frame and friends, honouring the
 *     unmaximize-then-move dance documented in docs/06.
 *   - Register hotkeys via Main.wm.addKeybinding.
 *
 * This file is a minimal scaffold, one source for every GNOME version
 * metadata.json lists. GNOME Shell extension APIs break every major
 * release; STATUS.md says how a version that breaks it is handled, and
 * SHELL_MAJOR below picks the calls that changed in GNOME 49.
 */

import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as Config from 'resource:///org/gnome/shell/misc/config.js';

const BUS_NAME = 'io.github.milnet01.Perch.Mutter';
const OBJECT_PATH = '/Mutter';
const INTERFACE_NAME = 'io.github.milnet01.Perch.Mutter1';

// Perch's backend owns this name on its own connection while it runs
// (docs/security-standards.md §D-Bus / X11 / KWin trust boundary). Every
// method but ping answers only the name's current owner.
const PERCH_NAME = 'io.github.milnet01.Perch';

// GNOME 49 removed Meta.Window.get_maximized() (is_maximized() replaces it)
// and dropped the MaximizeFlags argument of maximize() / unmaximize().
const SHELL_MAJOR = parseInt(Config.PACKAGE_VERSION.split('.')[0], 10);

// JSON reply envelope: success or typed error.
const OK = () => JSON.stringify({ok: true});
const ERR = (kind, message) => JSON.stringify({ok: false, error: kind, message});

// The service is on the session bus, so any peer at the same UID can call
// it -- including a Flatpak holding --socket=session-bus. Geometry fields
// therefore arrive untrusted (the caller check below aside) and are checked
// before they reach Mutter,
// rather than being handed to move_resize_frame as whatever JSON.parse
// produced. A non-finite or absurd value is a caller error, not a window
// to place somewhere impossible.
const COORD_LIMIT = 1000000;

function isCoord(value) {
    return Number.isInteger(value) && Math.abs(value) <= COORD_LIMIT;
}

function isExtent(value) {
    return Number.isInteger(value) && value > 0 && value <= COORD_LIMIT;
}

const INTERFACE_XML = `
<node>
  <interface name="${INTERFACE_NAME}">
    <method name="ping">
      <arg type="s" direction="out"/>
    </method>
    <method name="list_windows">
      <arg type="s" direction="out"/>
    </method>
    <method name="get_window">
      <arg type="s" direction="in" name="wid"/>
      <arg type="s" direction="out"/>
    </method>
    <method name="list_outputs">
      <arg type="s" direction="out"/>
    </method>
    <method name="current_workspace">
      <arg type="i" direction="out"/>
    </method>
    <method name="workspace_count">
      <arg type="i" direction="out"/>
    </method>
    <method name="set_geometry">
      <arg type="s" direction="in" name="request_json"/>
      <arg type="s" direction="out"/>
    </method>
    <method name="set_state">
      <arg type="s" direction="in" name="wid"/>
      <arg type="s" direction="in" name="state"/>
      <arg type="s" direction="out"/>
    </method>
    <method name="close_window">
      <arg type="s" direction="in" name="wid"/>
      <arg type="s" direction="out"/>
    </method>
    <method name="register_hotkey">
      <arg type="s" direction="in" name="callback_id"/>
      <arg type="s" direction="in" name="accel"/>
      <arg type="s" direction="out"/>
    </method>
    <method name="unregister_hotkey">
      <arg type="s" direction="in" name="callback_id"/>
    </method>
    <signal name="HotkeyFired">
      <arg type="s" name="callback_id"/>
    </signal>
  </interface>
</node>`;


class PerchMutterService {
    constructor() {
        this._dbus = Gio.DBusExportedObject.wrapJSObject(INTERFACE_XML, this);
        this._busId = 0;
        this._watchId = 0;
        this._perchOwner = null;  // unique name currently owning PERCH_NAME
        this._idleIds = new Set();
        this._hotkeys = new Map();  // callback_id -> gnome-shell action id
    }

    export() {
        this._dbus.export(Gio.DBus.session, OBJECT_PATH);
        this._busId = Gio.bus_own_name(
            Gio.BusType.SESSION,
            BUS_NAME,
            Gio.BusNameOwnerFlags.NONE,
            null,
            null,
            () => console.warn('Perch: lost session bus name')
        );
        this._watchId = Gio.bus_watch_name(
            Gio.BusType.SESSION,
            PERCH_NAME,
            Gio.BusNameWatcherFlags.NONE,
            (_conn, _name, owner) => { this._perchOwner = owner; },
            () => { this._perchOwner = null; }
        );
    }

    unexport() {
        for (const [callback_id] of this._hotkeys)
            this._unregisterHotkey(callback_id);
        for (const id of this._idleIds)
            GLib.source_remove(id);
        this._idleIds.clear();
        if (this._watchId) {
            Gio.bus_unwatch_name(this._watchId);
            this._watchId = 0;
        }
        this._dbus.unexport();
        if (this._busId) {
            Gio.bus_unown_name(this._busId);
            this._busId = 0;
        }
    }

    // ── Meta helpers ────────────────────────────────────────────────────

    _windowById(wid) {
        for (const w of global.display.list_all_windows())
            if (String(w.get_id()) === wid) return w;
        return null;
    }

    // A monitor's name is its connector (DP-1, HDMI-A-1), as on every other
    // backend; two identical monitors share a display name.
    _connectors() {
        const manager = global.backend.get_monitor_manager();
        const names = [];
        for (const logical of manager.get_logical_monitors()) {
            for (const monitor of logical.get_monitors()) {
                const connector = monitor.get_connector();
                const index = manager.get_monitor_for_connector(connector);
                if (index >= 0 && names[index] === undefined)
                    names[index] = connector;
            }
        }
        return names;
    }

    _monitorName(index, connectors = this._connectors()) {
        return connectors[index] ?? `Monitor-${index}`;
    }

    _isMaximized(w) {
        if (SHELL_MAJOR >= 49)
            return w.is_maximized();
        return w.get_maximized() === Meta.MaximizeFlags.BOTH;
    }

    _maximize(w) {
        if (SHELL_MAJOR >= 49)
            w.maximize();
        else
            w.maximize(Meta.MaximizeFlags.BOTH);
    }

    _unmaximize(w) {
        if (SHELL_MAJOR >= 49) {
            if (w.is_maximized())
                w.unmaximize();
        } else if (w.get_maximized() !== 0) {
            w.unmaximize(Meta.MaximizeFlags.BOTH);
        }
    }

    _describeWindow(w, connectors = this._connectors()) {
        const rect = w.get_frame_rect();
        return {
            id: String(w.get_id()),
            app_id: String(w.get_wm_class_instance() || '').toLowerCase(),
            wm_class: w.get_wm_class() || '',
            title: w.get_title() || '',
            pid: w.get_pid() || null,
            type: this._typeString(w.get_window_type()),
            state: this._stateString(w),
            x: rect.x, y: rect.y, w: rect.width, h: rect.height,
            monitor: this._monitorName(w.get_monitor(), connectors),
            desktop: w.get_workspace()?.index() ?? 0,
        };
    }

    // Popups map as KWin's do; a type Perch has no word for is 'unknown',
    // never 'normal', so tooltips and notifications are not placed.
    _typeString(metaType) {
        switch (metaType) {
            case Meta.WindowType.NORMAL:  return 'normal';
            case Meta.WindowType.DIALOG:  return 'dialog';
            case Meta.WindowType.MODAL_DIALOG: return 'dialog';
            case Meta.WindowType.SPLASHSCREEN: return 'splash';
            case Meta.WindowType.UTILITY: return 'utility';
            case Meta.WindowType.TOOLBAR: return 'toolbar';
            case Meta.WindowType.MENU:
            case Meta.WindowType.DROPDOWN_MENU:
            case Meta.WindowType.POPUP_MENU:
            case Meta.WindowType.COMBO:   return 'menu';
            case Meta.WindowType.DOCK:    return 'dock';
            case Meta.WindowType.DESKTOP: return 'desktop';
            default:                      return 'unknown';
        }
    }

    _stateString(w) {
        if (w.is_fullscreen()) return 'fullscreen';
        if (w.minimized)       return 'minimized';
        if (this._isMaximized(w)) return 'maximized';
        return 'normal';
    }

    _describeMonitor(index, connectors = this._connectors()) {
        const geom = global.display.get_monitor_geometry(index);
        const work = global.display.get_workspace_manager()
                          .get_active_workspace()
                          .get_work_area_for_monitor(index);
        const primaryIndex = global.display.get_primary_monitor();
        return {
            name: this._monitorName(index, connectors),
            x: geom.x, y: geom.y, w: geom.width, h: geom.height,
            work_area: {x: work.x, y: work.y, w: work.width, h: work.height},
            scale: global.display.get_monitor_scale(index),
            refresh_mhz: 0,  // Mutter doesn't expose mode refresh cleanly here
            is_primary: index === primaryIndex,
            is_connected: true,
        };
    }

    // ── D-Bus methods ───────────────────────────────────────────────────
    //
    // GJS hands a method named `<name>Async` the raw invocation, which is
    // how the caller is reached; each one checks it, then answers with
    // _reply. ping stays open so Perch can find the extension before its
    // backend has claimed PERCH_NAME.

    _fromPerch(invocation) {
        if (this._perchOwner !== null && invocation.get_sender() === this._perchOwner)
            return true;
        invocation.return_dbus_error('org.freedesktop.DBus.Error.AccessDenied',
            `only the owner of ${PERCH_NAME} may call this`);
        return false;
    }

    _reply(invocation, signature, value) {
        invocation.return_value(new GLib.Variant(`(${signature})`, [value]));
    }

    _guarded(invocation, signature, fn) {
        if (!this._fromPerch(invocation))
            return;
        let value;
        try {
            value = fn();
        } catch (e) {
            invocation.return_dbus_error('org.freedesktop.DBus.Error.Failed', String(e));
            return;
        }
        if (signature === null)
            invocation.return_value(null);
        else
            this._reply(invocation, signature, value);
    }

    pingAsync(_params, invocation) {
        this._reply(invocation, 's', '1.0.0');
    }

    list_windowsAsync(_params, invocation) {
        this._guarded(invocation, 's', () => {
            const connectors = this._connectors();
            return JSON.stringify(global.display.list_all_windows()
                .filter(w => !w.is_override_redirect())
                .map(w => this._describeWindow(w, connectors)));
        });
    }

    get_windowAsync([wid], invocation) {
        this._guarded(invocation, 's', () => {
            const w = this._windowById(wid);
            if (!w) return ERR('unknown_window', `no window with id ${wid}`);
            return JSON.stringify(this._describeWindow(w));
        });
    }

    list_outputsAsync(_params, invocation) {
        this._guarded(invocation, 's', () => {
            const connectors = this._connectors();
            const out = [];
            for (let i = 0; i < global.display.get_n_monitors(); i++)
                out.push(this._describeMonitor(i, connectors));
            return JSON.stringify(out);
        });
    }

    current_workspaceAsync(_params, invocation) {
        this._guarded(invocation, 'i',
            () => global.display.get_workspace_manager().get_active_workspace_index());
    }

    workspace_countAsync(_params, invocation) {
        this._guarded(invocation, 'i',
            () => global.display.get_workspace_manager().get_n_workspaces());
    }

    set_geometryAsync([request_json], invocation) {
        this._guarded(invocation, 's', () => this._setGeometry(request_json));
    }

    set_stateAsync([wid, state], invocation) {
        this._guarded(invocation, 's', () => this._setState(wid, state));
    }

    close_windowAsync([wid], invocation) {
        this._guarded(invocation, 's', () => {
            const w = this._windowById(wid);
            if (!w) return ERR('unknown_window', `no window with id ${wid}`);
            w.delete(global.get_current_time());
            return OK();
        });
    }

    register_hotkeyAsync([callback_id, accel], invocation) {
        this._guarded(invocation, 's', () => this._registerHotkey(callback_id, accel));
    }

    unregister_hotkeyAsync([callback_id], invocation) {
        this._guarded(invocation, null, () => this._unregisterHotkey(callback_id));
    }

    // ── Method bodies ───────────────────────────────────────────────────

    _setGeometry(request_json) {
        let req;
        try { req = JSON.parse(request_json); }
        catch { return ERR('unsupported', 'invalid request JSON'); }
        if (req === null || typeof req !== 'object' || Array.isArray(req))
            return ERR('unsupported', 'request must be a JSON object');
        if (!isCoord(req.x) || !isCoord(req.y) || !isExtent(req.w) || !isExtent(req.h))
            return ERR('unsupported', 'geometry must be integer x/y and positive w/h');
        if (req.desktop !== null && req.desktop !== undefined
            && !(Number.isInteger(req.desktop) && req.desktop >= 0))
            return ERR('unsupported', 'desktop must be a non-negative integer');
        if (req.monitor !== null && req.monitor !== undefined
            && typeof req.monitor !== 'string')
            return ERR('unsupported', 'monitor must be an output name');

        const w = this._windowById(req.id);
        if (!w) return ERR('unknown_window', `no window with id ${req.id}`);

        // Resolve the workspace and monitor before changing anything, so a
        // bad one fails the whole request rather than half of it.
        let ws = null;
        if (req.desktop !== null && req.desktop !== undefined) {
            ws = global.display.get_workspace_manager().get_workspace_by_index(req.desktop);
            if (!ws) return ERR('unknown_desktop', `no workspace ${req.desktop}`);
        }
        let monitorIndex = -1;
        if (req.monitor) {
            monitorIndex = this._connectors().indexOf(req.monitor);
            if (monitorIndex < 0)
                return ERR('unknown_output', `no monitor named ${req.monitor}`);
        }

        // Tiled / maximised windows ignore geometry writes — unmaximize
        // first (docs/06 §move_resize_frame caveats).
        this._unmaximize(w);
        if (ws) w.change_workspace(ws);
        if (monitorIndex >= 0) w.move_to_monitor(monitorIndex);

        // Idle-schedule the move: window-created + immediate write races
        // on Mutter, so we let the frame settle before asking.
        const id = GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
            this._idleIds.delete(id);
            if (w.get_display())
                w.move_resize_frame(true, req.x, req.y, req.w, req.h);
            return GLib.SOURCE_REMOVE;
        });
        this._idleIds.add(id);
        return OK();
    }

    _setState(wid, state) {
        const w = this._windowById(wid);
        if (!w) return ERR('unknown_window', `no window with id ${wid}`);
        switch (state) {
            case 'normal':
                if (w.is_fullscreen()) w.unmake_fullscreen();
                if (w.minimized) w.unminimize();
                this._unmaximize(w);
                return OK();
            case 'maximized':
                this._maximize(w);
                return OK();
            case 'minimized':
                w.minimize();
                return OK();
            case 'fullscreen':
                w.make_fullscreen();
                return OK();
            default:
                return ERR('unsupported', `unknown state ${state}`);
        }
    }

    _registerHotkey(callback_id, _accel) {
        if (this._hotkeys.has(callback_id))
            return OK();  // idempotent — already registered
        // addKeybinding takes its keys from a GSettings schema key, not from
        // this call, and the schema is not shipped (STATUS.md §Schema). So
        // the accelerator cannot be honoured: refuse, rather than bind
        // whatever the schema happens to hold. The backend declares
        // can_register_hotkeys = False for the same reason.
        const settings = this._getSettings();
        if (settings === null)
            return ERR('unsupported', 'no keybinding schema is installed, so the accelerator cannot be bound');
        try {
            const actionId = Main.wm.addKeybinding(
                `perch-${callback_id}`,
                settings,
                Meta.KeyBindingFlags.NONE,
                Shell.ActionMode.NORMAL,
                () => this._dbus.emit_signal('HotkeyFired',
                    new GLib.Variant('(s)', [callback_id]))
            );
            this._hotkeys.set(callback_id, actionId);
            return OK();
        } catch (e) {
            return ERR('unsupported', `addKeybinding failed: ${e.message}`);
        }
    }

    _unregisterHotkey(callback_id) {
        if (!this._hotkeys.has(callback_id)) return;
        Main.wm.removeKeybinding(`perch-${callback_id}`);
        this._hotkeys.delete(callback_id);
    }

    _getSettings() {
        // Each extension that calls addKeybinding needs its own settings
        // schema, and none is shipped yet (STATUS.md §Schema); getSettings()
        // throws without one, so this answers null and register_hotkey
        // answers 'unsupported'.
        try {
            return Extension.lookupByUUID('perch@milnet01.github.io')
                            ?.getSettings?.()
                 ?? null;
        } catch {
            return null;
        }
    }
}


export default class PerchExtension extends Extension {
    enable() {
        this._svc = new PerchMutterService();
        this._svc.export();
    }

    disable() {
        this._svc?.unexport();
        this._svc = null;
    }
}
