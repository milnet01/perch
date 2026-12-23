<!-- ants-spec-format: 1 -->
# PERC-0092 — Make Perch fully work on GNOME Wayland

**Status:** accepted (2026-12-23).
**Kind:** feature.
**Source:** ROADMAP PERC-0092 (user-decision-2026-10-02, confirmed 2026-12-23).

**Pairs with:** PERC-0073 (its GNOME half is built here; its Sway half stays there), PERC-0019 (publishing the extension).

Layman: Perch will put windows back, follow your monitors and answer your shortcuts on GNOME, and it will offer to set itself up with one click.

## 1. Goal

On GNOME 48 to 51 on Wayland, a window that opens goes back where it belongs, a move is remembered, plugging in a monitor re-places windows, snap shortcuts work, and Perch offers to install its own GNOME Shell extension. Today only a move Perch is asked to make works, and only after the user installs the extension by hand.

## 2. Problem

Facts marked *probed* were measured on 2026-12-23 on a headless GNOME Shell 51 with a throwaway extension.

1. **Perch hears nothing.** `extension.js` sends no window or monitor events, so `_CAPABILITIES` in `src/perch/backend/mutter/backend.py` sets `can_observe_geometry` and `can_observe_outputs` to False, and restore-on-open never runs.
2. **No shortcuts.** `_registerHotkey` uses `Main.wm.addKeybinding`, which needs a settings schema that is not shipped.
3. **Snap by hand fails.** `MutterBackend` does not override `get_active_window`, so the base class raises `BackendUnsupported`.
4. **Locking the screen ends the connection for good.** GNOME disables a `user`-mode extension while the screen is locked (*probed*). `MutterBackend._call` then marks itself disconnected, and nothing connects again.
5. **Starting too early is final.** `start()` asks once. If Perch autostarts before the extension loads, it stays in UI-only mode until restarted.
6. **Installing is manual** (`docs/06-backend-stubs.md` §Extension delivery and two-step install).

## 3. Scope decisions (agreed with the user)

- GNOME comes before the other roadmap items — the user, 2026-10-02 and again 2026-12-23.
- Perch installs the extension itself, on a click, rather than waiting for extensions.gnome.org — the user, 2026-12-23.
- Turn on from the tray may ask the user to restart Perch (§4.7) — the user, 2026-12-23.
- Perch reconnects after the screen is unlocked instead of asking to run on the lock screen — Claude. Nothing needs placing while locked, and a lock-screen extension draws extra scrutiny at extensions.gnome.org.

## 4. Design

### 4.1 Events: the extension calls Perch

Perch exports a second object on the connection that owns `io.github.milnet01.Perch`, as the KWin backend does (`PerchKWin1` in `src/perch/backend/kwin/service.py`). New file `src/perch/backend/mutter/service.py`:

```
object     /MutterEvents
interface  io.github.milnet01.Perch.MutterEvents1
  WindowAdded(s window)      full window JSON
  WindowChanged(s window)    full window JSON
  WindowRemoved(s wid)
  OutputsChanged()
  HotkeyFired(s callback_id)
  Leaving(b locked)          sent from disable(), before the bus name goes
```

The extension calls these on the unique name in `_perchOwner`, with no reply expected. They are method calls, not signals, because window titles must not be broadcast on the session bus. Each method drops a call whose sender is not the current owner of `io.github.milnet01.Perch.Mutter`.

The `HotkeyFired` signal in `INTERFACE_XML` is removed. `Mutter1` gains:

```
subscribe()      -> s   {"ok": true}; starts tracking and events
active_window()  -> s   window JSON, or "null"
```

`ping` returns the protocol version, now `"2"`. The extension tracks windows only between `subscribe` and Perch's name leaving the bus.

### 4.2 Which windows, and when

The extension keeps one record per window that is not override-redirect.

- **Announce** (`WindowAdded`) once the frame has a width above 0 and a `wm_class` is set. After 1000 ms with a size but no `wm_class`, announce anyway. *Probed:* at `window-created` both are empty; `wm-class` follows within a few ms and the size with the first `size-changed`. A window that opens on another workspace never emits `shown`, so `shown` is not the trigger.
- **Change** (`WindowChanged`), coalesced until the window has been quiet for 50 ms, as in the KWin script: `position-changed`, `size-changed`, `workspace-changed`, and `notify::` of `title`, `wm-class`, `minimized`, `maximized-horizontally`, `maximized-vertically`, `fullscreen`. `workspace-removed` and `workspaces-reordered` on `global.workspace_manager` count as a change to every announced window. *Probed:* removing an earlier workspace renumbers a window's workspace without a `workspace-changed`.
- **Remove** on `unmanaging`, which drops the record and its timers. *Probed:* `workspace-changed` fires between `unmanaging` and `unmanaged`. A window never announced sends no `WindowRemoved`.
- **On `subscribe`**, windows that already have a size are recorded as announced and send nothing. `list_windows` returns announced windows only.

The window JSON gains `parent` (the `get_transient_for()` id, or null) and `resizable`, false when the width or the height is fixed, as on KWin. A side is fixed when `get_min_size()` and `get_max_size()` both return true and the minimum is not below the maximum. *Probed:* this holds while maximised and in fullscreen. GNOME 48 and 49 lack those two calls; there `resizable` is the `resizeable` property, or true in fullscreen, so a window with one fixed side counts as resizable. *Probed:* `resizeable` stays true with one fixed side and turns false for every fullscreen window.

`OutputsChanged` is sent on `Main.layoutManager`'s `monitors-changed` and on `global.display`'s `workareas-changed`.

### 4.3 `MutterBackend`

- Window events update the known windows and emit the signals of `docs/03-backend-interface.md`: `window_opened` then `geometry_changed` for a new window; for a change, `window_changed` if any field besides geometry, monitor or desktop differs, then `geometry_changed` if one of those three does.
- `OutputsChanged` re-queries the outputs, one query at a time, and emits the differences. Window events naming an output not yet announced wait for that query.
- `get_active_window` calls `active_window`. *Probed:* `focus_window` still names the window while a Shell menu is open, which is how the tray menu appears on GNOME.
- `_CAPABILITIES` sets `can_observe_geometry`, `can_observe_outputs` and `can_register_hotkeys` to True.

### 4.4 Connecting, losing and regaining the extension

`_attach()` runs in `start()`, and after a successful `start()` whenever `io.github.milnet01.Perch.Mutter` gains an owner: `ping`, `subscribe`, `list_outputs`, `list_windows`, then bind the wanted hotkeys.

- **At start** the listed windows are remembered without a signal; `Reducer.start` evaluates them itself. If the name has no owner but the extension is installed and enabled, `start()` waits up to 15 s for it.
- **On regaining** it, the lists are compared with what was known, outputs first. Each output difference is emitted. For windows, a new id is opened, a missing id is closed, a difference is a change. Window ids survive a lock (*probed*). An unchanged window emits nothing.
- **On losing** it, calls raise `BackendDisconnected`. `backend_disconnected` is emitted unless `Leaving(true)` came first. `backend_connected` is emitted on regaining only if `backend_disconnected` was. `_call` no longer drops the connection itself; the name watch decides.
- `locked` is `Main.sessionMode.isLocked` inside `disable()` (*probed*: true for a lock).

### 4.5 Shortcuts

`_registerHotkey` uses `global.display.grab_accelerator(accel, Meta.KeyBindingFlags.NONE)`, then `Main.wm.allowKeybinding(Meta.external_binding_name_for_action(id), Shell.ActionMode.NORMAL)`, and answers `accelerator-activated` with `HotkeyFired`. No schema is needed; `settings-schema` leaves `metadata.json`. The id is 0 when GNOME or another program holds the key, or the key is unknown; the reply is then `unsupported` with that reason, which reaches the user through `SnapHotkeys.sync`. *Probed:* a grabbed key fires, and `<Super>Left` is refused.

`Accel` in `src/perch/backend/accel.py` gains `mutter_accelerator()`: `Meta+Ctrl+Alt+Left` becomes `<Control><Alt><Super>Left`, with `keysym_name()` for the key. Unsubscribing or `disable()` ungrabs every key.

### 4.6 Workspaces that no longer exist

GNOME adds and removes workspaces by default (`Meta.prefs_get_dynamic_workspaces()`), so a saved workspace is often gone. With that setting on, `_setGeometry` uses the last workspace when `desktop` is past the end. With it off, `unknown_desktop` stands: Perch logs it and leaves that window alone. A `desktop` of -1 puts the window on every workspace.

### 4.7 Installing and switching on

New file `src/perch/backend/mutter/install.py`:

```python
class ExtensionStatus(Enum):
    READY = auto()              # enabled; loading or loaded
    NOT_INSTALLED = auto()
    DISABLED = auto()           # GNOME knows it, the user has it off; EXTENSIONS_OFF comes first
    NEEDS_LOGIN = auto()        # files present but unknown to GNOME, or another protocol is running
    EXTENSIONS_OFF = auto()     # UserExtensionsEnabled is false
    UNSUPPORTED_GNOME = auto()  # GNOME reports it out of date
    FAILED = auto()             # GNOME reports an error loading it

async def extension_status() -> ExtensionStatus: ...
async def prepare_extension() -> ExtensionStatus: ...  # "Next start" and "Update" below
def install_extension() -> None: ...            # copies the files
async def enable_extension() -> bool: ...
```

The status comes from `org.gnome.Shell.Extensions` on the session bus (`GetExtensionInfo`, `UserExtensionsEnabled`), from `ping` when the extension's name has an owner, and, when GNOME does not know the extension, from the folder. The folder counts as installed only when it holds `metadata.json`: the Flatpak permission below creates it empty (*probed*). `ExtensionMissing` gains a `status` attribute.

- **Folder:** `<host data home>/gnome-shell/extensions/perch@milnet01.github.io/`, from `host_data_home` in `src/perch/paths.py`. Files are written in place, `metadata.json` last, because in the Flatpak the folder is a mount and cannot be renamed. A symlink there is refused.
- **Install, on a click:** copy the files and write the marker `gnome-extension-pending` in Perch's state folder. GNOME finds new files only at login (*probed*: `EnableExtension` answers false until then), so the dialog asks the user to log out and in.
- **Order at start:** when the chosen backend is `MutterBackend`, `main()` in `src/perch/app.py` calls `prepare_extension()` before `_run_startup_dialogs`. The wizard and the dialog use the status it returns.
- **Next start:** with the marker present and the status `DISABLED`, call `EnableExtension` and delete the marker. *Probed:* the extension then loads without another login. With the status `READY`, only delete the marker.
- **`DISABLED` with no marker** is the user's own choice: Perch offers "Turn on" and does nothing by itself.
- **Update:** if the installed `metadata.json` `version` is below the bundled one, the files are replaced at start, and an extension that still speaks this protocol stays `READY`. This change raises the bundled `version` to 2; every later change to the extension's files raises it again. If the running extension answers another protocol, the status is `NEEDS_LOGIN`. `UNSUPPORTED_GNOME` and `FAILED` become `NEEDS_LOGIN` while the `version` GNOME reports is below the one in the folder: GNOME keeps the old metadata until the next login (*probed*).

The offer is one dialog, `src/perch/ui/gnome_extension.py`, with text per status and one action: Install for `NOT_INSTALLED`, Turn on for `DISABLED`, each beside Not now; only OK for the rest. Perch never sets `UserExtensionsEnabled`, which would switch on every extension the user has. It opens from the wizard's compositor row, from a tray entry shown while `awaiting_extension`, and once per launch from `_run_startup_dialogs` when the wizard is not shown, since without a tray host there is no menu. The wizard and the startup dialog close before `start()` runs, so Turn on there works at once. By the time the tray entry shows, `_start_backend` has replaced the backend with `MockBackend`, so after Turn on from the tray the dialog asks the user to quit Perch and start it again.

`packaging/flathub/io.github.milnet01.Perch.yml` gains:

```
--talk-name=org.gnome.Shell.Extensions
--filesystem=xdg-data/gnome-shell/extensions/perch@milnet01.github.io:create
```

## 5. Invariants

- **INV-1** — The extension sends window data only to the connection that owns `io.github.milnet01.Perch`, and refuses `subscribe` and `active_window` to any other caller.
  *Test:* `tests/backend/mutter/test_live_gnome.py`: a second connection calls both and listens for signals while a window opens.
  *Breaks when:* an event is emitted as a signal, or a new method skips `_guarded`.

- **INV-2** — `MutterEvents1` ignores a call from any connection but the owner of `io.github.milnet01.Perch.Mutter`.
  *Test:* `tests/backend/mutter/test_live_gnome.py`: a stranger sends `WindowAdded`; no `window_opened` follows.
  *Breaks when:* the sender check is missing.

- **INV-3** — A window that opens gives exactly one `window_opened`, before any `geometry_changed` for it, with its app id and a non-zero size.
  *Test:* `tests/backend/mutter/test_live_gnome.py`, on the current workspace and on another one.
  *Breaks when:* the event is sent at `window-created`, or waits for `shown`.

- **INV-4** — No event for a window follows its `window_closed`.
  *Test:* `tests/backend/mutter/test_live_gnome.py`: move a window and close it within 50 ms.
  *Breaks when:* a pending timer outlives `unmanaging`.

- **INV-5** — A window closed and reopened returns to where the user left it.
  *Test:* `tests/backend/mutter/test_live_gnome.py`, with a real `Reducer` and `StateStore`.
  *Breaks when:* moves are not reported, or the restore runs before the window has a size.

- **INV-6** — After a lock and unlock, moves are heard and shortcuts fire; neither `backend_disconnected` nor a second `window_opened` was emitted for a window that stayed open.
  *Test:* `tests/backend/mutter/test_live_gnome.py`, switching the session mode to `unlock-dialog` and back.
  *Breaks when:* `_attach` does not run again, or re-announces every listed window.

- **INV-7** — A shortcut GNOME already uses is returned by `set_hotkeys` with a reason, and the other shortcuts are still bound.
  *Test:* `tests/backend/mutter/test_live_gnome.py` with `Meta+Left` and `Meta+Ctrl+Alt+Left`.
  *Breaks when:* a 0 from `grab_accelerator` is taken as success.

- **INV-8** — Perch neither installs nor enables the extension without a click on its dialog, and never enables one the user switched off. Updating an installed copy (§4.7) is not installing.
  *Test:* `tests/backend/mutter/test_extension_install.py`: `prepare_extension()` with each status, no marker and no older copy; no file is written and `EnableExtension` is not called. A marker met with `READY` is gone afterwards.
  *Breaks when:* `prepare_extension()` enables on `DISABLED` without checking the marker.

- **INV-9** — Installing writes only inside the extension's own folder and Perch's state folder, and refuses a symlink.
  *Test:* `tests/backend/mutter/test_extension_install.py`.
  *Breaks when:* a staging folder is made beside the target, or a link is followed.

- **INV-10** — With dynamic workspaces, placing a window on a workspace past the end puts it on the last one, at the requested geometry.
  *Test:* `tests/backend/mutter/test_live_gnome.py`.
  *Breaks when:* `unknown_desktop` is returned, which today drops the whole placement.

- **INV-11** — Plugging in a monitor emits `output_added` before any window event naming it, and windows ruled to that monitor move there.
  *Test:* `tests/backend/mutter/test_live_gnome.py`, two virtual monitors and `gdctl`.
  *Breaks when:* a window event overtakes the output query.

- **INV-12** — An enabled extension that appears within 15 s of `start()` is used.
  *Test:* `tests/backend/mutter/test_mutter_backend.py`, with the name appearing late.
  *Breaks when:* `start()` pings once and gives up.

- **INV-13** — A dialog reports its parent. A window with a fixed width or height reports `resizable` False (GNOME 50 and later), and a freely sized one True, in fullscreen too.
  *Test:* `tests/backend/mutter/test_live_gnome.py`.
  *Breaks when:* the fields are missing and `_decode_window` uses the defaults, so the core treats a dialog as a main window.

- **INV-14** — A running extension with another protocol version gives `NEEDS_LOGIN`, not a connection.
  *Test:* `tests/backend/mutter/test_mutter_backend.py`.
  *Breaks when:* the `ping` reply is only logged.

## 6. Failure modes

- **The extension never loads:** `start()` raises `ExtensionMissing` with the status; Perch runs without window management and the tray shows its awaiting-extension state.
- **GNOME is newer than `metadata.json` lists:** `UNSUPPORTED_GNOME`; the dialog says this Perch does not support that GNOME yet.
- **`org.gnome.Shell.Extensions` does not answer:** the status is `READY` if `ping` answers this protocol; otherwise it comes from the folder, `NOT_INSTALLED` or `NEEDS_LOGIN`.
- **The folder cannot be written:** the dialog shows the error and the folder; no marker is written.
- **An event call to Perch fails:** the extension ignores it. When Perch's name leaves the bus it stops tracking and ungrabs every key.
- **A malformed event:** dropped and logged without its content (`perch.logging_privacy`).
- **Perch and GNOME disagree on the final size,** as with a terminal that rounds to whole characters: the next `geometry_changed` records the size the window really has.

## 7. Tests

- `tests/backend/mutter/test_live_gnome.py` (marker `gnome`): INV-1 to INV-7, INV-10, INV-11, INV-13. It runs on the installed GNOME only; 48 to 50 stay claimed from the porting guides.
- `tests/backend/mutter/test_mutter_backend.py` (fake proxy): INV-12, INV-14, and the event-to-signal mapping of §4.3.
- `tests/backend/mutter/test_extension_install.py`: INV-8, INV-9, and each status of §4.7.
- `tests/backend/test_accel.py`: `mutter_accelerator()`.
- `tests/backend/test_compliance.py` runs for Mutter with the new capabilities, through `tests/backend/fakes/mutter.py`.
- `tests/ui/`: the dialog's text and button for each status.
- By hand, once, on a real GNOME login: install from the Flatpak, log out and in, open a window, lock and unlock.

Each new test is seen to fail against the code without its change.

## 8. Alternatives considered (and rejected)

- **Broadcast D-Bus signals:** any program on the session bus could read window titles.
- **Polling `list_windows`:** a visible delay on every open, and constant work inside the Shell.
- **`addKeybinding` with a schema:** a compiled schema to ship, and one fixed key name per snap, while snaps are the user's to name.
- **The GlobalShortcuts portal:** GNOME asks the user to confirm the keys in its own dialog, and the extension is needed anyway.
- **`unlock-dialog` in `session-modes`:** see §3.
- **Only extensions.gnome.org:** needs an account and a review that takes weeks, and leaves GNOME users with nothing until then. PERC-0019 can add it later.
- **A separate distro package for the extension:** a second package per distro, and no help to Flatpak and AppImage users.

## 9. Out of scope

- Publishing on extensions.gnome.org — PERC-0019.
- Events on Sway — PERC-0073.
- Placing a window before it is first drawn — GNOME offers no hook; `can_preplace_windows` stays False.
- GNOME before 48, and GNOME on X11, which the X11 backend serves.

## 10. What checks this

| Rule | What catches a breach |
|------|----------------------|
| INV-1 to INV-7, INV-10, INV-11, INV-13 | **`Partial:`** `pytest -m gnome`, run by hand on the installed GNOME; **nothing** runs it on 48 to 50 |
| INV-8, INV-9 | `tests/backend/mutter/test_extension_install.py` |
| INV-12, INV-14 | `tests/backend/mutter/test_mutter_backend.py` |
| §4.7 Flatpak permissions reach the host folder | **nothing** — the hand check in §7 |
| §4.7 `version` raised with each change to the extension's files | **nothing** |
| §6 logs carry no window titles | **nothing** beyond the existing `tests/test_logging_privacy.py` |

## 11. Cross-doc impact

`docs/06-backend-stubs.md` §Mutter, `docs/03-backend-interface.md` (which backends report focus), `src/perch/backend/mutter/STATUS.md`, `docs/08-ui.md` (wizard row, tray entry, dialog), `docs/10-packaging.md` (Flatpak permissions), `docs/security-standards.md` (the second bus object, the extension folder, shortcuts on GNOME), `docs/testing-standards.md`, `README.md` and `CLAUDE.md` backend tables, `CHANGELOG.md`, and the store listing in `packaging/kde-store/LISTING.md`.

## 12. Cold-eyes loop log

Rows live in `../reviews/PERC-0092-gnome-wayland-loop-log.md`.

## 13. Resource cost

One record and at most two timers per open window inside GNOME Shell, freed when the window closes or Perch leaves. No new dependency. No new thread.
