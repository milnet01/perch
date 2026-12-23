# 01 — Architecture

## Shape of the program

Perch is a single long-running user-session process with this internal layout:

```
                       ┌──────────────────────────────────────┐
                       │             Perch (one process)      │
                       │                                      │
  ┌────────┐  Qt sig   │  ┌────────┐   ┌──────────────────┐   │
  │ Tray   │◀──────────┤  │  UI    │   │  Config dialog   │   │
  │ icon   │──────────▶│  │ layer  │◀─▶│  (Qt Widgets)    │   │
  └────────┘  actions  │  └────┬───┘   └──────────────────┘   │
                       │       │                              │
                       │       ▼                              │
                       │  ┌──────────────────┐                │
                       │  │   Core service   │                │
                       │  │  (state +        │                │
                       │  │   rules engine + │                │
                       │  │   hotkeys)       │                │
                       │  └───────┬──────────┘                │
                       │          │ WindowBackend API         │
                       │          ▼                           │
                       │  ┌─────────────────────────────────┐ │
                       │  │      Active backend (one)       │ │
                       │  │  X11 / KWin / Mutter / Sway …   │ │
                       │  └──────────────┬──────────────────┘ │
                       └─────────────────┼────────────────────┘
                                         │ compositor-specific
                                         ▼ (X11 / D-Bus / IPC)
                                 ┌───────────────┐
                                 │  Compositor   │
                                 └───────────────┘
```

There is **one** process, **one** active backend, and **one** Qt event loop — and one Perch per user session. A second copy started while one is running does not start: it takes a kernel `flock` on `$XDG_RUNTIME_DIR/perch.lock` (falling back to the state directory), and when the lock is held it asks the running copy to open its settings window and exits. If that copy does not take the request, it says "Perch is already running", logs it and exits with status 1. The kernel drops the lock when its holder exits, is killed or crashes, so the next start always succeeds; the file left behind means nothing. Qt's `QLockFile` is not used: it judges a lock stale by whether the PID written in it is alive, and every Flatpak sandbox gives Perch the same PID. The guard is `src/perch/instance.py`. Two copies would otherwise both write `state.json` and both claim the KWin bus name. A Flatpak and a native install do not see each other's lock, so running both at once is not guarded.

## Why one process

- Tray icons are tied to a toolkit — with PySide6 that means a Qt event loop in the same process that shows the icon.
- Geometry restore must happen *fast* after a window appears (ideally before the user sees it in the wrong place). Going through extra IPC hops adds latency and failure modes.
- Perch's resource footprint is small; there is no CPU-bound work that justifies splitting.

The "tray frontend + core daemon" split is explicitly rejected for v1. If a future backend is so chatty that it must run in its own process (e.g. a GNOME Shell extension), the core talks to *it* over D-Bus — but the Perch process itself stays single.

## Layers

### UI layer

- `QSystemTrayIcon` for the tray presence.
- Qt Widgets for the config dialog.
- Pure-Qt, no direct compositor calls. The UI emits *intents* ("apply layout X", "add rule Y") which the core layer handles. An intent that raises is logged to `perch.log` with its traceback rather than lost on stderr.
- See [08-ui.md](08-ui.md) for the widget inventory.

### Core service

The compositor-agnostic middle of the program. It owns:

- **Configuration** — parsed from disk, edited via the UI, written back atomically. See [02-state-format.md](02-state-format.md).
- **State** — the current set of known-managed windows, last-seen geometries, active profile, active layout.
- **Rules engine** — evaluates rules on window events and emits geometry actions. See [07-rules-engine.md](07-rules-engine.md).
- **Hotkey dispatcher** — `src/perch/core/hotkeys.py` registers each snap's saved hotkey with the backend (`set_hotkeys`) at startup and after every settings save, and turns a press (`hotkey_fired`) into a snap of the focused window. See [08-ui.md](08-ui.md) §Hotkeys.
- **Event reducer** — consumes backend events (`window_opened`, `window_closed`, `geometry_changed`, `output_changed`), updates state, and decides what, if anything, to push back to the backend.

The core has no direct dependency on any compositor library. It only talks to a `WindowBackend` instance.

### Backend layer

Exactly one backend is active per session. The backend:

- Enumerates windows and outputs.
- Emits events for window-open, window-close, geometry-change, output-change.
- Accepts geometry-set and desktop-move commands.
- Advertises its capabilities (e.g. "I can set position," "I cannot enumerate windows across desktops").

The interface is defined in [03-backend-interface.md](03-backend-interface.md). Concrete backends are documented in 04–06.

## Process model

### Startup

1. Parse CLI args (`--version`, `--debug`, `--check-config`, `--settings`), then take the single-instance lock; a held lock ends startup here. The lock holder also listens on a local socket beside the lock (`perch.sock`), so starting Perch while it is up, with or without `--settings`, asks the running copy to open its settings window and exits 0. Run while Perch is not up, `--settings` starts Perch and opens the window once startup finishes. A request that reaches the running copy while it is still starting is held and opens the window once startup finishes. A copy that finds the lock held logs to stderr only, never to `perch.log`, so it cannot rotate the running copy's log.
2. Load config; if absent, create defaults.
3. Detect the session:
   - `$XDG_SESSION_TYPE` — `x11` vs `wayland`.
   - On Wayland, look for `$KDE_FULL_SESSION`, `$XDG_CURRENT_DESKTOP` to pick Plasma / GNOME / Sway / Hyprland.
4. Instantiate the matching backend. If none match, log an error and run in "UI-only" mode (settings can still be edited, but nothing is managed).
5. Connect backend signals to the core reducer.
6. Create the tray icon.
7. Enter the Qt event loop.

### Shutdown

- Normal quit (tray → Quit, or SIGTERM): write config and runtime state, disconnect the backend cleanly, exit 0.
- Session end (logout): the session manager sends SIGTERM; same path.
- Stopped while a startup dialog is open (the setup wizard or the GNOME extension dialog): the dialog closes and Perch exits before the backend starts. A wizard closed this way saves nothing, so it shows again next launch. Startup dialogs are awaited, never `exec()`-ed, so background work such as the Flatpak autostart request keeps running while they are open.
- Crash: state on disk is always last-known-good because all writes are atomic (temp file + rename). See [02-state-format.md](02-state-format.md).

### Autostart

Outside Flatpak, Perch writes an XDG autostart entry at `$XDG_CONFIG_HOME/autostart/io.github.milnet01.Perch.desktop`; under Flatpak it asks the Background portal instead. The UI has a "Start Perch at login" checkbox that toggles this. Details, including the AppImage's `Exec` line: [10-packaging.md § Autostart](10-packaging.md#autostart). Autostart itself is not a backend concern.

## Threading model

**Default: everything on the Qt main thread.**

- Qt requires all UI object access on the main thread.
- `sdbus-python` is async-based (`asyncio`), binding explicitly to the running loop. Perch runs a `qasync`-integrated event loop so a single loop drives both Qt and asyncio.
- X11 event handling is blocking-socket-style; it runs on the main thread via a `QSocketNotifier` on the X11 connection fd.

**Exceptions (off the main thread):**

- Long-running file I/O for export/import: offloaded to a `QThread` worker so the UI doesn't freeze.
- Network operations (none in v1): reserved for future optional features (e.g. syncing rules).

Anything a backend does in its own thread must marshal events back to the main thread before they reach the core (signals/slots handle this automatically with `Qt::QueuedConnection`).

## Event flow example: "Firefox opens"

1. Compositor creates a new top-level window.
2. Backend sees the event (X11: `MapNotify`; KWin: `windowAdded` signal over D-Bus; Mutter: extension event).
3. Backend constructs a `WindowInfo` and emits `window_opened`.
4. Core reducer:
   a. Looks up the window's **identity** (`WM_CLASS=Firefox`, title pattern, etc.).
   b. Consults the rules engine — is there a rule whose match targets this identity under the current profile?
   c. If yes, computes the target geometry and calls `backend.set_geometry(window_id, target)`.
   d. If no rule matches, falls back to the last-seen remembered geometry for this identity (if persistence is enabled for it).
   e. If there is nothing remembered and no rule, does nothing.
5. Backend translates the set-geometry call into the compositor's native API.
6. Core records the applied geometry as the current best-known value.

The whole path is designed to complete well under 100 ms after the window appears, so the user does not see the window pop up in the wrong place.

## Failure modes the architecture must tolerate

| Failure | Behaviour |
|---|---|
| Backend crashes / connection dies | Core enters "degraded" state; tray icon shows a warning; UI remains usable. User can restart the backend from the menu. |
| Config file corrupted at startup | Load the previous good config (`config.toml.bak`); log a warning; surface a notification. Never overwrite a corrupted file until a known-good config is loaded. When the backup does not load either, run on built-in defaults held in memory and open Settings with the error ([08-ui.md](08-ui.md) §Validation and error surfacing). |
| Compositor refuses a geometry set | Log and move on. Do not retry in a tight loop — a loop here would spam the compositor and could pin windows the user is trying to drag. |
| Monitor topology changes mid-action | Abort the in-flight apply pass; re-evaluate profile match; re-apply under the new profile, to the end. Passes never overlap: a reapply or layout activation waits for the one in progress. |
| Window matches multiple rules | Resolved by rule priority (explicit order in config). See [07-rules-engine.md](07-rules-engine.md). |

## Dependencies, fixed

| Concern | Library | Pin | Why |
|---|---|---|---|
| Toolkit / tray / UI | PySide6 (Qt) | `>=6.8,<7` | Primary desktop is KDE; Qt renders natively there and acceptably elsewhere |
| Async glue | `qasync` | `>=0.28,<1` | Integrates Qt + asyncio on one thread; 0.28+ supports the `asyncio.run(..., loop_factory=QEventLoop)` pattern |
| D-Bus | `sdbus-python` | `>=0.14.2,<1` | Active upstream, C-backed (libsystemd), clean async, attaches to the running loop automatically |
| X11 | `python-xlib` + in-tree EWMH helper | `>=0.33` | `python-ewmh` is unmaintained since 2017 and missing from Fedora/openSUSE; a ~200-line helper against `python-xlib` covers what Perch needs |
| TOML (read) | stdlib `tomllib` | — | Stdlib since 3.11; fast, strict |
| TOML (write, comment-preserving) | `tomlkit` | `>=0.13,<1` | User-edited `config.toml` must preserve comments across Perch's own edits |
| Packaging | `hatchling` build backend | — | Standard, PEP 517 |

**Python floor: `>=3.12`.** Every distro shipping as default in April 2026 has 3.12+ (Debian 13 / Ubuntu 24.04 LTS / Fedora 43 / openSUSE Tumbleweed / Arch); 3.11's EOL is Oct 2027 but all 2026 default installs are already past it. 3.12 buys `PEP 695` generics (useful for the backend interface), better tracebacks, and lets us rely on stdlib `tomllib` without conditionals.

Everything else is in the Python stdlib.

**Explicitly NOT on the list:**

- **`QtAsyncio`** (PySide6 6.6+'s official asyncio integration) — still technical preview, lacks `asyncSlot`, incomplete. Perch stays on `qasync` for v1.
- **`xcffib`** — lower-latency XCB bindings, but ergonomically raw for an EWMH workload. Revisit only if `python-xlib` upstream breaks.
- **`dbus-next`**, **`python-ewmh`** — original Phase-1 picks, retired in Phase 2; see `docs/11-roadmap.md`.

## Event loop bootstrap

**Canonical pattern (2026, verified against qasync 0.28 during M1):**

```python
# perch/__main__.py  (sketch)
import asyncio, sys
from PySide6.QtWidgets import QApplication
from qasync import QEventLoop

async def main() -> int:
    app = QApplication.instance()                # constructed by cli() below

    close_event = asyncio.Event()
    app.aboutToQuit.connect(close_event.set)     # critical teardown handshake

    backend = await make_backend()               # async work happens in main()
    tray = PerchTray(backend); tray.show()
    await close_event.wait()

    await backend.stop()                         # release bus name, unload script
    return 0

def cli() -> int:
    # qasync >=0.28 requires QApplication to exist *before* QEventLoop is
    # instantiated: the factory asserts on QApplication.instance() inside
    # asyncio.run. Construct it here, in the sync CLI wrapper.
    app = QApplication.instance() or QApplication(sys.argv)
    _ = app                                      # keep the C++ object alive
    return asyncio.run(main(), loop_factory=QEventLoop)

if __name__ == "__main__":
    sys.exit(cli())
```

Key constraints:

- `QApplication` is constructed **in the sync wrapper**, not inside `main()`. qasync 0.28's `QEventLoop.__init__` asserts `QApplication.instance() is not None` and runs *before* the coroutine does, so a `QApplication` constructed inside `main()` is too late. The `loop_factory=QEventLoop` form (3.11+) has replaced the older `with loop: loop.run_forever()` incantation.
- `app.aboutToQuit → asyncio.Event` is the handshake that keeps the qasync loop alive long enough for the last teardown coroutines to run. Without it, `loop.close()` happens while Perch is still awaiting bus-name release and spams teardown warnings.
- A Qt signal wired straight to an async handler uses `qasync.asyncSlot(...)`. A sync slot or callback that starts a coroutine itself uses `spawn` in `src/perch/tasks.py`, which keeps the task alive and logs what it raises. Neither uses `asyncio.ensure_future`, which loses exception propagation.
- sdbus-python attaches to whatever loop is running at its first `await`; no explicit `set_event_loop` glue is needed. `main()` opens the session bus and makes it sdbus's default (`open_session_bus` in `src/perch/backend/session_bus.py`) before anything calls it: inside a Flatpak sdbus does not find it by itself. A backend's `start()` then replaces that connection with its own, so a portal request keeps to the connection it began on.

Teardown order (implemented in `main()`'s `finally` block, [`src/perch/app.py`](../src/perch/app.py)):

1. Flip the shutdown flag (UI stops dispatching intents). The flag is `main()`'s close event, set by Quit, SIGINT/SIGTERM or `aboutToQuit`; once it is set the tray's intent slot drops every intent.
2. Cancel named background tasks; `await asyncio.gather(..., return_exceptions=True)`.
3. `await reducer.stop()` — flushes `state.json`.
4. `await backend.stop()` — unloads the KWin script and releases the D-Bus service name.
5. Cancel every task still running and await them (`_cancel_remaining_tasks`).
6. `QApplication.quit()` → triggers `aboutToQuit` → sets the close event → `main()` returns.

Steps 3 and 4 are independently guarded: a `state.json` flush that raises on a
full or read-only `$XDG_STATE_HOME` must not leave the KWin script loaded and
the bus name held.

Step 5 exists because of how qasync stops. After `main()` returns, qasync
processes Qt events once more with the loop already marked stopped. Python 3.14
refuses to resume a task there ("is not the running loop") and the wakeup is
lost. `asyncio.run` then waits on that task forever: the hang behind PERC-0099,
fixed in PERC-0100. A window event whose D-Bus reply lands during shutdown is
enough to trigger it, so no task may outlive step 5.

When teardown begins, `main()` calls its `on_shutdown` hook, and `cli()` uses it
to arm an exit watchdog (`arm_exit_watchdog` in
[`src/perch/__main__.py`](../src/perch/__main__.py)). If the process has not
exited `SHUTDOWN_GRACE_S` seconds later, the watchdog logs a warning and ends it.
It stays as a backstop for any hang step 5 does not cover. A clean shutdown
cancels the watchdog.

## Dependencies, deferred

These are *not* in v1 but the architecture is designed so they can be added without core changes:

- A CLI (`perch apply coding-layout`) — just another UI frontend talking to the same core.
- A D-Bus service interface (`org.milnet01.Perch`) — lets scripts and other desktop components trigger actions. Would live in the UI layer as a second frontend.
- A headless daemon mode — skip the tray icon, still run the core + backend. Useful for minimal tiling WMs.

## Things explicitly out of scope here

- The *content* of the config file lives in [02-state-format.md](02-state-format.md).
- The *shape* of the backend interface lives in [03-backend-interface.md](03-backend-interface.md).
- Specific UI widgets live in [08-ui.md](08-ui.md).

This doc is only about "what are the pieces, and how do they fit."
