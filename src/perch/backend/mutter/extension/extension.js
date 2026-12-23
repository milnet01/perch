/*
 * Perch — GNOME Shell extension bridge.
 *
 * Authoritative design: docs/06-backend-stubs.md §Mutter / GNOME Shell.
 *
 * Responsibilities:
 *   - Export io.github.milnet01.Perch.Mutter1 on the session bus.
 *   - Report window and monitor changes to Perch by calling its
 *     io.github.milnet01.Perch.MutterEvents1 object. Calls, not signals:
 *     a signal would show window titles to every program on the bus.
 *   - Enumerate windows + outputs, translating Mutter's shape into the
 *     JSON envelope that perch.backend.mutter._decode_window / _decode_output
 *     consume.
 *   - Implement set_geometry / set_state / close_window via
 *     Meta.Window.move_resize_frame and friends, honouring the
 *     unmaximize-then-move dance documented in docs/06.
 *   - Grab Perch's shortcuts with global.display.grab_accelerator.
 *
 * One source serves every GNOME version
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

// Perch's object that takes this extension's events, on the connection
// that owns PERCH_NAME (src/perch/backend/mutter/service.py).
const EVENTS_PATH = '/MutterEvents';
const EVENTS_INTERFACE = 'io.github.milnet01.Perch.MutterEvents1';

// What ping answers. Raise it when Perch and an older extension could no
// longer work together; metadata.json's version rises with every change.
const PROTOCOL_VERSION = '2';

// A window's changes are sent once it has been quiet this long, so a drag
// is one report.
const QUIET_MS = 50;

// A window has no wm_class when it is created; one that still has none this
// long after it has a size is announced without.
const NO_CLASS_WAIT_MS = 1000;

const WINDOW_CHANGE_SIGNALS = [
    'position-changed', 'size-changed', 'workspace-changed',
    'notify::title', 'notify::wm-class', 'notify::minimized',
    'notify::maximized-horizontally', 'notify::maximized-vertically',
    'notify::fullscreen', 'notify::on-all-workspaces',
];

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
    <method name="subscribe">
      <arg type="s" direction="out"/>
    </method>
    <method name="active_window">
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
  </interface>
</node>`;


// Follows every window from creation to close and calls back when one is
// ready to be placed, changes or goes.
class WindowTracker {
    constructor({added, changed, removed}) {
        this._added = added;
        this._changed = changed;
        this._removed = removed;
        this._records = new Map();  // Meta.Window -> record
        this._createdId = 0;
        this._workspaceIds = [];
    }

    // Windows that already have a size count as announced and send nothing:
    // Perch lists them itself.
    start() {
        this._createdId = global.display.connect('window-created',
            (_display, w) => this._watch(w));
        // Both renumber workspaces, and the windows on them get no
        // workspace-changed of their own.
        this._workspaceIds = ['workspace-removed', 'workspaces-reordered'].map(
            name => global.workspace_manager.connect(name, () => {
                for (const record of this._records.values())
                    this._scheduleChange(record);
            }));
        for (const w of global.display.list_all_windows()) {
            const record = this._watch(w);
            if (record && this._hasSize(w))
                record.announced = true;
        }
    }

    stop() {
        if (this._createdId)
            global.display.disconnect(this._createdId);
        this._createdId = 0;
        for (const id of this._workspaceIds)
            global.workspace_manager.disconnect(id);
        this._workspaceIds = [];
        for (const record of [...this._records.values()])
            this._drop(record);
    }

    // In the order they were opened, which list_all_windows() does not keep.
    windows() {
        return [...this._records.values()].filter(r => r.announced).map(r => r.window)
            .sort((a, b) => a.get_stable_sequence() - b.get_stable_sequence());
    }

    _hasSize(w) {
        return w.get_frame_rect().width > 0;
    }

    _watch(w) {
        if (w.is_override_redirect() || this._records.has(w))
            return null;
        const record = {
            window: w,
            id: String(w.get_id()),
            announced: false,
            changeTimer: 0,
            classTimer: 0,
            signals: [],
        };
        record.signals = WINDOW_CHANGE_SIGNALS.map(
            name => w.connect(name, () => this._onChange(record)));
        // Not 'unmanaged': workspace-changed fires between the two, and
        // nothing may follow the close.
        record.signals.push(w.connect('unmanaging', () => {
            this._drop(record);
            if (record.announced)
                this._removed(record.id);
        }));
        this._records.set(w, record);
        return record;
    }

    _drop(record) {
        this._records.delete(record.window);
        for (const id of record.signals)
            record.window.disconnect(id);
        record.signals = [];
        for (const timer of [record.changeTimer, record.classTimer]) {
            if (timer)
                GLib.source_remove(timer);
        }
        record.changeTimer = 0;
        record.classTimer = 0;
    }

    _onChange(record) {
        if (record.announced) {
            this._scheduleChange(record);
        } else if (this._hasSize(record.window)) {
            if (record.window.get_wm_class()) {
                this._announce(record);
            } else if (!record.classTimer) {
                record.classTimer = GLib.timeout_add(
                    GLib.PRIORITY_DEFAULT, NO_CLASS_WAIT_MS, () => {
                        record.classTimer = 0;
                        this._announce(record);
                        return GLib.SOURCE_REMOVE;
                    });
            }
        }
    }

    _announce(record) {
        if (record.classTimer) {
            GLib.source_remove(record.classTimer);
            record.classTimer = 0;
        }
        record.announced = true;
        this._added(record.window);
    }

    _scheduleChange(record) {
        if (!record.announced)
            return;
        if (record.changeTimer)
            GLib.source_remove(record.changeTimer);
        record.changeTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, QUIET_MS, () => {
            record.changeTimer = 0;
            this._changed(record.window);
            return GLib.SOURCE_REMOVE;
        });
    }
}


class PerchMutterService {
    constructor() {
        this._dbus = Gio.DBusExportedObject.wrapJSObject(INTERFACE_XML, this);
        this._busId = 0;
        this._watchId = 0;
        this._perchOwner = null;  // unique name currently owning PERCH_NAME
        this._idleIds = new Set();
        this._tracker = null;  // set between subscribe and Perch leaving
        this._monitorsId = 0;
        this._workareasId = 0;
        this._acceleratorId = 0;
        this._hotkeys = new Map();  // callback_id -> {action, accel}
    }

    export() {
        this._dbus.export(Gio.DBus.session, OBJECT_PATH);
        // The name is taken once Perch's owner is known: Perch calls as soon
        // as the name appears, and must not be refused as a stranger.
        this._watchId = Gio.bus_watch_name(
            Gio.BusType.SESSION,
            PERCH_NAME,
            Gio.BusNameWatcherFlags.NONE,
            (_conn, _name, owner) => this._setPerchOwner(owner),
            () => this._setPerchOwner(null)
        );
    }

    _setPerchOwner(owner) {
        if (owner !== this._perchOwner)
            this._unsubscribe();
        this._perchOwner = owner;
        if (!this._busId) {
            this._busId = Gio.bus_own_name(
                Gio.BusType.SESSION,
                BUS_NAME,
                Gio.BusNameOwnerFlags.NONE,
                null,
                null,
                () => console.warn('Perch: lost session bus name')
            );
        }
    }

    // ── Events to Perch ─────────────────────────────────────────────────

    // A failed call is Perch's to notice: when it is gone, its name goes too.
    _send(method, signature, ...args) {
        if (this._perchOwner === null)
            return;
        Gio.DBus.session.call(
            this._perchOwner, EVENTS_PATH, EVENTS_INTERFACE, method,
            new GLib.Variant(`(${signature})`, args), null,
            Gio.DBusCallFlags.NO_AUTO_START, -1, null, null);
    }

    _subscribe() {
        if (this._tracker)
            return;
        const report = method => w =>
            this._send(method, 's', JSON.stringify(this._describeWindow(w)));
        this._tracker = new WindowTracker({
            added: report('WindowAdded'),
            changed: report('WindowChanged'),
            removed: id => this._send('WindowRemoved', 's', id),
        });
        this._tracker.start();
        this._monitorsId = Main.layoutManager.connect('monitors-changed',
            () => this._send('OutputsChanged', ''));
        this._workareasId = global.display.connect('workareas-changed',
            () => this._send('OutputsChanged', ''));
        this._acceleratorId = global.display.connect('accelerator-activated',
            (_display, action) => this._onAccelerator(action));
    }

    // GNOME disables extensions while the screen is locked; Perch then waits
    // quietly for the unlock instead of reporting a lost connection.
    leave(locked) {
        if (this._tracker)
            this._send('Leaving', 'b', locked);
    }

    _unsubscribe() {
        if (!this._tracker)
            return;
        this._tracker.stop();
        this._tracker = null;
        Main.layoutManager.disconnect(this._monitorsId);
        global.display.disconnect(this._workareasId);
        global.display.disconnect(this._acceleratorId);
        for (const callback_id of [...this._hotkeys.keys()])
            this._unregisterHotkey(callback_id);
    }

    unexport() {
        this._unsubscribe();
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

    // Empty for a window on no monitor: every monitor may be off.
    _monitorName(index, connectors = this._connectors()) {
        if (index < 0)
            return '';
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

    // In either direction: a window tiled to half the screen counts as
    // maximised vertically only.
    _unmaximize(w) {
        if (!w.maximized_horizontally && !w.maximized_vertically)
            return;
        if (SHELL_MAJOR >= 49)
            w.unmaximize();
        else
            w.unmaximize(Meta.MaximizeFlags.BOTH);
    }

    // -1 for a window the user put on every workspace. By default GNOME also
    // shows all windows of the other monitors on every workspace; those keep
    // a number.
    _workspaceIndex(w) {
        const byMonitor = Meta.prefs_get_workspaces_only_on_primary()
            && w.get_monitor() !== global.display.get_primary_monitor();
        if (w.on_all_workspaces && !byMonitor)
            return -1;
        return w.get_workspace()?.index() ?? 0;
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
            desktop: this._workspaceIndex(w),
            parent: this._parentId(w),
            resizable: this._isResizable(w),
        };
    }

    _parentId(w) {
        const parent = w.get_transient_for();
        return parent ? String(parent.get_id()) : null;
    }

    // False when the width or the height is fixed, as on KWin. GNOME 48 and
    // 49 have no size hints to read; there `resizeable` misses a window with
    // one fixed side and is false for every fullscreen one.
    _isResizable(w) {
        if (typeof w.get_min_size !== 'function')
            return w.resizeable || w.is_fullscreen();
        const [hasMin, minWidth, minHeight] = w.get_min_size();
        const [hasMax, maxWidth, maxHeight] = w.get_max_size();
        return !(hasMin && hasMax && (minWidth >= maxWidth || minHeight >= maxHeight));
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
        this._reply(invocation, 's', PROTOCOL_VERSION);
    }

    subscribeAsync(_params, invocation) {
        this._guarded(invocation, 's', () => {
            this._subscribe();
            return OK();
        });
    }

    // What the user can place: focus on the desktop, a dock or a menu
    // answers null.
    active_windowAsync(_params, invocation) {
        this._guarded(invocation, 's', () => {
            const w = global.display.focus_window;
            if (!w || w.is_override_redirect()
                || ['desktop', 'dock', 'menu', 'unknown'].includes(
                    this._typeString(w.get_window_type())))
                return 'null';
            return JSON.stringify(this._describeWindow(w));
        });
    }

    list_windowsAsync(_params, invocation) {
        this._guarded(invocation, 's', () => {
            const connectors = this._connectors();
            return JSON.stringify((this._tracker?.windows() ?? [])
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
            && !(Number.isInteger(req.desktop) && req.desktop >= -1))
            return ERR('unsupported', 'desktop must be an integer from -1');
        if (req.monitor !== null && req.monitor !== undefined
            && typeof req.monitor !== 'string')
            return ERR('unsupported', 'monitor must be an output name');

        const w = this._windowById(req.id);
        if (!w) return ERR('unknown_window', `no window with id ${req.id}`);

        // Resolve the workspace and monitor before changing anything, so a
        // bad one fails the whole request rather than half of it.
        let ws = null;
        if (Number.isInteger(req.desktop) && req.desktop >= 0) {
            const manager = global.display.get_workspace_manager();
            ws = manager.get_workspace_by_index(req.desktop);
            // GNOME removes empty workspaces by default, so a remembered one
            // is often gone; the last one is where a new one would open.
            if (!ws && Meta.prefs_get_dynamic_workspaces())
                ws = manager.get_workspace_by_index(manager.get_n_workspaces() - 1);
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
        if (req.desktop === -1) w.stick();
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

    // The new key is taken before the old one is let go, so a refused key
    // leaves the working one in place.
    _registerHotkey(callback_id, accel) {
        if (!this._tracker)
            return ERR('unsupported', 'subscribe before registering a shortcut');
        if (this._hotkeys.get(callback_id)?.accel === accel)
            return OK();
        const action = global.display.grab_accelerator(accel, Meta.KeyBindingFlags.NONE);
        if (action === Meta.KeyBindingAction.NONE)
            return ERR('unsupported', 'GNOME or another program already uses this key');
        this._unregisterHotkey(callback_id);
        // GNOME drops a grabbed key until it is told where the key may act.
        Main.wm.allowKeybinding(
            Meta.external_binding_name_for_action(action), Shell.ActionMode.NORMAL);
        this._hotkeys.set(callback_id, {action, accel});
        return OK();
    }

    _unregisterHotkey(callback_id) {
        const hotkey = this._hotkeys.get(callback_id);
        if (!hotkey)
            return;
        global.display.ungrab_accelerator(hotkey.action);
        Main.wm.allowKeybinding(
            Meta.external_binding_name_for_action(hotkey.action), Shell.ActionMode.NONE);
        this._hotkeys.delete(callback_id);
    }

    // Every program's grabbed keys come through here; only Perch's are sent.
    _onAccelerator(action) {
        for (const [callback_id, hotkey] of this._hotkeys) {
            if (hotkey.action === action)
                this._send('HotkeyFired', 's', callback_id);
        }
    }
}


export default class PerchExtension extends Extension {
    enable() {
        this._svc = new PerchMutterService();
        this._svc.export();
    }

    disable() {
        this._svc?.leave(Main.sessionMode.isLocked);
        this._svc?.unexport();
        this._svc = null;
    }
}
