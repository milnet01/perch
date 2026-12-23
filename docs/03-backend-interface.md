# 03 — Backend interface

The contract every compositor backend implements. This is the **most important doc** in the project — if the interface is wrong, every backend and every feature pays for it.

## Design rules

1. **Async by default.** All I/O methods return awaitables. Most compositor transports (D-Bus, X11 socket, IPC pipes) are async in practice; synchronous shims hide the real cost.
2. **Events flow one way.** Backends emit events to the core via a Qt signal interface. The core never polls.
3. **Capabilities are explicit.** A backend declares what it can and cannot do; the core never assumes.
4. **No silent workarounds.** If a backend is asked to do something it cannot, it raises `BackendUnsupported` — the core decides how to degrade (disable the menu entry, show a tooltip, …). Per the project rule, workarounds are documented in-code when they are genuinely unavoidable.
5. **Stable data shapes.** Backends return frozen dataclasses; no dict-of-anything bags.

## Data types

```python
# perch/backend/types.py  (indicative — final location under M1)

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol, AsyncIterator

WindowId = str          # backend-chosen opaque handle; stable for the life of the window
OutputName = str        # e.g. "DP-1", "eDP-1"
DesktopIndex = int      # 0-based; -1 means "all desktops" / "sticky"


class WindowType(StrEnum):
    NORMAL   = "normal"
    DIALOG   = "dialog"
    SPLASH   = "splash"
    UTILITY  = "utility"
    TOOLBAR  = "toolbar"
    MENU     = "menu"
    DOCK     = "dock"
    DESKTOP  = "desktop"
    UNKNOWN  = "unknown"


class WindowState(StrEnum):
    NORMAL     = "normal"
    MAXIMIZED  = "maximized"
    MINIMIZED  = "minimized"
    FULLSCREEN = "fullscreen"


@dataclass(frozen=True, slots=True)
class Geometry:
    x: int
    y: int
    w: int
    h: int


@dataclass(frozen=True, slots=True)
class WindowInfo:
    id:          WindowId
    app_id:      str                       # Wayland app_id, or X11 WM_CLASS instance
    wm_class:    str                       # X11 class (or "" on Wayland if unknown)
    title:       str
    pid:         int | None
    type:        WindowType
    state:       WindowState
    geometry:    Geometry                  # in root / global coords
    monitor:     OutputName                # the output the window is mostly on
    desktop:     DesktopIndex              # -1 if sticky / all
    parent:      WindowId | None = None    # transient-for relationship
    role:        str = ""                  # X11 WM_WINDOW_ROLE; "" on Wayland
    resizable:   bool = True               # False when its width or height is fixed
    old_app_id:  str = ""                  # KWin only: the app_id Perch 2.0.2 and older gave it, if different


@dataclass(frozen=True, slots=True)
class OutputInfo:
    name:         OutputName               # "DP-1", "eDP-1"
    geometry:     Geometry                 # position + logical size in the global coord space
    work_area:    Geometry                 # geometry minus panels/struts
    scale:        float                    # e.g. 1.0, 1.5, 2.0
    refresh_mhz:  int                      # refresh rate × 1000
    is_primary:   bool                     # a backend with none marks a stand-in
    is_connected: bool


@dataclass(frozen=True, slots=True)
class Capabilities:
    """What this backend can and cannot do. Filled in by each backend at init."""
    can_set_position:       bool
    can_set_size:           bool
    can_set_monitor:        bool           # move a window to a specific output
    can_set_desktop:        bool
    can_set_state:          bool           # minimize/maximize/fullscreen
    can_enumerate_windows:  bool
    can_observe_geometry:   bool           # emit geometry_changed events
    can_observe_outputs:    bool           # emit output_changed events
    can_register_hotkeys:   bool
    can_preplace_windows:   bool           # apply geometry before the first paint
    notes:                  str = ""       # human-readable caveats
```

"Pre-placement" means the backend applies remembered geometry *before* the window's first paint, so the window does not flash at its default place and then move. No backend claims it. X11, Mutter, Sway and Hyprland expose no such hook. KWin's best-effort version was removed in M9.f.15 because it left windows stuck on top, and its backend now returns `False` too.

`WindowInfo` is always a snapshot. The core never holds a reference to a live backend object — if it wants fresh data it asks the backend again.

## Events

Backends emit events as Qt signals. The core connects handlers at startup and relies on signal/slot queuing to serialise events on the main thread.

```python
# perch/backend/base.py

from PySide6.QtCore import QObject, Signal

class WindowBackend(QObject):

    # Window lifecycle
    window_opened      = Signal(WindowInfo)
    window_closed      = Signal(WindowId)
    window_changed     = Signal(WindowInfo)   # title / type / state change; not geometry
    geometry_changed   = Signal(WindowId, Geometry, OutputName, DesktopIndex)

    # Output lifecycle
    output_added       = Signal(OutputInfo)
    output_removed     = Signal(OutputName)
    output_changed     = Signal(OutputInfo)   # resolution / position / scale / primary flag

    # Backend health
    backend_connected    = Signal()
    backend_disconnected = Signal(str)        # reason
    backend_error        = Signal(str)        # non-fatal warning
```

### Event ordering guarantees

- `window_opened` is always emitted *before* the first `geometry_changed` for that window.
- `window_closed` is terminal; no further events for that `WindowId` after it.
- Output events are emitted *before* any window events referencing a new output.
- If the compositor's native protocol cannot guarantee this ordering, the backend must buffer and reorder.

### What is *not* an event

- "Window focused" — not needed for geometry management in v1.
- "Mouse click on window" — Perch does not care.
- "Urgent hint set" — not needed.

Adding events later is allowed; removing them requires a deprecation cycle documented in [11-roadmap.md](11-roadmap.md).

## Methods

```python
class WindowBackend(QObject):

    # ── Lifecycle ──────────────────────────────────────────────────────────
    # Named ``start`` / ``stop`` rather than ``connect`` / ``disconnect`` to
    # avoid the collision with ``QObject.connect`` / ``QObject.disconnect``
    # (the Qt signal/slot staticmethods). ``backend_connected`` /
    # ``backend_disconnected`` keep their names as signals — it's the method
    # names that would have confused mypy and readers.
    async def start(self) -> None: ...
        # Open the transport, subscribe to events, emit backend_connected.
        # Raises BackendUnavailable if the transport is missing, or if
        # it goes away before start() completes — nothing connected,
        # so that is not a BackendDisconnected.

    async def stop(self) -> None: ...

    @property
    def capabilities(self) -> Capabilities: ...

    # ── Queries ────────────────────────────────────────────────────────────
    async def list_windows(self) -> list[WindowInfo]: ...
    async def get_window(self, wid: WindowId) -> WindowInfo: ...
        # Raises UnknownWindow.
    async def get_active_window(self) -> WindowInfo | None: ...
        # The focused window the user can place, or None (focus on the
        # desktop, a panel, or nothing). Not abstract: the default raises
        # BackendUnsupported. Every shipped backend overrides it.

    async def list_outputs(self) -> list[OutputInfo]: ...

    async def current_desktop(self) -> DesktopIndex: ...
    async def desktop_count(self) -> int: ...

    # ── Commands ───────────────────────────────────────────────────────────
    async def set_geometry(
        self,
        wid: WindowId,
        geom: Geometry,
        monitor: OutputName | None = None,
        desktop: DesktopIndex | None = None,
    ) -> None: ...
        # Atomic-ish: the backend should apply all fields in one compositor call
        # if possible.  Raises BackendUnsupported if any field cannot be set.
        # ``geom`` is global (§Coordinate system). ``monitor`` names the output
        # the window belongs on and never offsets ``geom``.

    async def set_state(self, wid: WindowId, state: WindowState) -> None: ...

    async def close_window(self, wid: WindowId) -> None: ...
        # Requests the window close (WM_DELETE_WINDOW / xdg_toplevel close).
        # A request only: where the window advertises no close protocol,
        # raise BackendUnsupported rather than destroying it. Forcing the
        # close (XKillClient and friends) takes down every other window the
        # same client owns and offers no save prompt.
        # Not used in v1 features, but cheap to implement and useful for tooling.

    # ── Hotkeys (optional) ─────────────────────────────────────────────────
    async def register_hotkey(self, accel: str, callback_id: str) -> None: ...
    async def unregister_hotkey(self, callback_id: str) -> None: ...
    async def set_hotkeys(self, bindings: Mapping[str, tuple[str, str]]) -> dict[str, str]: ...
        # set_hotkeys makes {callback_id: (accel, description)} the whole set
        # and returns {callback_id: reason} for each binding it could not
        # make. The base class does it with register/unregister; the KWin
        # backend hands the whole set to its provider at once.
        # If capabilities.can_register_hotkeys is False the core registers
        # nothing; the Hotkeys page greys its rows (08-ui.md §Hotkeys).

    hotkey_fired = Signal(str)   # emits callback_id
```

### Hotkey accelerators

The `accel` argument to `register_hotkey` is a **QKeySequence Portable Text string** — e.g. `"Meta+Left"`, `"Ctrl+Alt+T"`, `"Ctrl+Shift+F11"`. Portable Text is what `QKeySequence.toString(QKeySequence.PortableText)` emits and what `QKeySequence.fromString` accepts.

Every backend reads it through one reader, `src/perch/backend/accel.py::parse_accel`, which uses `QKeySequence.fromString` itself, so a chord means the same on every transport. It accepts one chord of Ctrl, Alt, Shift and Meta plus one key, in any case and order; `Super` and `Win` mean Meta. It refuses an empty string, a bare modifier, a multi-key sequence and a keypad key. Each transport then renders the parsed chord in its own form: KGlobalAccel takes Qt's packed integer, and X11 takes an X keysym name (`Del` → `Delete`, `,` → `comma`).

The `org.freedesktop.portal.GlobalShortcuts` path wants the XDG Shortcuts spec form instead — uppercase modifier names (`LOGO` instead of `Meta`, `CTRL`, `ALT`, `SHIFT`) and xkbcommon keysym names (`CTRL+ALT+t`, `LOGO+Prior`). `Accel.xdg_trigger` in the same module renders it. GNOME takes Mutter's form (`<Control><Alt><Super>Left`), from `Accel.mutter_accelerator`. The `+` key, which Portable Text writes as a trailing `+` (`Ctrl++`), becomes the keysym `plus` (`CTRL+plus`). The accelerator stored in `config.toml` stays Portable Text, so swapping the transport does not rewrite the config, and the XDG form is never exposed to the core or the UI.

## Errors

```python
class BackendError(Exception): ...
class BackendUnavailable(BackendError): ...   # transport missing entirely
class BackendDisconnected(BackendError): ...  # connection lost after start()
class BackendUnsupported(BackendError): ...   # capability not present
class UnknownWindow(BackendError): ...
class UnknownOutput(BackendError): ...
```

All errors carry a short human-readable message in `args[0]`. Backends must not subclass further — the core's error handling works off the types above. A backend's own internal exception types are translated into one of these at its edge, never raised through it.

## Capability negotiation

Each backend fills in `capabilities` to record what it can do. Its design doc, or its `STATUS.md` for a stub, says why each bit is set.

Outside the backends, Perch reads one capability: with `can_register_hotkeys` false the core registers no hotkeys and the Hotkeys page greys its rows ([08-ui.md](08-ui.md) §Hotkeys). For everything else the core calls the method it needs and handles `BackendUnsupported` at that call. The action is logged at WARNING and skipped, except that a refused maximise falls back to the target monitor's work area ([02-state-format.md](02-state-format.md) §Apply actions).

## Identity helpers

Identity (see [02-state-format.md](02-state-format.md)) is computed by the *core*, not the backend. The backend only supplies raw attributes (`app_id`, `wm_class`, `title`, `role`, `pid`). This keeps identity rules central and consistent across backends.

## Coordinate system

- All geometries are in the compositor's **global logical coordinate space**, pre-scaling.
- A window's geometry is its **outer frame**: the whole window, title bar and borders included. Backends whose native API speaks in client areas convert both ways, so a snap preset's rectangle keeps the title bar inside the work area on every desktop.
- `Geometry` numbers are integers. Backends that receive fractional values (Wayland scale) round half-to-even.
- Output positions are likewise logical, not physical pixels.
- On X11, "logical" == physical (no per-output scaling in the protocol).

## Backend selection

`perch.backend.select()` walks a fixed probe order and returns the first
backend whose `is_available()` class-method reports `True`:

1. **KWin** — `$XDG_SESSION_TYPE` is `wayland` *and* `$XDG_CURRENT_DESKTOP` contains `KDE`.
2. **Mutter** — `$XDG_CURRENT_DESKTOP` contains `GNOME` and `$XDG_SESSION_TYPE` is `wayland` (or unset).
3. **Sway** — `$SWAYSOCK` is set and non-empty.
4. **Hyprland** — `$HYPRLAND_INSTANCE_SIGNATURE` is set and `hyprctl` is on `PATH`.
5. **X11** — `$DISPLAY` is set. This is the fallback for any X11 / XWayland session that didn't match a Wayland-native backend above.

If no probe matches, `select()` raises `BackendUnavailable`. The app then runs in UI-only mode: `MockBackend` takes the backend's place, no window is managed, and the tray says so ([08-ui.md](08-ui.md) §Icon states). A backend whose `start()` fails is replaced the same way.

The selection can be overridden:

- Programmatically: `perch.backend.select(override="kwin")`.
- Via environment: `PERCH_BACKEND=mock`, `PERCH_BACKEND=kwin`, etc.

`is_available()` is a cheap env-only probe. It must not do I/O — the compliance-suite parametriser and `select()` both call it during test collection / process start-up, and a D-Bus round-trip there would be both slow and surprising.

## Mock backend (for tests)

`perch.backend.mock.MockBackend` implements the full interface in memory:

- Starts with no windows or outputs; the test driver adds them.
- Emits events when the test driver pokes them.
- Records every command call for assertions.
- Declares full capabilities by default; tests can flip flags off to exercise degraded paths.

This is what lets the core and rules engine be tested without a live compositor — important in CI.

## What goes in a backend, what does not

**In the backend:**

- Compositor-specific protocol chatter (D-Bus method names, X11 atoms, wire formats).
- Any caching needed to serve `list_windows()` cheaply.
- Translating native events to the `WindowInfo`/`Geometry` types.

**Not in the backend:**

- Identity key construction (core).
- Rule evaluation (core).
- Deciding *whether* to apply a remembered geometry (core).
- User-facing notifications (UI).
- Reading `config.toml` (core).

If you find yourself reading the config file from a backend, something is wrong — back up and rethink.

## Phase 2 resolutions

The originally open questions were resolved during Phase 2 research:

- **`focus_window(wid)`**: deferred to v1.x. Not needed for M1…M9 features (layouts can set geometry without raising a specific window; the tray's "Windows" submenu raises via the compositor's default behaviour on click). A later need for an explicit raise primitive will add the method.
- **Pre-paint placement capability**: added as `can_preplace_windows` (see above). No backend sets it true since M9.f.15.
- **Output position normalisation**: geometries in `state.json` are stored as the compositor reports them (not normalised to primary-origin). The topology key in a profile captures the output positions verbatim, so cross-topology matching already handles the "plugged monitor in the other position" case without needing normalisation. Documented in [09-layouts-profiles.md](09-layouts-profiles.md).
