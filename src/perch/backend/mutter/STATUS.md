# Mutter / GNOME Shell backend — status

**Stub.** Implements `WindowBackend` against a bundled GNOME Shell
extension that exports `io.github.milnet01.Perch.Mutter1` on the session
bus. Authoritative design: `docs/06-backend-stubs.md` §Mutter / GNOME Shell.

## Capabilities (as of v1)

| Capability | Value | Notes |
|---|---|---|
| `can_set_position` | True | `Meta.Window.move_resize_frame(true, x, y, w, h)` via extension. |
| `can_set_size` | True | Same call; width/height in the same message. |
| `can_set_monitor` | True | `Meta.Window.move_to_monitor(index)`. |
| `can_set_desktop` | True | `Meta.Window.change_workspace(ws)`. |
| `can_set_state` | True | `maximize` / `unmaximize` / `minimize` / `make_fullscreen`. |
| `can_enumerate_windows` | True | `global.display.list_all_windows()`. |
| `can_observe_geometry` | **False** | The extension emits no window signals yet (`Meta.Display` hooks are the planned route), and nothing polls. So restore-on-open does not run on GNOME. |
| `can_observe_outputs` | **False** | `Meta.MonitorManager` change signals are not wired yet. |
| `can_register_hotkeys` | **False** | `Main.wm.addKeybinding(...)` needs a gschema the extension does not ship. |
| `can_preplace_windows` | **False** | `window-created` fires before Mutter is ready to honour geometry writes; extension must idle-add the call, producing a visible snap. |

## Architecture

Two halves shipped from the same Python package:

- **Python** (`backend.py`) — opens the session bus, proxies
  `io.github.milnet01.Perch.Mutter1`, translates replies.
- **GJS** (`extension/`) — `metadata.json` + `extension.js`. Runs inside
  `gnome-shell`. Performs all `Meta.Window` work.

## Minimum GNOME version

**GNOME 48.** Raised from 45 during Phase 2 research:

- Fedora 43 (Oct 2025) ships GNOME 49.
- Debian 13 "Trixie" (Aug 2025) ships GNOME 48 — the trailing distro.
- Ubuntu 25.10 ships GNOME 49; 26.04 LTS (Apr 2026) expected on GNOME 50.

`extension/metadata.json` lists `shell-version: ["48", "49", "50", "51"]`.
Where GNOME 49 changed the API (maximise calls, the monitor manager,
per-monitor scale), `extension.js` branches on `Config.PACKAGE_VERSION`.
Unsupported versions must register a separate git branch (see below).

## Two-step install

**Flatpak Perch cannot install the extension.** There is no portal for
shell-extension installation, and a Flatpak can't write into
`~/.local/share/gnome-shell/extensions/` in a way GNOME will trust.

Three user paths (order of preference):

1. **Distro package** — openSUSE OBS / AUR ship the
   extension alongside Perch.
2. **Extension Manager** — `com.mattjakeman.ExtensionManager` from
   Flathub can write to `~/.local/share/gnome-shell/extensions/`.
3. **Dev path** — `python3 scripts/install-gnome-extension.py` copies
   `extension/` into `$XDG_DATA_HOME/gnome-shell/extensions/perch@milnet01.github.io/`
   and prints the two steps it leaves to you:
   `gnome-extensions enable perch@milnet01.github.io`, then log out and
   back in. `--force` replaces an existing install.

Until the extension is enabled, `MutterBackend.start()` raises
`ExtensionMissing` (a `BackendUnavailable`), and the tray shows its
awaiting-extension state (docs/08 §Icon states).

## Extension lifecycle across GNOME versions

Upstream GNOME extension APIs break every major release:

- GNOME 45 forced an ESM migration; every pre-45 extension broke.
- 46, 47, 48 each have a porting guide on gjs.guide.
- Well-known extensions (Dash to Dock, Just Perfection, Pop Shell)
  maintain *per-GNOME-version git branches* plus runtime
  `Config.PACKAGE_VERSION` checks.

**Practical consequence:** expect to maintain ~3 parallel source
branches of `extension/` at any given time. This STATUS.md lists the
tested GNOME versions + the branch mapping when the first maintainer
takes it on.

## Schema

Registering hotkeys via `Main.wm.addKeybinding` requires a gschema.
The landing scaffold in `extension.js` calls `getSettings()` but the
schema file — normally `org.gnome.shell.extensions.perch.gschema.xml`
compiled to `gschemas.compiled` — is **not** shipped yet. Registering
a hotkey therefore fails with
`{"ok": false, "error": "unsupported", ...}` until that schema lands in
a follow-up PR or is provided by the per-GNOME packaging.

## What works (in the scaffold)

- D-Bus shape: `metadata.json` + `extension.js` export the
  `Mutter1` interface documented in `backend.py`.
- Window enumeration + describe shape matches the decoders in
  `backend.py`.
- Geometry writes with the unmaximize-then-move dance. A workspace or
  monitor that does not exist fails the request before anything moves.
- State transitions (normal / maximized / minimized / fullscreen).
- Monitors are named by connector (`DP-1`), as on the other backends.
- Callers: only the owner of `io.github.milnet01.Perch` (Perch, which
  claims it on start) may call anything but `ping`.
- Losing the extension while Perch runs reports the backend
  disconnected.

## What does not work (by design / by deferral)

- **Live event observation.** Extension-side hooks into
  `workspace.window_added` / `geometry-changed` are not wired, and the
  Python side does not poll either, so the capabilities say False.
  Tracked in ROADMAP.md.
- **Pre-paint placement.** See docs/06 — Mutter's `window-created`
  signal fires before the window is ready to honour geometry writes.
- **Hotkeys.** Schema blocking — see above.

## Tested GNOME versions

**GNOME Shell 51**, headless, by `pytest -m gnome`
(`tests/backend/mutter/test_live_gnome.py`). 48–50 are claimed from the
porting guides, not run.

## Contributing

See `CONTRIBUTING.md` §Contributing a backend. This stub has the
highest ongoing maintenance cost of the three M6 stubs — GNOME API
churn across releases is the primary reason.
