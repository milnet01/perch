# 06 — Backend stubs: Mutter, Sway, Hyprland

These three backends ship as **stubs** in v1. The Mutter one has since gained window and monitor events, shortcuts and its own installer (§Mutter / GNOME Shell). "Stub" means:

- The Python class exists and implements `WindowBackend`.
- `start()` works and declares honest capabilities.
- A minimum of events and commands work well enough to list windows and read/write geometry manually from the config dialog.
- Pre-placement before first paint is **unsupported** on all three. Restore on open runs only where the backend reports new windows: on Hyprland and GNOME, not on Sway.
- Each stub has a `STATUS.md` next to it describing what works and what doesn't, which `pytest -m <backend>` tests pass, and the known blockers.

This doc defines the **contract the stubs must meet** so upstream contributors know what they're signing up for. It does not reimplement [03-backend-interface.md](03-backend-interface.md); it extends it with per-compositor constraints.

This doc was substantially revised during Phase 2 research (see `11-roadmap.md`). Notable changes:

- GNOME floor raised from 45 to **48** (current distros ship 48–50).
- Pre-paint placement explicitly **unsupported** on Mutter.
- GNOME reads a new extension only at login, so installing Perch's takes a click and a new login.
- GNOME extensions require **per-release source branches**; the stub status reflects that maintenance cost.
- Hyprland IPC is marked best-effort: socket2 event format has broken backwards across minor releases.

**Implementation status (M6, landed 2026-04-21):** all three stubs exist
under `src/perch/backend/{mutter,sway,hyprland}/`. Each ships with a
`STATUS.md` covering capabilities, what works, what doesn't, and known
skews. `perch.backend.select()` probes the session environment and picks
the right backend. The compliance suite runs against all three on every
host, through fake transports in `tests/backend/fakes/`; see
[testing-standards.md](testing-standards.md) §Backend compliance suite.
Live tests run each backend against a real compositor on a private
session, under the `sway`, `hyprland` and `gnome` markers; see
[testing-standards.md](testing-standards.md) §Live integration tests.

## Mutter / GNOME Shell

### Transport

A bundled **GNOME Shell extension** (`perch@milnet01.github.io`) running inside `gnome-shell`, exposing a D-Bus service `io.github.milnet01.Perch.Mutter` via `Gio.DBusExportedObject.wrapJSObject(...).export(Gio.DBus.session, path)`. Python's `MutterBackend` calls into that service.

Extensions *can* register D-Bus services (confirmed pattern — `Focused Window D-Bus`, `Window Calls Extended`, `gTile` all do). There is still no in-tree Mutter scripting interface comparable to KWin's; an extension is the only mechanism available.

### Minimum GNOME version

**GNOME 48.** Raised from 45 during Phase 2 research:

- Fedora 43 (Oct 2025) ships GNOME 49.
- Debian 13 "Trixie" (Aug 2025) ships GNOME 48 — the trailing distro.
- Ubuntu 25.10 ships GNOME 49; 26.04 LTS (Apr 2026) expected on GNOME 50.
- GNOME 45 targeting is not worth the porting effort; it's effectively retired in new installs.

### Capabilities target for v1

```python
Capabilities(
    can_set_position      = True,       # via extension; Meta.Window.move_resize_frame
    can_set_size          = True,
    can_set_monitor       = True,
    can_set_desktop       = True,
    can_set_state         = True,
    can_enumerate_windows = True,
    can_observe_geometry  = True,       # the extension calls Perch, see Events
    can_observe_outputs   = True,
    can_register_hotkeys  = True,       # keys GNOME itself uses are refused
    can_preplace_windows  = False,      # see below
    notes = "GNOME ≥ 48 via bundled Shell extension. "
            "Pre-paint placement not supported: windows appear at their "
            "default location, then snap to the target geometry. "
            "Perch installs the extension on a click; GNOME loads it at the "
            "next login."
)
```

### Monitors, callers and errors

- **Monitor names** are connector names (`DP-1`, `HDMI-A-1`), as on the other backends; two identical monitors no longer share a name.
- **Callers.** Perch owns `io.github.milnet01.Perch` on the session bus while it runs. The extension watches that name and answers every method except `ping` only to its owner; any other caller gets `org.freedesktop.DBus.Error.AccessDenied`.
- **Errors.** A request naming a workspace or monitor that does not exist fails before anything moves. For an extension that goes away while Perch runs, see Events below.
- **Versions.** The extension branches on `Config.PACKAGE_VERSION` where GNOME 49 changed the API (maximise calls, the monitor manager); it is tested on GNOME 51.

### Events

The extension reports changes by calling methods on Perch, on the connection that owns `io.github.milnet01.Perch`: object `/MutterEvents`, interface `io.github.milnet01.Perch.MutterEvents1` (`src/perch/backend/mutter/service.py`). They are calls, not signals, because a signal would show window titles to every program on the session bus. Perch drops a call from any connection but the owner of `io.github.milnet01.Perch.Mutter`.

- **Subscribing.** Nothing is tracked until Perch calls `subscribe`. Tracking ends when Perch's name leaves the bus.
- **Opening.** A window is announced once it has a size and a `wm_class`; at `window-created` it has neither. One that still has no `wm_class` a second after it got a size is announced without.
- **Changes** are sent once the window has been quiet for 50 ms. Removing or reordering workspaces counts as a change to every window, because GNOME renumbers their workspaces without telling them.
- **Closing** is sent on `unmanaging`, and nothing follows it.
- **Monitors.** `OutputsChanged` makes Perch read the monitors again and emit the differences. A window event naming a new monitor waits for that.
- **Screen lock.** GNOME switches extensions off while the screen is locked. The extension first sends `Leaving(true)`, so Perch emits nothing. Calls raise `BackendDisconnected` until the unlock.
- **Coming back.** Perch follows the owner of `io.github.milnet01.Perch.Mutter`. When it returns, Perch subscribes again and emits only what differs from what it knew, monitors first. A loss without a lock emits `backend_disconnected`, and the return `backend_connected`.
- **No answer.** When the extension is back but does not answer, Perch asks again every 5 s and reports `backend_disconnected` meanwhile. A shortcut GNOME then refuses is named in a `backend_error`; the others still work.
- **Order.** `list_windows` gives windows in the order they opened.
- **`resizable`** is False when the width or height is fixed. GNOME 48 and 49 do not expose the size limits, so there a window with one fixed side counts as resizable.
- **Every workspace** is -1, in both directions. By default GNOME also shows all windows of the secondary monitors on every workspace; those report a workspace number.
- **A workspace that is gone.** GNOME removes empty workspaces by default. A placement on one past the end then goes to the last workspace; with a fixed number of workspaces it fails with `unknown_desktop`.

### `move_resize_frame` caveats

Phase 2 research established two constraints on `Meta.Window.move_resize_frame(user_op, x, y, w, h)`:

1. **Tiled/maximised windows ignore geometry writes.** The extension calls `unmaximize()` first. A window tiled to half the screen counts as maximised vertically only, so it tests each direction.
2. **Racy immediately after window creation.** `window-created` on `Meta.Display` fires before Mutter is ready to honour geometry writes. The extension must `GLib.idle_add(...)` the placement call, or wait for `first-frame` / `shown`, before calling `move_resize_frame`. This is why `can_preplace_windows = False` — the user will see the window appear at its launch geometry, then move.

### Extension lifecycle across GNOME versions

Upstream GNOME extension APIs break every major release:

- GNOME 45 forced an ESM migration; every pre-45 extension broke.
- 46, 47, 48 each have a porting guide on gjs.guide.
- Well-known extensions (Dash to Dock, Just Perfection, Pop Shell) maintain *per-GNOME-version git branches* plus runtime `Config.PACKAGE_VERSION` checks.

**Practical consequence for Perch**: expect to maintain ~3 parallel source branches of the extension at any given time. The stub's `STATUS.md` must list the tested GNOME versions and the branch mapping. This is explicitly flagged in [11-roadmap.md](11-roadmap.md) as ongoing maintenance cost.

### Installing the extension

Perch installs its own copy, for the user's account only, and only on a click. `src/perch/backend/mutter/install.py` holds the steps and `src/perch/ui/gnome_extension.py` the dialog ([08-ui.md](08-ui.md) §GNOME extension dialog).

1. **Install** copies the bundled files into `gnome-shell/extensions/perch@milnet01.github.io/` in the host's data folder and leaves a note, `gnome-extension-pending`, in Perch's state folder. A symlink there is refused.
2. **The user logs out and back in.** GNOME finds new extension files only at login.
3. **The next start** finds the note, asks GNOME to switch the extension on (`EnableExtension` on `org.gnome.Shell.Extensions`) and deletes the note. No second login is needed.

- **Turn on** also deletes the note.
- **Switched off by the user** means it stays off: without the note, Perch only offers **Turn on**.
- **Updates.** At each start Perch replaces an installed copy whose `metadata.json` `version` is lower than the bundled one. Raise that number with every change to the extension's files. GNOME runs the new files after the next login; an extension that is switched off waits for that login before Perch offers **Turn on**. An older extension still running with another `ping` protocol counts as needing a login.
- **Status.** `extension_status()` asks the running extension first, then GNOME, then looks in the folder. `ExtensionMissing.status` carries the answer.
- **At start** Perch waits up to 15 s for an extension that is switched on but not running yet.
- **Without the extension** Perch runs without window management, and the tray shows its awaiting-extension state.

`python3 scripts/install-gnome-extension.py` does the copying for a developer. It prints the two steps it does not take: `gnome-extensions enable perch@milnet01.github.io`, then log out and back in. It refuses to replace an existing install unless given `--force`.

### Publishing to extensions.gnome.org

- EGO review takes weeks; every update re-enters the queue.
- Review checks for malicious code, not bugs. D-Bus services are explicitly allowed.
- Source must be readable JS (no minification).
- Acceptable, but budget the review latency in release planning.

### Hotkeys

The extension takes each key with `global.display.grab_accelerator` and allows it in GNOME's normal mode, so a shortcut does nothing in the overview. `Accel.mutter_accelerator` in `src/perch/backend/accel.py` renders the key (`<Control><Alt><Super>Left`).

- A key that GNOME or another program already holds is refused, and `set_hotkeys` returns the reason. The user's other shortcuts still work.
- A press reaches Perch as `HotkeyFired` on the events object above.
- The extension lets every key go when it leaves. Perch binds them again when it returns, after an unlock included.

### Contributor path

Owned by the community. `docs/contributing-backend-mutter.md` (to be added when a first contributor steps up) will document the GJS conventions, the per-GNOME-branch policy, and the release-to-EGO checklist.

## Sway / wlroots

### Transport

`swaymsg` / the i3-IPC socket at `$SWAYSOCK`. Python binding: **`i3ipc>=2.2.1`** (async variant — `i3ipc.aio.Connection`). Research finding (Phase 2): `i3ipc-python` is stable on Python 3.11/3.12; sway-ipc protocol hasn't changed in breaking ways.

### Capabilities target for v1

```python
Capabilities(
    can_set_position      = False,    # Sway is tiling-first; floating-only geometry
    can_set_size          = True,
    can_set_monitor       = True,     # via 'move window to output'
    can_set_desktop       = True,     # workspace
    can_set_state         = True,
    can_enumerate_windows = True,
    can_observe_geometry  = False,    # i3-IPC window events not subscribed yet
    can_observe_outputs   = False,    # i3-IPC output events not subscribed yet
    can_register_hotkeys  = False,    # Sway owns hotkeys via its config
    can_preplace_windows  = False,
    notes = "Sway/wlroots. Geometry applies only to floating windows; "
            "tiled windows snap to their container. Use 'make floating' "
            "in your Sway config or via Perch's 'Float this window' action."
)
```

### Design note

The mismatch between Perch's "set absolute geometry" model and Sway's tiling model is admitted: on Sway, Perch is most useful for:

- Floating windows (pop-outs, scratchpads, video call windows).
- Workspace assignment rules (*"Signal always on workspace 9"*).
- Snap presets acting as "resize floating to" presets.

For general tiling users, Sway's own `for_window` directive is already the right tool. Perch does not compete with it.

So `set_geometry` on a tiled window applies only the workspace and output moves; position and size are skipped, not attempted. Perch reads the window list fresh before each call, so a window the user floats is placed at once. A floating window's geometry is its outer edge, title bar included, which is what `move position` places. Desktop *N* is workspace number *N+1*, for windows, the current desktop and the count alike. Sway has no primary monitor; the first output it lists stands in. When Sway exits, the next call reports the backend disconnected.

### Window state

`set_state(wid, WindowState.MINIMIZED)` maps to `move scratchpad`; `WindowState.FULLSCREEN` maps to `fullscreen enable`. `WindowState.MAXIMIZED` has no equivalent in Sway's model (tiled windows already fill their container; floating windows have no maximize toggle) and raises `BackendUnsupported`. The core engine's apply pipeline catches this and substitutes geometry equivalent to the `"maximize"` preset — see [07-rules-engine.md](07-rules-engine.md) §Apply order.

### Hotkeys

Sway hardcodes hotkeys in its config file; there is no runtime API to grab keys. `can_register_hotkeys = False`. Users who want Perch hotkeys on Sway can bind keys to `swaymsg exec` invocations of Perch's CLI (coming in v1.x) in their Sway config. This is documented in the stub's `STATUS.md`.

### Contributor path

Owned by the community. A first-pass spec is achievable because `swaymsg`'s protocol is stable and well documented; the stub exists to stop the Sway-friendly parts of Perch (workspace rules, floating geometry) being totally unusable.

## Hyprland

### Transport

`hyprctl` + the Hyprland IPC sockets in `$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/` (`/tmp/hypr/…` before Hyprland 0.39): `.socket.sock` for commands and `.socket2.sock` for events.

**Strategy (Phase 2 revision):**

- **Queries**: shell out to `hyprctl -j <query>` (JSON output). More robust than parsing the plain-text query socket.
- **Events**: subscribe to `.socket2.sock` directly, parse the `EVENT_NAME>>DATA\n` format line by line, **wrap in try/except + log-skip unknown events**. Phase 2 research found the event format has broken backwards across minor releases (event types added, at least one field-order shift around Hyprland 0.40). Defensive parsing is mandatory.
- **Commands** name the window they act on, all of one call's in one `hyprctl --batch`. Hyprland 0.57 replaced its dispatcher language with Lua: from 0.57 Perch sends `hl.dsp.window.move({ x = …, y = …, window = "address:0x…" })` and its siblings, before it `movewindowpixel exact X Y,address:0x…`, `resizewindowpixel`, `movetoworkspacesilent` and `closewindow`. A monitor move joins the workspace shown on that monitor. Only the Lua forms are tested against a live Hyprland (0.57.2); the older ones follow the Hyprland 0.54 wiki.
- **Clients** report their monitor as a numeric id, mapped to the name from `hyprctl -j monitors`. Hyprland has no primary monitor; the lowest id stands in.
- **Events** that can change a window (open, close, move, title, fullscreen, floating) refresh the window list once, and once more if more arrive during it. Focus and workspace events start nothing.
- **Desktops**: desktop *N* is workspace id *N+1*, so the count is the highest workspace id.
- **No published Python binding** is mature enough to rely on; `pyprland` is a plugin runner, not a general IPC binding.

### Minimum Hyprland version

**Hyprland ≥ 0.40.** Pinned via a version check at `start()`; below that, or when the version cannot be read, the stub refuses to run rather than dispatching to unknown-format events.

### Capabilities target for v1

```python
Capabilities(
    can_set_position      = True,     # window-targeted move, see Transport
    can_set_size          = True,
    can_set_monitor       = True,
    can_set_desktop       = True,     # workspace
    can_set_state         = True,
    can_enumerate_windows = True,
    can_observe_geometry  = True,
    can_observe_outputs   = True,
    can_register_hotkeys  = False,    # Hyprland owns hotkeys via its config
    can_preplace_windows  = False,
    notes = "Hyprland ≥ 0.40 via hyprctl -j + .socket2.sock events. "
            "Event parsing is defensive; unknown events are logged and skipped. "
            "Like Sway, geometry applies cleanly only to floating windows."
)
```

### Window state

Hyprland's fullscreen state is 0 (none), 1 (maximised, bars stay) or 2 (fullscreen). `NORMAL`, `MAXIMIZED` and `FULLSCREEN` set it to 0, 1 and 2 on the named window and leave focus where it was: Lua's `fullscreen_state` names the window, and before 0.57 Perch focuses it for `fullscreenstate` and hands focus back. `MINIMIZED` moves the window to the special workspace without following it; nothing moves it back, so the core pairs `NORMAL` with a `set_geometry` naming the workspace.

### Contributor path

Community. The Hyprland ecosystem's informal IPC stability makes this the most maintenance-heavy of the three stubs; `STATUS.md` must note the tested Hyprland version range and be updated each release cycle.

## What "stub" does *not* mean

Stubs are real backends. They must:

- Never crash Perch if the compositor misbehaves.
- Never emit malformed events (use the same frozen dataclasses).
- Declare accurate capabilities so the UI can grey out impossible actions.
- Pass the full mock-backend compliance test suite (parameterised across all backends — tests that need specific capabilities skip themselves).
- Have a `STATUS.md` explaining what works, which compositor versions are tested, and any currently-known skew.

Stubs are allowed to:

- Skip pre-paint placement (all three do).
- Skip event-driven rule application if polling works acceptably.
- Not support every snap preset (but they must say which ones they support).

## Minimum backend acceptance test

Every backend (stubs included) must pass:

```
pytest tests/backend/test_compliance.py
```

The suite parameterises over the backends in `tests/backend/conftest.py::BACKEND_CLASSES`. The three stubs run there against fake transports, so no compositor is needed. Adding a new backend means registering it there; the existing tests then run against it automatically, skipping cases where the backend declares the relevant capability off.

The compliance suite exercises:

1. `start()` / `stop()` lifecycle.
2. `list_windows()` shape validation.
3. `list_outputs()` shape validation.
4. Announced capabilities match actual behaviour (if `can_set_position`, then setting a position actually changes it).
5. Event ordering (`window_opened` before `geometry_changed`; `window_closed` terminal).
6. Error taxonomy (unknown window → `UnknownWindow`, unsupported op → `BackendUnsupported`).

A stub that doesn't pass this is not merged, even if the rest of the backend is "mostly" written.
