# 04 — Backend: X11 / EWMH

Reference implementation target for any non-Wayland desktop. Works on Xfce, MATE, Cinnamon, LXQt, i3, bspwm, fluxbox, Openbox, and Plasma-X11. Also usable under XWayland for X11-only apps on Wayland compositors — but that is *not* how we support Wayland compositors; see [05-backend-kwin.md](05-backend-kwin.md) and [06-backend-stubs.md](06-backend-stubs.md).

This doc was updated during Phase 2 research. Notable changes:

- Switched from `python-ewmh` to `python-xlib` + an in-tree EWMH helper (`python-ewmh` is unmaintained since 2017 and not packaged on Fedora/openSUSE).
- Added a "WM quirks" subsection (i3 tiled-window gravity, Openbox map race, Plasma-X11 GTK shadows).
- Added XWayland caveats (synthetic output names, fractional scale invisible).

## Protocol used

- **EWMH** (Extended Window Manager Hints) — the de-facto standard set of X11 properties for window-manager interaction.
- **ICCCM** — for legacy bits EWMH doesn't cover (e.g. `WM_CLASS`, `WM_TRANSIENT_FOR`).
- **XRandR** — for output/monitor enumeration and change events.

Perch does not speak any WM-specific extension on X11. Anything WM-specific is a bug in our side of the API.

## Transport

- One X11 connection via **`python-xlib`** directly. A small in-tree EWMH helper (`perch/backend/x11/ewmh.py`) wraps atoms we actually use (`_NET_WM_STATE`, `_NET_MOVERESIZE_WINDOW`, `_NET_WM_DESKTOP`, `_NET_FRAME_EXTENTS`, `_NET_WM_WINDOW_TYPE`, `_NET_CURRENT_DESKTOP`, `_NET_NUMBER_OF_DESKTOPS`, `_NET_WM_PID`, `_NET_WM_NAME`). Scope is deliberately narrow — we don't reimplement a full EWMH library.
- Event loop integration via `QSocketNotifier(conn.fileno(), Read)` → dispatch pending events in the Qt main thread.
- No threads. X11 is single-connection, single-reader; we keep it that way. `python-xlib`'s `Display` is not thread-safe; if background work is ever needed, open a **second** `Display()` in the worker — never share.

### Drain loop and flushing

Confirmed in Phase 2.5 research:

- `QSocketNotifier` is level-triggered on POSIX — correct for the X socket.
- **One readable wakeup can cover multiple queued events.** Always drain with `while d.pending_events(): handle(d.next_event())`.
- **Call `d.flush()` after sending requests** from non-event contexts (outbound geometry writes, property reads). `python-xlib` buffers writes; without the flush, requests sit in userspace.
- **Never call `d.sync()` on the main thread.** It's a round-trip that blocks until the server replies. `d.flush()` is non-blocking and is what we want.
- **Never call `d.next_event()` without `pending_events()` first.** It blocks the Qt thread.
- **Events can arrive during a reply wait.** While `python-xlib` waits for a reply it moves any event it reads into its own queue, so the socket is empty and `QSocketNotifier` never fires for it. Every public backend method that talks to the server therefore checks `pending_events()` when it returns and, if anything is queued, schedules a drain on the next turn of the Qt loop.

```python
def _drain(self) -> None:
    while self.d.pending_events():
        self._handle(self.d.next_event())
# Flush at the end of any sync request batch outside the drain loop:
self.d.flush()
```

## Window lifecycle

| Native | Perch event |
|---|---|
| `PropertyNotify(_NET_CLIENT_LIST)` on root adds a window | `window_opened` |
| `PropertyNotify(_NET_CLIENT_LIST)` drops a window, or `DestroyNotify` | `window_closed` |
| `UnmapNotify` on a tracked window | re-reads `_NET_CLIENT_LIST` (a minimised window is unmapped but still listed) |
| `PropertyNotify` on a property the window's info is read from | `window_changed` for title, type, state and the other non-placement fields; `geometry_changed` when the desktop or frame extents moved it |
| `ConfigureNotify` | `geometry_changed` (only the geometry is re-read) |

When one change moves both kinds of field (maximising changes the state and the size), `window_changed` goes out first. Property changes outside that set, such as `_NET_WM_USER_TIME`, are ignored. A missing `_NET_CLIENT_LIST`, as while a window manager restarts, keeps the window list as it was rather than closing every window.

`override_redirect=True` windows (tooltips, menus, splash screens that bypass the WM) are ignored unconditionally.

## Reading geometry

Perch's geometry is the window's outer frame, title bar included ([03-backend-interface.md](03-backend-interface.md) §Coordinate system). X11 `ConfigureNotify` reports coordinates *relative to the parent*, which for reparenting WMs is the WM's decoration frame, not the root. So Perch:

1. Translates `(0,0)` of the client window to root coords via `XTranslateCoordinates` and reads its size with `GetGeometry`.
2. Grows that rectangle by `_NET_FRAME_EXTENTS` to get the frame. A window without the property (undecorated, or not yet framed) has zero extents; when the WM sets it later, its `PropertyNotify` re-reads the geometry.

## Setting geometry

EWMH offers `_NET_MOVERESIZE_WINDOW` with explicit gravity bits. Perch uses `NorthWestGravity`, under which `x`, `y` name the frame's top-left corner and `w`, `h` the client size:

- Restore to `(x=100, y=40)` puts the frame's top-left, title bar included, at `(100, 40)`.
- The size sent is the frame's minus `_NET_FRAME_EXTENTS`, so the frame ends up the size Perch asked for.
- Openbox places a `StaticGravity` request one border width off in both directions; `NorthWestGravity` lands exactly.

For `can_set_state`:

- **Maximize** — set `_NET_WM_STATE_MAXIMIZED_HORZ` + `_NET_WM_STATE_MAXIMIZED_VERT` via `_NET_WM_STATE` client message.
- **Fullscreen** — `_NET_WM_STATE_FULLSCREEN`.
- **Minimize** — ICCCM `WM_CHANGE_STATE` client message with `IconicState = 3`. (`python-xlib` 0.33 has no `XIconifyWindow` wrapper; this is the underlying protocol `XIconifyWindow` emits in `libX11`.)

### Source-indication bits

`_NET_MOVERESIZE_WINDOW`'s `data.l[0]` packs a **source-indication value in bits 12..15** (not 12..13, which is a common misreading). Perch sends `2` (pager/taskbar), the same value `wmctrl` and `libwnck` use. Applications sending for their own windows use `1`; WM-internal clients use `0`. Same three-value set applies to `data.l[3]` of `_NET_WM_STATE` client messages.

## Monitors (XRandR)

`list_outputs()` queries XRandR:

- `xrandr.get_screen_resources_current()` for the list.
- Per output: `get_output_info()`, then `get_crtc_info()` for the position/size of the active CRTC.
- Scale is always `1.0` on native X11. (Fractional scaling in X exists only via toolkit magic; there is no per-output scale in the protocol.)
- `is_primary` via `xrandr.get_output_primary()`.

`output_added` / `output_removed` / `output_changed` are emitted on `RRScreenChangeNotify` + `RRCrtcChangeNotify`. Perch debounces these (200 ms) so unplugging a cable that triggers three sub-events is reported once.

A server without the XRandR extension does not stop the backend. `python-xlib` binds its `xrandr_*` methods only when the extension is present, so an absent one surfaces as `AttributeError`; Perch logs a warning and reports the whole X screen as one output named `screen` (the name Xvfb gives its single output), so windows still have a monitor and restore keeps working. Hot-plug reporting is blind.

`_NET_WORKAREA` is a single root-level rect per desktop, and some WMs publish only the primary output's area. A change to it, or to `_NET_CURRENT_DESKTOP`, refreshes the outputs through the same 200 ms debounce, so a panel appearing reaches the core as `output_changed`. A window event that arrives while that debounce is pending runs the refresh first, so the window's monitor is resolved against current outputs and the output events come first. Where it misses an output entirely, that output keeps its full geometry as its work area rather than an empty rect — no struts are known there, so none are subtracted.

## Virtual desktops

- `current_desktop()` → `_NET_CURRENT_DESKTOP`.
- `desktop_count()` → `_NET_NUMBER_OF_DESKTOPS`.
- Setting a window's desktop: `_NET_WM_DESKTOP` client message. `0xFFFFFFFF` is sticky/all.

Some WMs (i3, bspwm) model workspaces non-linearly. Perch treats the EWMH desktop list as a flat 0..N-1 array; users on workspace WMs may find the mapping awkward, documented in the manual.

## Hotkeys

X11 global hotkeys use `XGrabKey` on the root window, with a **lock-mask fan-out** so the grab covers every combination of `NumLock` / `CapsLock` / `ScrollLock` the user might have set when pressing the key:

```python
# The power set of the three lock bits — eight grabs when all three are bound.
lock_masks = [0]
for bit in (X.LockMask, numlock_mask, scrolllock_mask):
    if bit:
        lock_masks += [m | bit for m in lock_masks]
for extra in lock_masks:
    root.grab_key(keycode, mods | extra, 1, X.GrabModeAsync, X.GrabModeAsync)
```

`numlock_mask` and `scrolllock_mask` are both resolved dynamically at startup via `d.get_modifier_mapping()` — layouts vary in which Mod bit carries each, and ScrollLock is often bound to none, in which case its mask is `0` and the set collapses.

Perch:

- Reads the accelerator with the shared reader ([03-backend-interface.md](03-backend-interface.md) §Hotkey accelerators) and grabs the X keysym it names (`Del` → `Delete`, `,` → `comma`).
- Registers via `grab_key` with `GrabModeAsync`, `owner_events=True`.
- Replacing a binding checks the new key first, so a key that cannot be read, or that the keyboard layout lacks, raises `BackendUnsupported` and leaves the old binding in place. A replacement refused because another client holds the key also puts the old binding back.
- Handles `KeyPress` on root → fires `hotkey_fired(callback_id)`.
- `stop()` forgets every binding; the grabs end with the connection.
- Advertises `can_register_hotkeys = True`.

Caveats:

- If another application has already grabbed the same key (common under Plasma-X11, which has KGlobalAccel grabbing many combos), `grab_key` raises `BadAccess`. Perch catches it and surfaces "hotkey unavailable: <accel>" to the user rather than silently failing.
- Key repeat delivers a rapid `KeyRelease`+`KeyPress` pair with matching timestamps; filter these when we only want one fire per press.

## Capabilities declared

```python
Capabilities(
    can_set_position      = True,
    can_set_size          = True,
    can_set_monitor       = True,    # via coordinate math; no dedicated API
    can_set_desktop       = True,
    can_set_state         = True,
    can_enumerate_windows = True,
    can_observe_geometry  = True,
    can_observe_outputs   = True,
    can_register_hotkeys  = True,
    can_preplace_windows  = False,   # X11 has no "position before first map" primitive
    notes = "X11/EWMH via python-xlib + in-tree EWMH helper. "
            "override_redirect windows are ignored. "
            "i3 tiled windows ignore geometry writes; Perch skips them."
)
```

## Identity sourcing

| `WindowInfo` field | X11 source |
|---|---|
| `app_id` | `WM_CLASS` *instance* (first of the two strings). Lowercased for stability. |
| `wm_class` | `WM_CLASS` *class* (second string), verbatim. |
| `title` | `_NET_WM_NAME` if UTF-8, else `WM_NAME`. |
| `pid` | `_NET_WM_PID`, else `None`. |
| `type` | `_NET_WM_WINDOW_TYPE` → map to `WindowType`. Absent (xterm, xclock and many classic apps): dialog when `WM_TRANSIENT_FOR` is set, otherwise normal (EWMH §5.6). |
| `state` | `_NET_WM_STATE` flags → pick one per priority: fullscreen > maximised > minimised > normal. |

Setting `MINIMIZED` sends the ICCCM `WM_CHANGE_STATE` message. Coming back out needs `_NET_ACTIVE_WINDOW` (wm-spec §5.7), because clearing `_NET_WM_STATE` bits does nothing to a window the WM has unmapped. `set_state(NORMAL)` therefore checks `_NET_WM_STATE_HIDDEN` directly (the single `state` above ranks maximised first, so a maximised window that is also minimised reads as maximised) and sends the activation only when it really is iconified — activating also raises and focuses, and doing that unconditionally would make applying a layout shuffle the focus across every window it touches.
| `role` | `WM_WINDOW_ROLE`. |
| `parent` | `WM_TRANSIENT_FOR`. |
| `resizable` | `WM_NORMAL_HINTS`: false when it sets a minimum size equal to its maximum size. |

## Focus

`get_active_window()` reads root's `_NET_ACTIVE_WINDOW` and answers from the window cache. A window outside `_NET_CLIENT_LIST`, or a desktop or dock window, reads as no focus. Some clients never take focus (xclock declines it), so the WM never makes them active.

## Window subscription pattern

Healthy EWMH clients (wmctrl, tint2, polybar) all do this:

1. On the root window, select `SubstructureNotifyMask | PropertyChangeMask` — catches `_NET_CLIENT_LIST`, `_NET_CURRENT_DESKTOP`, `_NET_ACTIVE_WINDOW` changes.
2. For every top-level listed in `_NET_CLIENT_LIST`, select `PropertyChangeMask` so we get `PropertyNotify` for `_NET_WM_STATE`, `_NET_FRAME_EXTENTS`, `WM_CLASS`, `WM_NAME`.
3. On `PropertyNotify(_NET_CLIENT_LIST)` on root, diff old/new list and `change_attributes` on the newcomers. `DestroyNotify` cleans up naturally.

**Always guard per-window calls for `BadWindow` / `BadMatch`** — windows vanish mid-request and the `change_attributes` call races their destruction. `change_attributes` is a `Request` (no reply), so errors surface *asynchronously* through the global error handler, not as Python exceptions. Use `CatchError` with an explicit `flush()`:

```python
catch = Xlib.error.CatchError(Xlib.error.BadWindow, Xlib.error.BadMatch)
for w in client_list():
    w.change_attributes(event_mask=X.PropertyChangeMask, onerror=catch)
d.flush()
# Errors materialise via the global error handler; CatchError captures the
# first BadWindow/BadMatch seen so we can demote it to a debug log.
```

The same rule applies to `send_event`, `grab_key`, and `destroy` — only `ReplyRequest`s (`get_geometry`, `get_full_property`, `translate_coords`) raise `BadWindow` / `BadMatch` inline.

## Edge cases and known workarounds

- **Chromium / Electron apps** set `WM_CLASS` late. Perch re-reads `WM_CLASS` on each `PropertyNotify` matching that atom, retrying up to **5 times over ~2 s**. After that it gives up and uses whatever the current value is (likely empty); identity then falls back to title-based matching. Still current in 2026 (Electron inherits Chromium's X11 code path).
- **Steam client** reparents itself; early `ConfigureNotify` events arrive with nonsense parents. Perch filters events until `_NET_WM_STATE` is first set (marks WM has claimed the window). Comment in-code documents this.
- **GTK CSD windows** draw their own decorations but report `_NET_FRAME_EXTENTS` anyway (often zeros). Adding zero is a no-op; this is fine.
- **Connection reset during setup.** The server can accept the socket and then drop it mid-handshake — an X session ending as Perch starts, or a freshly launched `Xvfb` in CI. python-xlib wraps the underlying `ConnectionResetError` in `Xlib.error.ConnectionClosedError`, which subclasses `Exception` alone and is therefore *not* caught by an `OSError` / `ConnectionError` handler; it has to be named explicitly. `start()` names it at all three points it can fire (the `Display()` constructor, the subscription handshake, the first cache-priming round-trips) and raises `BackendUnavailable`, tearing down the half-open display first. `BackendUnavailable` rather than `BackendDisconnected` because the backend never came up.
- **Fullscreen flicker on restore** — some WMs briefly place the window at its constructor-coords before `_NET_MOVERESIZE_WINDOW` takes effect. There is no X11 way to "pre-position before map," so `can_preplace_windows = False` on this backend.

## WM quirks

Phase 2 research confirmed these are worth documenting:

- **i3 — tiled windows ignore gravity bits.** `_NET_MOVERESIZE_WINDOW` is honoured only for floating windows; tiled windows snap to their container regardless. Perch's response: when running under i3, skip geometry restore for windows in tiled state. Detected via `_NET_WM_STATE` and i3-ipc-free heuristics (i3 does not expose its state via EWMH).
- **Openbox map race.** `_NET_FRAME_EXTENTS` can be set after the window appears in `_NET_CLIENT_LIST`, so the first read sees the client area alone. The property's `PropertyNotify` re-reads the geometry and reports the frame as `geometry_changed`.
- **Plasma-X11 — GTK shadow margins on some apps.** KWin includes client-side-shadow margins in the frame extents it reports for some GTK apps, which makes the frame Perch reads larger than the visible window. Not a Perch bug; results in geometry values that are "correct" but look slightly off to the eye. Documented as-is; no workaround attempted.
- **XWayland under Plasma/GNOME Wayland.** XRandR reports outputs as `XWAYLAND0`, `XWAYLAND1`, … with positions that *usually* match the Wayland compositor's logical layout. Fractional scale is invisible from X11 — coordinates are in logical pixels, not physical. Perch's output-name matching correlates by geometry/position when the Wayland backend is also known, so a user who named a profile under Plasma Wayland ("Docked") can reuse it from an X11 Perch session with matching topology. This correlation is best-effort and documented in `09-layouts-profiles.md`.

## Testing strategy

- **Unit tests** against `MockBackend` cover the core's assumptions.
- **Integration tests** spin up an `Xvfb` server and a lightweight WM (`openbox` is 800 KB and behaves as an EWMH-compliant reference). A pytest fixture launches `Xvfb -displayfd N` so Xvfb picks a free display number and writes it to the FD (fixed-number `Xvfb :99` is flaky in CI — shared runners leave stale `/tmp/.X99-lock` files). Openbox is launched with `--sm-disable` against that display; the fixture then polls root for `_NET_SUPPORTING_WM_CHECK` to confirm the WM has claimed the session before yielding. Perch's X11 backend connects to that display with a throwaway config. CI runs these under `pytest -m x11`. `pytest-xvfb` alone is insufficient — it manages the Xvfb process only and does not launch a WM.
- Known window managers tested: openbox (reference), i3 (workspace WM), Plasma-X11 (heavyweight). The test matrix lives in CI config, not in this doc.
- **Openbox status**: upstream is dormant (last release 3.6.1, 2015) but openbox remains packaged on every relevant distro and is still the de-facto reference EWMH WM for headless Xvfb testing. Keep using it; flag for revisit in the roadmap if that ever changes.

## Out of scope

- EWMH properties not related to geometry: `_NET_WM_USER_TIME`, `_NET_WM_STRUT_PARTIAL`, `_NET_WM_STRUT` — Perch ignores them.
- GTK/KDE-toolkit-level hints (`_GTK_FRAME_EXTENTS`, `_KDE_NET_WM_FRAME_STRUT`) — not needed; EWMH equivalents are enough.
- XInput2 devices — mouse/keyboard discovery, multi-seat. Perch does not care.
