/*
 * Test driver: runs JavaScript inside the private GNOME Shell that
 * tests/backend/live_wayland.py starts. Never shipped, and never installed
 * outside a test's own home folder.
 */

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const XML = `
<node>
  <interface name="io.github.milnet01.PerchTest1">
    <method name="Run">
      <arg type="s" direction="in" name="code"/>
      <arg type="s" direction="out"/>
    </method>
  </interface>
</node>`;

export default class PerchTestExtension extends Extension {
    enable() {
        this._dbus = Gio.DBusExportedObject.wrapJSObject(XML, this);
        this._dbus.export(Gio.DBus.session, '/PerchTest');
        this._nameId = Gio.bus_own_name(Gio.BusType.SESSION,
            'io.github.milnet01.PerchTest', Gio.BusNameOwnerFlags.NONE, null, null, null);
    }

    disable() {
        Gio.bus_unown_name(this._nameId);
        this._dbus.unexport();
        this._dbus = null;
    }

    Run(code) {
        const value = new Function('Main', 'Meta', 'Clutter', code)(Main, Meta, Clutter);
        return JSON.stringify(value ?? null);
    }
}
