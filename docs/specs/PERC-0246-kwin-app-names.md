<!-- ants-spec-format: 1 -->
# PERC-0246 — Name a KDE app by its app id

**Status:** implemented (2026-12-22).
**Kind:** fix.
**Source:** ROADMAP PERC-0246 (report from the album-builder session, 2026-12-22).
**Layman:** On KDE, Perch tells apps apart by their real name instead of their program file, and your saved positions, rules, layouts and exclusions keep working.

## 1. Goal

On Plasma, two apps run by the same program file are two apps to Perch, and an app keeps its remembered position when its program file is renamed. Everything the user saved under the old name still works.

## 2. Problem

`describeWindow` in `src/perch/backend/kwin/script/contents/code/main.js` sends `resourceName` as `app_id`. For a native Wayland window KWin fills that with the program file's name.

Measured 2026-12-22 on a private virtual KWin, four PySide6 windows run by `python3.12`:

| Window | `resourceName` | `resourceClass` | `desktopFileName` |
|---|---|---|---|
| Wayland, app id `org.example.Probe` | `python3.12` | `org.example.Probe` | `org.example.Probe` |
| Wayland, no app id set | `python3.12` | `python3` | `python3` |
| X11, desktop file `org.example.Probe` | `p-x11-id` | `p-x11-id` | `org.example.Probe` |
| X11, no desktop file | `p-x11-noid` | `p-x11-noid` | `python3` |

Consequences:

1. Every Python app shares one `state.json` entry, so one app's position is given to another.
2. A renamed program file is a new app: a real `state.json` holds both `app:finbreak-1.0.1` and `app:finbreak-1.0.4`.

Correcting the name alone would lose data. `compute_identity` in `src/perch/core/identity.py` keys `state.json` on `app_id`, and `match_window` in `src/perch/core/matching.py` compares rules, layouts and exclusions with it.

## 3. Scope decisions (agreed with the user)

- Fix this before the next release, and keep saved positions, rules, layouts and exclusions working under the old names (user, 2026-12-22).
- Every other choice below follows from § 2.

## 4. Design

### 4.1 The name KWin's script sends

KWin's script API has no property saying whether a window is native Wayland. The script therefore uses `resourceClass` only when KWin also gives it as the desktop file name:

```js
function appName(w) {
    const cls = w.resourceClass || "";
    return cls && cls === w.desktopFileName ? cls : (w.resourceName || "");
}
```

`describeWindow` sends `app_id: appName(w)`. It adds one field, `old_app_id`: `resourceName` when that differs from `app_id`, else `""`. `wm_class` is unchanged.

An X11 window whose class equals its desktop file name is renamed too, and gets its old name in `old_app_id` the same way. Any other X11 window keeps its present name.

### 4.2 The old name in the core

`WindowInfo` in `src/perch/backend/types.py` gains a last field:

```python
    # KWin only: the app_id Perch 2.0.2 and older gave this window, when it differs.
    old_app_id: str = ""
```

`decode_window_info` in `src/perch/backend/kwin/protocol.py` fills it; a payload without the field gives `""`. No other backend sets it.

**Matching.** In `match_window`, a pattern's `app_id` glob is satisfied by `window.app_id`, or by `window.old_app_id` when that is not empty. Rules, layouts and exclusions all go through `match_window`. `config.toml` is never rewritten.

**New patterns.** `exclusion_for_window` and `capture_entries` keep using `window.app_id`, so what Perch writes from now on uses the new name.

### 4.3 The remembered position

`compute_identity` is unchanged, so entries are keyed on the new name. `StateStore` in `src/perch/core/state_store.py` gains:

```python
def rename_window(self, old: str, new: str) -> None:
    """Move the record under ``old`` to ``new``, unless ``new`` has one."""
```

It moves the record, sets the record's `identity` to `new`, keeps `last_seen`, and marks the store dirty. With no record under `old`, or one already under `new`, it does nothing.

`Reducer._track` calls it with `app:<old_app_id>` and `compute_identity(info)` for every main window (`is_main_window`) that Perch manages (`_is_managed`) and that has an `old_app_id`. An excluded window moves nothing: it would take a position another app may still need. `_track` runs before any decision, both when a window opens and in the pass over open windows at start, so the first restore after the update already finds the position.

The entry is moved, not copied: a copy left behind would bring a position back after the user chose *Forget this window*.

`schema_version` stays 1, because the file's shape does not change.

## 5. Invariants

- **INV-1** — On Plasma Wayland, a window that sets an app id is reported with that app id, and with its program file's name in `old_app_id`.
  *Test:* `tests/backend/kwin/test_live_kwin.py`, `test_a_wayland_window_is_named_by_its_app_id`; and the scenario of INV-2, which also runs where the live test is skipped.
  *Breaks when:* the script sends `resourceName` as `app_id`, as it does today.

- **INV-2** — An X11 window whose class differs from its desktop file name keeps `resourceName` as `app_id`, with an empty `old_app_id`.
  *Test:* `tests/backend/kwin/js/harness.mjs`, scenario `an_app_is_named_by_its_app_id`, with every row of § 2 and an X11 window whose `resourceName` (`Navigator`), `resourceClass` (`firefox`) and `desktopFileName` (`org.mozilla.firefox`) all differ.
  *Breaks when:* the script uses `resourceClass` or `desktopFileName` for every window.

- **INV-3** — A pattern whose `app_id` matches only the old name still matches the window, and one matching neither name does not.
  *Test:* `tests/core/test_matching.py`, `test_the_old_app_id_still_matches`.
  *Breaks when:* `match_window` compares `app_id` alone.

- **INV-4** — A window with no `old_app_id` is never matched through it, whatever the glob.
  *Test:* `tests/core/test_matching.py`, `test_an_empty_old_app_id_matches_nothing`, using `MatchPattern(app_id="")`, a glob that matches only an empty name, against a window named `firefox`.
  *Breaks when:* the empty default is compared like a name.

- **INV-5** — A main window seen for the first time under its new name is restored to the position saved under its old name.
  *Test:* `tests/core/test_reducer.py`, `test_a_position_saved_under_the_old_name_is_restored`.
  *Breaks when:* the reducer looks up only the new identity, or renames after deciding.

- **INV-6** — A position already saved under the new name is never replaced by the old one.
  *Test:* `tests/core/test_state_store.py`, `test_rename_keeps_an_existing_record`.
  *Breaks when:* `rename_window` overwrites.

- **INV-7** — After a position was moved to the new name and then removed with *Forget this window*, opening the app again restores nothing, unless an entry has been written under the old name since.
  *Test:* `tests/core/test_reducer.py`, `test_a_forgotten_window_is_not_brought_back_by_its_old_name`.
  *Breaks when:* the old entry is copied instead of moved.

## 6. Failure modes

- **Several apps shared the old name** (`app:python3.13`). The first of them to open takes the shared position, which may be another app's. That is what happens on every open today; after this only the first to open takes it.
- **The app sets its app id after its window is announced.** The window carries the old name until its next property report, then the new one. The rename runs on that report. An app that does this every time is not reliably restored, because it opens under the old name.
- **Both names have an entry**, as when two program files of one app were each remembered, or another app still uses the old name. The old entry stays until retention drops it. If the user forgets the new one, the next open under that old name moves the old one in.
- **`resourceClass` and `desktopFileName` differ on a Wayland window.** It keeps today's name. Nothing is lost.
- **The user goes back to Perch 2.0.2.** The file still loads. An app that was renamed starts there without a remembered position.
- **A rule written for a shared program name** (`app_id = "python3*"`) still matches every app it matched before.

## 7. Tests

The files and names are in § 5: INV-1 is a live test on the virtual KWin the suite already starts, INV-2 a scenario in the script harness that also covers INV-1, and INV-3, INV-4, INV-5, INV-6 and INV-7 are unit tests. `tests/core/test_reducer.py` also checks that an excluded window moves no entry. `tests/backend/kwin/test_protocol.py` also checks that `decode_window_info` reads `old_app_id` and defaults it to `""`. Each is seen to fail before its part of the fix exists.

## 8. Alternatives considered (and rejected)

- **Use `resourceClass` for every window.** It renames X11 apps that work today, and merges X11 windows told apart by their instance name.
- **Rewrite `state.json` and `config.toml` once, at update.** The old name does not say which app it belongs to; only an open window shows both names. It would also edit a file the user writes by hand.
- **Look up both keys on every restore, and move nothing.** *Forget this window* and the Settings page would each have to know both keys.
- **Identify an app by `wm_class` in the core.** It changes every backend to fix one.

## 9. Out of scope

- Telling apart several windows of one app — deferred; not yet queued.
- Showing the old name in Settings — deferred; not yet queued.

## 10. What checks this

| Rule | What catches a breach |
|------|----------------------|
| INV-1 | `tests/backend/kwin/test_live_kwin.py`, `test_a_wayland_window_is_named_by_its_app_id`; `tests/backend/kwin/test_script_logic.py`, scenario `an_app_is_named_by_its_app_id` |
| INV-2 | `tests/backend/kwin/test_script_logic.py`, scenario `an_app_is_named_by_its_app_id` |
| INV-3 | `tests/core/test_matching.py`, `test_the_old_app_id_still_matches` |
| INV-4 | `tests/core/test_matching.py`, `test_an_empty_old_app_id_matches_nothing` |
| INV-5 | `tests/core/test_reducer.py`, `test_a_position_saved_under_the_old_name_is_restored` |
| INV-6 | `tests/core/test_state_store.py`, `test_rename_keeps_an_existing_record` |
| INV-7 | `tests/core/test_reducer.py`, `test_a_forgotten_window_is_not_brought_back_by_its_old_name` |

## 11. Cross-doc impact

- `docs/02-state-format.md` § Match patterns and § Identity keying: the old name, and when an entry is renamed.
- `docs/03-backend-interface.md`: the `old_app_id` field.
- `docs/05-backend-kwin.md` § Identity sourcing, the `WindowAdded` payload fields and the XWayland edge case, which says `resourceName` is often empty there; § 2 measured it filled.
- `docs/testing/kwin-checklist.md` § XWayland caveat sweep, which expects `app_id` to be often empty.
- `CHANGELOG.md` and `ROADMAP.md`, through their stores.

## 12. Cold-eyes loop log

Rows live in `../reviews/PERC-0246-kwin-app-names-loop-log.md`.

## 14. Migration / compatibility

§ 4.3 moves saved positions one app at a time, as each is seen. `config.toml` needs no migration, because the old names keep matching.
