# Sway / wlroots backend — status

**Stub.** Implements `WindowBackend` honestly but with narrower capabilities
than the X11 / KWin backends. Authoritative design: `docs/06-backend-stubs.md`
§Sway.

## Capabilities (as of v1)

| Capability | Value | Notes |
|---|---|---|
| `can_set_position` | **False** | Sway is tiling-first; position writes are only meaningful on floating windows. |
| `can_set_size` | True | `resize set <W>px <H>px` via i3-IPC `[con_id=N]`. |
| `can_set_monitor` | True | `move container to output <NAME>`. |
| `can_set_desktop` | True | `move container to workspace number <N+1>`. |
| `can_set_state` | True | `MINIMIZED` → `move scratchpad`; `FULLSCREEN` → `fullscreen enable`; `NORMAL` → `fullscreen disable`. `MAXIMIZED` raises `BackendUnsupported` (rules engine substitutes work-area geometry). |
| `can_enumerate_windows` | True | `get_tree()`, every view tiled or floating (`descendants()`; i3ipc's `leaves()` drops floating ones). |
| `can_observe_geometry` | **False** | Planned: i3-IPC `window` event stream. `start()` does not subscribe yet, so restore-on-open does not run on Sway. |
| `can_observe_outputs` | **False** | Planned: i3-IPC `output` event stream; not subscribed yet. |
| `can_register_hotkeys` | **False** | Sway owns hotkeys via its config; no runtime grab API. |
| `can_preplace_windows` | False | No pre-paint placement hook in the protocol. |

## What works

- Enumeration (`list_windows`, `list_outputs`, `current_desktop`, `desktop_count`).
- Commands (`set_geometry`, `set_state`, `close_window`) against `[con_id=N]`,
  `;`-separated so each keeps its criteria.
- Geometry is the outer edge, title bar included, so a restore puts a
  window back where it was read.
- Lifecycle: `start()` opens the async i3-IPC connection; `stop()` closes
  both of its sockets. Sway exiting is reported as a disconnect at the next
  call.

## What does not work (by design)

- **Pre-paint placement.** Windows appear at Sway's default position, then
  move to the target geometry when Perch's rule fires. No protocol hook
  exposes a pre-paint callback.
- **Hotkeys.** Users wanting Perch hotkeys on Sway bind keys to
  `swaymsg exec perch ...` (or a future `perch-cli` invocation) in their
  Sway config. `register_hotkey` raises `BackendUnsupported`.
- **Position writes on tiled windows.** Sway refuses `move position` on
  a tiled window, so `set_geometry` sends a tiled window only its workspace
  and output moves. Perch is most useful on Sway for floating windows
  (pop-outs, scratchpads, video-call windows), workspace-assignment rules
  (e.g. "Signal always on workspace 9"), and snap-preset-style resize.

## Known skews

- **i3ipc Python binding:** pinned to `>= 2.2.1, < 3`. Ships as the
  `perch[sway]` optional extra; `SwayBackend.is_available()` returns True
  only when `$SWAYSOCK` is set. `start()` raises `BackendUnavailable` if
  the binding is not installed.
- **Workspace numbering:** desktop *N* is workspace number *N+1*, for
  windows, `current_desktop` and `desktop_count` (the highest number).
  Sway allows named-only workspaces (no `num`); we report those as
  desktop index 0.
- **Output `refresh_mhz`:** `current_mode.refresh`, which Sway reports
  in mHz.

## Tested Sway versions

**Sway 1.12** with i3ipc 2.2.1, headless, by `pytest -m sway`
(`tests/backend/sway/test_live_sway.py`).

## Contributing

See `CONTRIBUTING.md` §Contributing a backend. The compliance suite
(`tests/backend/test_compliance.py`) is the acceptance bar.
