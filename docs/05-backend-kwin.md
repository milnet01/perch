# 05 — Backend: KWin / Plasma Wayland

Primary Wayland target. KWin also runs on X11, but Perch uses the X11 backend ([04-backend-x11.md](04-backend-x11.md)) there; this doc is the Wayland path.

This doc was substantially revised during Phase 2 research (see `11-roadmap.md`). Key changes from the original design:

- **JS scripts cannot register D-Bus services.** The Python side now owns the service; the JS script calls *out* to it.
- Plasma 5 → 6 renamed `client*` to `window*` across the scripting API; all references here use the Plasma 6 names.
- `metadata.desktop` in KWin script packages is deprecated in favour of `metadata.json`.
- Hotkeys use the **`org.freedesktop.portal.GlobalShortcuts`** portal inside a Flatpak and KGlobalAccel otherwise, or when the portal fails (§Hotkeys).
- Pre-paint placement is **best-effort**, not guaranteed — the docs no longer promise "no visible flash."

## Why KWin first

- KDE Plasma is the project's primary desktop (the maintainer's daily driver, and the desktop with the best Wayland story for window scripting today).
- KWin is the only mainstream Wayland compositor that exposes a stable, in-tree scripting interface (the KWin Scripting API) — nothing comparable exists for Mutter or wlroots.
- That scripting API is what makes Wayland window management possible from an out-of-process tool at all. Without it, pure Wayland gives no way for a third-party program to set another window's geometry.

## Architecture: two halves, one backend

```
Perch (Python)                      KWin (compositor)
──────────────                      ─────────────────

┌───────────────────────┐
│ Python                │
│   owns                │   ← outbound D-Bus from JS arrives here
│     io.github.milnet01.Perch
│                       │
│  ┌─────────────────┐  │
│  │ KWinBackend     │  │
│  │  (sdbus-python) │  │    session bus
│  └────┬────────────┘  │◀────────────────┐
│       │                │                 │
│       │ D-Bus calls    │ ┌───────────────┴──────────────┐
│       └───────────────▶│ │ org.kde.KWin                  │
│                        │ │   /Scripting  (loadScript…)   │
│                        │ │   /KWin       (general API)   │
│                        │ └──────────────────────────────┘
│                        │
│                        │ ┌──────────────────────────────┐
│                        │ │ bundled JS script            │
│                        │ │   runs inside KWin           │
│                        │ │   subscribes to workspace.*  │
│                        │ │   calls out via callDBus to  │
│                        │ │   io.github.milnet01.Perch   │
│                        │ └──────────────────────────────┘
└────────────────────────┘
```

Two key D-Bus surfaces:

- **`org.kde.KWin` (KWin → Perch calls into KWin)** — the built-in service. Used to load/unload scripts and query session-wide info. Method `org.kde.KWin.Scripting.loadScript(path)` is how we install our JS.
- **`io.github.milnet01.Perch` (JS script → Perch calls into Python)** — our own service, owned by the Perch Python process. The bundled JS script uses `callDBus("io.github.milnet01.Perch", "/KWin", "io.github.milnet01.Perch.KWin1", "WindowAdded", …)` to notify us of compositor events.

The JS script does *not* register a D-Bus service. KWin's JS sandbox only exposes `callDBus(service, path, iface, method, ...args)` for outbound calls.

## The bundled KWin script

**Location in repo:** `perch/backend/kwin/script/`

Contents (indicative):

```
perch/backend/kwin/script/
├── metadata.json              ← KPackage metadata (JSON; .desktop is deprecated)
├── contents/
│   └── code/
│       └── main.js            ← the script
└── README.md
```

### What the script does

The script's job is to be KWin's *in-process eyes and hands* on Perch's behalf.

**Inbound (what Perch asks KWin to do via the script):**

The script cannot export a D-Bus method, so Python→script commands flow via **long-poll with callback chaining** (kdotool-style; validated in Phase 2.5 against real Plasma 6 scripts).

1. At startup the script looks up Perch's unique bus name (`org.freedesktop.DBus.GetNameOwner`) and sends every later call there, then makes a `callDBus(perch, /KWin, ..., "PollCommand", callback)` call.
2. Python **holds the reply** until a command is queued, or up to a heartbeat ceiling of ~5 s (after which it returns `{"nop": true}` so KWin doesn't GC the pending callback).
3. When the callback fires, the script parses the JSON command, executes it (e.g. `w.frameGeometry = {x, y, width, height}` — a plain object, because the sandbox defines no `Qt`), calls `CommandDone` with one JSON string `{"seq": …, "result": …}`, and **re-arms the long-poll** by calling `PollCommand` again.

KWin runs no callback when a `callDBus` reply is an error (probed on Plasma 6, 2026-12-04), so one failed `PollCommand` would end the chain. The script therefore polls again if no reply comes within `POLL_WATCHDOG_MS`, longer than the heartbeat ceiling; only the reply to its newest poll re-arms. Python, for its part, reloads the script when no `PollCommand` arrives within `POLL_WATCHDOG_S` (§Lifecycle 3).

Why long-poll, not tight polling:

- Few wakeups — KWin runs JS when Perch has something to say, and once per heartbeat ceiling while idle.
- Latency is a single D-Bus round-trip (sub-millisecond), not a polling interval.
- Validated in the wild: `kdotool` uses the same pattern and it's known to work across Plasma 6.0–6.4.
- The original Phase-1 design used 50 ms polling; it was replaced during Phase 2.5 research because long-poll is demonstrably better and no more complex to implement.

For bulk operations (apply a whole layout), Python emits a single command with a `batch: [...]` array and the script runs all sub-ops in one tick, landing in the same compositor frame.

**Commands.** A command is `{"seq": …, "op": …}` plus the arguments below, or `{"seq": …, "batch": […]}` whose entries are commands without a `seq`. `src/perch/backend/kwin/protocol.py` builds them and `runOne` in `main.js` runs them.

| `op` | Arguments | Result, besides `ok` |
|---|---|---|
| `setFrameGeometry` | `id, x, y, w, h`, optional `output` | — |
| `setDesktop` | `id, desktop` (0-based, `-1` = all desktops) | — |
| `setMaximizeMode` | `id, vertical, horizontal` | — |
| `setFullScreen`, `setMinimized` | `id, value` | — |
| `closeWindow` | `id` | — |
| `queryWindows` | — | `windows`: a snapshot of each normal window |
| `queryWindow` | `id` | `window` |
| `queryActiveWindow` | — | `window`, or `null` when no normal window has the focus |
| `queryOutputs` | — | `outputs`: `name, x, y, w, h, scale, refresh_mhz` of each |
| `queryCurrentDesktop` | — | `desktop` (0-based) |
| `queryDesktopCount` | — | `count` |

A failed command answers `{"ok": false, "error": …}`, with kinds such as `unknown_window`, `unknown_output` and `unknown_desktop`. A batch runs every entry even after one fails, and answers `batch` with each entry's result; its `ok` is true only if all of them succeeded.

**JSON strings end-to-end, not typed D-Bus arguments.** `callDBus` in KWin's JS sandbox has a known footgun (KWin bug 486024): variadic args go through Qt's best-guess type coercion, which breaks for numeric D-Bus signatures (`i`, `u` vs. JS's unified `double`). Perch sidesteps this by making every argument to `WindowAdded` / `PollCommand` / `CommandDone` etc. a **string** (JSON-encoded payload, decoded on the Python side). Adds a few μs per call — negligible — and makes the script robust against KWin marshalling quirks.

**What the sandbox has.** Probed on `kwin_wayland --virtual` (Plasma 6) on 2026-09-19: there is no `setTimeout`, `setInterval` or `Qt`. `QTimer` is constructible, and its signal is `timeout` — `triggered` is undefined, so connecting to it throws and kills the handler. `workspace.sendClientToScreen` exists and `sendClientToOutput` does not. `main.js`'s `singleShot()` helper is the one timer idiom. `eslint.config.js` encodes this list as the script's globals, so `npm run lint` (and both gates) reject a browser API here. `tests/backend/kwin/test_live_kwin.py` moves a real window on the virtual KWin and waits for `WindowGeometryChanged`, the event the `triggered` bug had silenced.

**Outbound (what the script tells Perch):**

The script subscribes to `workspace.windowAdded`, `workspace.windowRemoved`, per-window `frameGeometryChanged`/`captionChanged`/`fullScreenChanged`/`minimizedChanged`/`maximizedChanged`/`desktopsChanged`/`outputChanged`, and `workspace.screensChanged`, and `callDBus`es each one into Perch.

Nothing is sent for a window before its `WindowAdded` (which carries the full snapshot) or after its `WindowRemoved`. A window that closes before it is announced is never reported. Each window has one reusable timer; geometry and property changes restart it, so one report goes out once the window has been quiet for `GEOMETRY_DEBOUNCE_MS`.

Every method on `io.github.milnet01.Perch.KWin1` has signature `s` (one JSON-encoded string) — see "JSON strings end-to-end" below — so the D-Bus layer stays dumb about payload shape. The table below gives the JSON fields each method delivers:

| KWin signal (Plasma 6) | Perch D-Bus method (`s` payload) | Payload fields |
|---|---|---|
| `workspace.windowAdded(window)` | `WindowAdded` | `id, app_id, old_app_id, wm_class, title, pid, type, state, x, y, w, h, output, desktop, role` |
| `workspace.windowRemoved(window)` | `WindowRemoved` | `id` |
| `window.frameGeometryChanged(old)` | `WindowGeometryChanged` (debounced) | same as `WindowAdded` (full snapshot) |
| `window.captionChanged()` (and other property signals, `desktopsChanged` included) | `WindowPropertiesChanged` (debounced) | same as `WindowAdded` |
| `workspace.screensChanged()` | `OutputsChanged` | empty string (Perch re-queries via `queryOutputs` command) |

`id` is `window.internalId.toString()` (a QUuid), stable for the window's lifetime. `desktop` is 0-based (`-1` = sticky / all desktops); the script converts from KWin's 1-based `x11DesktopNumber` at the boundary.

### Placing a window as it opens

There is no pre-paint placement: `can_preplace_windows = False`. KWin has no `workspace.windowAboutToBeAdded` signal, so a window's first frame appears where KWin put it. The script reports `windowAdded`; for a remembered window the reducer answers `RestoreLastSeen`, and Perch sends `setDesktop` + `setFrameGeometry` as one batch. That lands a few milliseconds after `windowAdded`, so a brief jump is possible.

**Size limits.** KWin does not hold a script's `frameGeometry` to the window's own limits, so `withinSizeLimits` does. A fixed side keeps its current size. A free side stays between `minSize` and `maxSize`; those are client sizes, so the decorations are added. KWin reports 150 as the minimum of a decorated Wayland window whose own is smaller (measured 2026-12-22 on a virtual KWin), so a minimum of exactly 150 is ignored.

**The hold.** On Plasma Wayland, KWin sometimes moves a window placed this early straight back to its own spot, about a millisecond after accepting the move (PERC-0095). `doSetFrameGeometry` therefore holds the target for `HOLD_MS`. If the window leaves the target while the user is not dragging or resizing it, and it has not gone maximised, fullscreen or minimised (an app restoring its own state), the script puts it back on the next tick, at most `HOLD_MAX_REAPPLY` times. A later `setFrameGeometry`, `setMaximizeMode`, `setFullScreen`, `setMinimized` or `closeWindow` for the same window, or the window closing, ends the hold, so it never fights Perch's own commands. A move after the hold ends is left alone. The virtual KWin used by the live tests does not push windows back by itself; `test_a_placed_window_pushed_straight_back_is_put_back` does the pushing with a second script. `test_a_placed_window_may_maximise_itself` covers the maximised case, but it also passes without that check, because the virtual KWin keeps a maximised window maximised when its position is set.

## The Python side (`KWinBackend`)

Uses **`sdbus-python`** for D-Bus. The backend owns the `io.github.milnet01.Perch` service name on the session bus and exports `io.github.milnet01.Perch.KWin1` on `/KWin`.

### Lifecycle

1. `start()`:
   a. Refuse a session whose `$KDE_SESSION_VERSION` is below 6, whose `$XDG_SESSION_TYPE` is not `wayland`, or whose `$XDG_CURRENT_DESKTOP` does not name KDE (Plasma 5 support is out of v1 scope; see [11-roadmap.md](11-roadmap.md)). An unset variable passes; on a machine without KWin the owner lookup in step b fails instead.
   b. Acquire the bus name `io.github.milnet01.Perch` (released in `stop`; a name already held means another Perch, and start fails). Look up the owner of `org.kde.KWin`: the service accepts calls from that connection only.
   c. Install the bundled script:
      - For Flatpak installs, ensure the script is copied to the host's `~/.local/share/kwin/scripts/org.milnet01.perch/` (see [10-packaging.md](10-packaging.md)). KWin runs on the host and cannot read Flatpak's `/app/` path — or its sandboxed `$XDG_DATA_HOME`.
      - First unload any script left loaded under the load name (a crashed Perch's) or under the package id `org.milnet01.perch` (where a Perch before PERC-0097 loaded it).
      - Call `org.kde.KWin.Scripting.loadScript(path, name)`, then `Scripting.start()`, with `name` = `org.milnet01.perch.live`. The two-argument form is required so `unloadScript(name)` later works; the single-argument form loads anonymously and cannot be unloaded cleanly. The name must not be the package id: on every settings reload KWin unloads, by name, the script of each installed package not enabled in `kwinrc`, and Perch's package is never enabled. Under the package id, every KWin settings reload silently cut Perch off from KWin (PERC-0097). `start()` runs every loaded script that has not run yet. Perch does not call `run()` on `/Scripting/Script<id>`: KWin can give a new script the id of one still loaded, and `run()` then runs that one (measured 2026-12-23, PERC-0249).
   d. Wait up to `SCRIPT_READY_TIMEOUT_S` for the script's `ScriptReady`.
   e. Emit `backend_connected`.
2. `stop()`:
   a. **Invalidate in-flight `PollCommand` awaiters** (see "Poll invalidation" below). Without this, an orphan awaiter from the previous JS instance consumes the next queued command and routes its reply to a KWin callback that no longer exists.
   b. Unload the script via `Scripting.unloadScript(name)` (returns `bool`).
   c. Release the bus name.
3. If the script disappears (KWin crash/restart): Perch watches `NameOwnerChanged` for `org.kde.KWin`. When the name loses its owner it invalidates polls (same reason), fails in-flight commands with `BackendDisconnected`, forgets its window snapshots and emits `backend_disconnected`. When a new owner appears it trusts that connection instead, re-installs and re-runs the script, waits for `ScriptReady` and re-emits `backend_connected`; a failed reload emits `backend_error`. The same reload runs when KWin stays up but no `PollCommand` has arrived for `POLL_WATCHDOG_S`: the script's poll chain broke. Hotkey bindings are not re-registered. Window state is not lost because `state.json` on disk is authoritative.

Every failure a call can meet (a timeout, a lost script, a refused or malformed reply) leaves the backend as a [03-backend-interface.md](03-backend-interface.md) §Errors type. Error text names the command and the script's error kind, never the reply, which can carry window titles.

### Poll invalidation

Bug surfaced by the M2.5 spike and fixed there before the real backend inherits it (see [`experiments/kwin_ipc_spike/SPIKE_RESULTS.md`](../experiments/kwin_ipc_spike/SPIKE_RESULTS.md) §cycle probe).

When `unloadScript` is called, the JS callback chain dies, but any Python coroutines that are currently inside a `PollCommand` method handler are still `await`ing the command queue. The next command Perch queues (after reload) gets handed to one of those orphans, which sends its reply back over D-Bus to a callback ID KWin has already freed — so the *new* script instance never sees the command. Symptom: first echo after reload hangs until its 5 s timeout.

The fix is a generation-gated `PollCommand`:

1. `KWinBackend` holds an `asyncio.Event` (`_invalidated`).
2. Each `PollCommand` snapshots `self._invalidated` at entry and races `queue.get()` against `invalidated.wait()` (plus the 5 s heartbeat ceiling).
3. On unload / reload, `stop()` calls `invalidate_polls()`: atomically swaps in a fresh `Event` and signals the old one. All orphan awaiters bound to the old event immediately return `{"nop": true, "reason": "invalidated"}`; all new `PollCommand` calls see the fresh event.

Inbound ordering: `stop()` must call `invalidate_polls()` *before* `unloadScript`, to guarantee orphans are drained before KWin tears down the callbacks. A command that reaches a poll in the same instant it is invalidated is put back for the next poll, not lost.

### Script installation strategy

All install modes mirror the bundled script into the same destination:
`$XDG_DATA_HOME/kwin/scripts/org.milnet01.perch/`, which defaults to
`~/.local/share/kwin/scripts/org.milnet01.perch/`. KWin on Wayland runs
on the host and only reads scripts from the standard search path — so a
dev checkout in the repo, a Flatpak container's `/app/` path, and an RPM's
`/usr/share/` path all need the same copy-out step.

Inside a Flatpak, `$XDG_DATA_HOME` is redirected into the sandbox and is
**not** honoured: the target is resolved from `$HOME` so it lands on the
host, where KWin can read it. `PERCH_KWIN_SCRIPT_TARGET` overrides the
whole resolution, sandbox included.

Only the *source* differs:

- **Packaged install (RPM/AUR)**: source tree is shipped as package
  data under the installed `perch` Python package. The backend reads it
  via :data:`perch.backend.kwin.BUNDLED_SCRIPT_DIR`. No additional
  system-wide `/usr/share/perch/kwin/` path is created — the package
  directory is the source of truth.
- **Flatpak** (see [10-packaging.md](10-packaging.md)): source is the
  Flatpak-private package directory (same
  `BUNDLED_SCRIPT_DIR` read from inside the sandbox). The Flatpak
  manifest grants `--filesystem=xdg-data/kwin/scripts:create` so the
  mirror step can write the host-visible copy.
- **Dev install** (`pip install --user --break-system-packages -e .`):
  source is the in-tree `src/perch/backend/kwin/script/` directory; target
  is unchanged. ``PERCH_KWIN_SCRIPT_TARGET`` can redirect the target
  (tests use this; end users shouldn't).

The mirror is handled by :func:`perch.backend.kwin.install.ensure_installed`.
It skips the copy when the installed version and a digest of the files both
match the bundled script, and rewrites the install otherwise. It refuses to
replace a non-empty directory that is not a Perch script.

The script is **versioned** (in `metadata.json` `KPlugin.Version` — see
:data:`perch.backend.kwin.BUNDLED_SCRIPT_VERSION`) and **pinned** by the
Python backend — Perch refuses to load a script whose version isn't the
bundled one, to avoid behaviour drift between JS and Python halves.
:class:`perch.backend.kwin.install.ScriptVersionMismatch` is raised if
after install the on-disk version still doesn't match (shipped package
is broken or filesystem intervened).

### Outputs

`workspace.screens` on Plasma 6 returns `QList<KWin::Output*>`. Perch reads it with the `queryOutputs` command, and the script sends `OutputsChanged` on `workspace.screensChanged`. Perch then re-queries once (a change arriving meanwhile runs it once more) and announces each difference from the outputs it last announced, so a change is reported once whatever other queries ran. A window event naming an output not yet announced is held until that re-query has announced it ([03-backend-interface.md](03-backend-interface.md) §Event ordering guarantees).

While every monitor is off, KWin lists a stand-in output named `Placeholder-1` and moves windows onto it. It is not a monitor, so `list_outputs` leaves out any output whose name starts `Placeholder-`, and the core sees no monitor connected ([09-layouts-profiles.md](09-layouts-profiles.md) §Edge cases).

The legacy `org.kde.KWin.Management.screens` D-Bus interface exists but is less complete than the script-sourced path; prefer the script.

### Virtual desktops

The script reports desktops, not a KWin D-Bus call. KWin numbers them from 1 (`x11DesktopNumber`); `main.js` subtracts 1 before replying, so Python receives the 0-based `DesktopIndex` directly. A window on every desktop is `-1`.

### Hotkeys

Two providers share the :class:`HotkeyProvider` protocol in
`src/perch/backend/kwin/hotkeys.py`; `choose_provider()` picks one at
startup. `start()` may be called again on a running provider: it only
re-points the press callback, so a press never fires twice. The backend's
`set_hotkeys` hands the whole binding set to the provider's `bind_all`.

**Inside a Flatpak: `org.freedesktop.portal.GlobalShortcuts`.** Used
when `/.flatpak-info` is present, or when the caller injects a portal
factory. Flow:

1. `CreateSession(options)` answers with `org.freedesktop.portal.Request.Response`
   on a Request path, and that reply can arrive before the call returns.
   So Perch subscribes FIRST, at the path the portal will use — derived
   from its unique bus name and the `handle_token` it puts in `options`
   — then makes the call and reads `session_handle` from the reply.
   `src/perch/portal.py::call_with_response` does this for every portal
   call; a portal that ignores `handle_token` answers on another path,
   and the subscription moves there.
2. `BindShortcuts(session_handle, shortcuts, parent_window, options)`
   sends every `(id, {preferred_trigger, description})` in one call,
   through the same handshake. The portal allows one bind per session, so
   any change — a new, changed or removed hotkey — closes the session
   (`org.freedesktop.portal.Session.Close`) and binds the whole new set on
   a fresh one. Re-sending an unchanged set does nothing. The Response
   lists the shortcuts actually bound; any other id is reported as a
   failure.
3. `GlobalShortcuts.Activated(session_handle, id, timestamp, opts)`
   fires on every press; Perch dispatches by id to the registered
   callback.

Triggers are XDG form (`CTRL+SHIFT+q`), rendered by
`perch.backend.accel` ([03-backend-interface.md](03-backend-interface.md)
§Hotkey accelerators). `stop()` closes the session. There is no probe:
starting the provider creates a real session, and if that fails in any way
Perch logs a warning and falls back to KGlobalAccel.

**Otherwise: KGlobalAccel** (`org.kde.kglobalaccel` on the session bus).
Hotkeys show up in *System Settings → Shortcuts* under the "Perch"
component. Interface shapes are those of KDE's
`kf6_org.kde.KGlobalAccel.xml` and `kf6_org.kde.kglobalaccel.Component.xml`;
`tests/backend/kwin/test_hotkeys.py` checks Perch's proxies against copies
of both.

- An action id is `[perch, <callback_id>, Perch, <description>]`.
- Registering checks `globalShortcutAvailable(key, "perch")` first.
  `setShortcutKeys` grants a key another application already uses, so
  this check is the only way to see the conflict; a taken key raises
  `HotkeyBusyError`, which the backend turns into a `backend_error`
  signal and a raised `BackendUnsupported` — the type the X11 backend
  raises for the same conflict.
- Then `doRegister(action_id)`, then
  `setShortcutKeys(action_id, [(key,)], SetPresent | NoAutoloading)`. A key
  set without `doRegister` first is refused (an empty reply). The key is
  Qt's packed "modifiers | key" integer, so named keys (`Left`, `Esc`,
  `Del`) work. `NoAutoloading` makes Perch's `config.toml` the source of
  the binding rather than KDE's saved copy.
- Presses arrive as `globalShortcutPressed(component, action, timestamp)`
  on `org.kde.kglobalaccel.Component` at `/component/perch`, not on
  `org.kde.KGlobalAccel`.
- Unbinding calls `unregister("perch", <callback_id>)`; a failure is
  logged as a warning. `stop()` unregisters every action.

Measured against Plasma 6.8 / KF6 on 2026-12-04: the order rule, the
conflict behaviour and the component path above.

Both providers' signal listeners restart after a bus error, waiting from
1 s doubling to 30 s; a listener that ran healthily for 30 s or more
restarts after 1 s again.

**Env override for tests and unusual installs**:
`PERCH_HOTKEY_PROVIDER=mock|portal|kglobalaccel` forces that provider.

`can_register_hotkeys = True` on this backend.

## Capabilities declared

```python
Capabilities(
    can_set_position      = True,
    can_set_size          = True,
    can_set_monitor       = True,
    can_set_desktop       = True,
    can_set_state         = True,
    can_enumerate_windows = True,
    can_observe_geometry  = True,
    can_observe_outputs   = True,
    can_register_hotkeys  = True,
    can_preplace_windows  = False,  # placed a few ms after windowAdded
    notes = "KWin scripting on Plasma ≥ 6 via bundled script "
            "+ GlobalShortcuts portal (KGlobalAccel fallback). "
            "Pre-paint placement is not implemented; a brief "
            "first-frame jump is possible."
)
```

## Identity sourcing

| Field | KWin source (via script, Plasma 6 API) |
|---|---|
| `app_id` | `window.resourceClass` when it equals `window.desktopFileName`, else `window.resourceName`. A native Wayland window has its app id in both; its `resourceName` is the program file's name, which every Python app shares. An X11 window's `resourceName` is its `WM_CLASS` instance |
| `old_app_id` | `window.resourceName` when it differs from `app_id`: what Perch 2.0.2 and older sent as `app_id`. Rules and saved positions made under it keep working ([02 §Identity keying](02-state-format.md#identity-keying)) |
| `wm_class` | `window.resourceClass` |
| `title` | `window.caption` |
| `pid` | `window.pid` |
| `type` | `window.windowType` → mapped to `WindowType`; any `window.popupWindow` (a tray or applet menu) and the dropdown, popup, combo-box and applet-popup types map to `MENU` |
| `parent` | `window.transientFor` when `window.transient` — the owner of a dialog; absent for a top-level window |
| `resizable` | `window.resizeable`, `minSize` and `maxSize` — false when the width or the height is fixed. `resizeable` alone stays true while either side is free |
| `state` | Composed from `window.fullScreen`, `window.minimized`, `window.maximizeMode` |

Plasma 6 scripting renamed `client*` properties and signals to `window*` across the API; use the new names. Any KWin documentation that still says `client.caption` is stale.

## Plasma 5 vs Plasma 6

Perch targets **Plasma 6** as the minimum. Plasma 5 support would require a substantially different JS script (`clientAdded` vs `windowAdded`, `clientList` vs `windowList`, etc.) and is explicitly excluded from v1. Plasma 6 is the current shipping version on every modern distro and has been since late 2023.

If/when Plasma 5 support is added (post-v1), it ships as a *second* bundled script selected at install time by KWin version detection. This doc is updated then.

## Edge cases

- **Window with no `app_id`** (some Java / Electron apps early in startup): the script withholds `WindowAdded`, checking every `WM_CLASS_POLL_MS`, and sends it as soon as `app_id` is non-empty; after `WM_CLASS_RETRY_MS` it sends `app_id=""` and the core uses title-based identity.
- **XWayland clients** are reported by KWin alongside native Wayland windows. They have both `resourceName` and `resourceClass` set (measured 2026-12-22 on a virtual KWin).
- **Per-output scaling**: KWin reports logical coordinates; Perch stores them as-is.
- **Decorations**: the script's `frameGeometry` values include server-side decorations. The X11 backend reports the same outer frame ([04-backend-x11.md](04-backend-x11.md) §Reading geometry), so positions saved in one session type fit the other.
- **API break on 6.x.y minor releases**: KWin scripting has no formal stability promise. Each point release should be smoke-tested. See [11-roadmap.md](11-roadmap.md) risks list.

## Testing strategy

- **Unit tests** against `MockBackend` (same as all backends).
- **M2.5 spike**: [`experiments/kwin_ipc_spike/`](../experiments/kwin_ipc_spike/) — a ~30-line JS script + sdbus-python host + measurement harness that exercises the long-poll round-trip, **done 2026-04-20 on Plasma 6.6.4**. See [`SPIKE_RESULTS.md`](../experiments/kwin_ipc_spike/SPIKE_RESULTS.md) for the recorded numbers (p50 = 138 µs, p99 = 452 µs over 10 000 round-trips; reload/recovery clean after the orphan-awaiter fix). Plasma 6.2 / 6.3 / Neon-unstable runs are deferred to M5-prep.
- **Integration test (M5)**: spin up `kwin_wayland --virtual` in CI, install the script, drive scripted window lifecycles, assert round-trip. Command: `dbus-run-session -- kwin_wayland --virtual --width 1920 --height 1080 --exit-with-session <test-runner>`. Packages: `kwin-wayland` on Fedora/openSUSE, `kwin-wayland + kwin-wayland-backend-virtual` on Debian. Ubuntu 24.04 runner's `kwin-wayland` is 1-2 minor versions behind KDE upstream; a Fedora container (`registry.fedoraproject.org/fedora:42` or `ghcr.io/kdeneon/plasma:unstable`) is more reliable for edge-version testing.
- **CI cadence**: the headless KWin test is a **nightly job**, not a per-PR gate. Phase 2.5 finding: `kwin_wayland --virtual` in GitHub Actions is fragile (needs `libseat`/`seatd` or `--no-lockscreen`, writable `XDG_RUNTIME_DIR`, and the upstream-vs-distro version skew). Gating every PR on it would cause frequent false-red builds. PRs run the mock-backend compliance suite; the nightly job runs the real-KWin integration.
- **Manual test checklist** in `docs/testing/kwin-checklist.md` (created in M5).

## Out of scope

- Activities (KDE's grouping above virtual desktops). Activity-scoped rules are a v2 feature.
- Plasma's own "Special Window Rules" — Perch does its own thing rather than wrap KWin's rules editor.
- Plasma 5.
