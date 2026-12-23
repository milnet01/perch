# 09 — Layouts and profiles

Two orthogonal concepts, often confused, kept separate on purpose.

| | **Layout** | **Profile** |
|---|---|---|
| **What it is** | A named arrangement of windows ("coding") | A set of window geometries tied to a specific monitor topology ("docked") |
| **Triggered by** | User (tray menu / hotkey) | Perch itself, on topology change |
| **Scope** | A handful of explicitly named apps | All managed windows |
| **Lifetime** | "Until the user picks another layout" | "Until the monitor topology changes" |
| **Contains** | match → geometry pairs | references a default layout + per-topology overrides |
| **Lives in config** | `[layouts.<name>]` | `[[profiles]]` |
| **Fails gracefully if a monitor is missing** | Yes — skips windows whose target monitor is absent | No — profile won't activate if its topology doesn't match the current one |

If it helps: **a profile is "where am I (dock, laptop, TV)?"; a layout is "what am I doing (coding, watching a film, writing)?"** A user may have one of each active at once.

## Layouts

### Intent

A layout is the user saying *"when I pick 'Coding', put VS Code here, Firefox there, a terminal at the bottom."*

### Structure

(Schema sketch in [02-state-format.md](02-state-format.md); semantic details here.)

```toml
[layouts.coding]
description = "Editor left, browser right, terminal bottom."

# Order matters: windows are placed top-to-bottom, last one wins if two match.
[[layouts.coding.windows]]
match    = { app_id = "code" }
geometry = { x = "0%",  y = "0%",  w = "60%", h = "70%", monitor = "primary" }

[[layouts.coding.windows]]
match    = { app_id = "firefox" }
geometry = { x = "60%", y = "0%",  w = "40%", h = "100%", monitor = "primary" }

[[layouts.coding.windows]]
match    = { app_id = "konsole" }
geometry = { x = "0%",  y = "70%", w = "60%", h = "30%", monitor = "primary" }
```

### Apply semantics

When a layout is selected (tray menu or hotkey):

1. For every entry in the layout, find all currently-open windows matching `match`.
2. If multiple windows would take the same entry (two Firefox windows), the geometry goes to **the focused one** if it is among them, otherwise to the first of them in the backend's window list. The others are left alone for this pass — not moved, not restored. "Focused" is `WindowBackend.get_active_window()` asked once per pass; a backend that cannot report focus (it raises `BackendUnsupported` — today only Mutter) gets the first-match choice. Perch keeps no focus history, so "most recently used" is not an option. A window that a `[[rules]]` entry claims first never competes for a layout entry.
3. If no window matches, the entry is skipped silently. (Should Perch *launch* the app if it isn't open? Not in v1. That's session-management territory.)
4. If an entry's target monitor is not currently present, the entry is skipped and a notification lists the skipped entries.

### Partial matching

A layout entry whose `match` includes only `app_id = "firefox"` matches any Firefox window. For windows where that's not specific enough (two Firefox profiles), the user can refine with `title` regex. Identity keying in `state.json` is independent — a layout's scope is "apply to any current match," not "apply to the remembered instance."

### "Save current as layout"

The tray's *Layouts → Save current as new layout…*:

1. Lists the open windows Perch manages, leaving out dialogs and other secondary windows.
2. Builds one entry per application, from the first of its windows (in the order the desktop lists them) that is on a monitor Perch knows, matched by `app_id` (`wm_class` when it has none). Two entries with one match would both go to the same window. A window with neither name is left out.
3. Saves position and size as percentages of the monitor's work area, with `monitor` set to that output's name, so the layout survives a resolution change. A maximized window is saved as `maximized = true`; any other gets `maximized = false`, so applying the layout un-maximizes it. The virtual desktop is not saved.
4. Opens Settings → Layouts and asks for a name. The new layout appears with its entries, unsaved: the user can edit an entry's match (for example, add a `title` to tell two windows of one app apart) and delete entries.
5. OK or Apply writes it to `config.toml`; Cancel drops it.

*Layouts → Manage layouts…* opens Settings → Layouts.

### Activating / deactivating

- Activating a layout sets `state.active_layout = "<name>"` and applies it to the windows it covers (§Apply semantics). Rules and last-seen restore are not re-run.
- Selecting "(none)" in the tray sets `active_layout = None` — *no windows are moved* (Perch doesn't try to invert the layout). To put windows back, the user picks *Revert layout* (below).
- Activating a different layout simply applies the new one on top; windows under the new layout's matches are moved, others are not touched.

### Revert layout

Activating a layout notes each window it moves as it was just before: position, size, monitor, desktop and maximized state. A window the layout could not place (its monitor is absent, or the desktop refused) is not noted. The note is held in RAM and lost when Perch quits. Activating another layout replaces it; a profile switching to a different default layout drops it; selecting "(none)" keeps it. A layout activated while Perch is paused moves nothing, so it leaves nothing to revert.

*Layouts → Revert layout* is greyed out while there is no note. It waits for an activation still moving windows, then puts each noted window back, skips any closed since, clears the note, and switches the layout off (`active_layout = None`), so a window opened afterwards is not placed by it. If Perch cannot read the window list, nothing changes and the note is kept. It works while Perch is paused, as a snap does: the user is moving the windows, not Perch.

## Profiles

### Intent

*"When I dock my laptop to the desk, monitors rearrange. Perch, adapt."*

### Topology key

The **topology key** is a canonical string describing the currently connected outputs. Format:

```
<output>:<w>x<h>@<x>,<y>[;<output>:<w>x<h>@<x>,<y>][;...]
```

Segments are sorted as whole strings, so `DP-1-1:…` comes before `DP-1:…`. Example:

```
DP-1:2560x1440@0,0;HDMI-1:1920x1080@2560,360
```

This string is:

- **Stable** across reboots and cable reconnects (as long as outputs report the same name + mode).
- **Hash-friendly** — profiles are looked up by exact string match.
- **Human-readable** — users can copy it and read it.

### What it does *not* include

- Refresh rate (topologies shouldn't switch just because 60 Hz becomes 59.997 Hz).
- Scale factor (a profile's semantic is "this is my docked setup," not "this is my docked setup at 1.5× scale").
- Output serial numbers (not universally available; would make the key less portable).

This is a deliberate trade-off. If two different physical monitors report identical name + size + position, Perch treats them as the same topology. Worst case: user has two monitors of the same model and swaps them — the geometry carries over cleanly, which is probably what they wanted anyway.

### Activation

On every `output_added` / `output_removed` / `output_changed` event (debounced 300 ms), unless no monitor is connected at all, Perch runs these steps:

1. Recompute the topology key.
2. If it matches an existing profile, activate it: `state.active_profile = "<name>"`. If the profile declares a `default_layout`, apply that layout too — the config loader rejects a `default_layout` that names no declared layout, so the name always resolves. A profile declaring none leaves the current layout in force: step 3 keeps layouts working without a named profile, so a topology change must not silently drop one the user activated by hand.
3. If no profile matches, activate the implicit *unnamed* profile — "running without a named profile." Last-seen restore and rules still work; layouts still work. The tray shows *idle* in place of a profile name.
4. Either way, re-evaluate rules for all currently-open windows (their `context.profile` may now match or stop matching).

### Creating a profile

The config dialog's **Profiles** section lists the profiles. The topology of the monitors connected now is shown at the top with a *Name this profile…* button, which adds a profile for it. The user does not type a topology key; Perch fills it in ([08 §Sections](08-ui.md#sections), Profiles).

### Per-profile overrides for layouts

A profile can declare per-topology tweaks to shared layouts:

```toml
[[profiles]]
name     = "Docked (dual external)"
topology = "DP-1:2560x1440@0,0;HDMI-1:1920x1080@2560,360"
default_layout = "coding"

# Optional: override the coding layout's editor placement for this topology.
[[profiles.override]]
layout = "coding"
[[profiles.override.windows]]
match    = { app_id = "code" }
geometry = { x = "0%", y = "0%", w = "100%", h = "100%", monitor = "DP-1" }
```

When the layout `coding` is activated on this profile, override entries replace the corresponding entries in the base layout by `match` equality. Anything the override doesn't touch is inherited unchanged.

This allows one layout name ("coding") to mean different pixel-precise arrangements on different setups, without the user duplicating layouts.

## Interactions

- **Rules vs layouts**: rules evaluate on window events. Activating a layout is a user action, not an event — it does not trigger rules (otherwise a rule for `app_id = "code"` would fight the layout's placement). Instead, activating a layout replaces rule decisions for the windows it covers, for as long as the layout is active.
- **Layouts vs last-seen restore**: when a layout is active, a newly opened window covered by the layout's matches gets the layout's geometry, not the last-seen one. Rules still win over layout if they match (explicit user intent beats a named mode).
- **Profiles vs rules**: profiles can gate rules via `context.profile = "<name>"`. See [07-rules-engine.md](07-rules-engine.md).

## Edge cases

- **Every monitor off** (a screen powered down to save energy): not a new setup. The topology key keeps its old value and no window moves, so the same monitors coming back changes nothing. Window moves while no monitor is connected are not remembered: the compositor is parking windows on a stand-in screen, not the user placing them.
- **Rapid dock/undock** (cable wiggle): the 300 ms output debounce prevents thrash. Profile activation is idempotent anyway.
- **Profile matches but monitors are in a temporary "reconfiguring" state** (KWin reports outputs mid-transition): the backend queues topology changes until a 200 ms quiet period; Perch only sees the settled state.
- **User has two profiles with the same topology key**: the config loader rejects the file. Two profiles claiming one topology are two answers to one question, and picking one silently is not a choice Perch makes. The dialog refuses to write it — both when adding a profile and when editing an existing one — so the rejection is reached only by hand-editing.
- **Renaming or deleting a layout a profile uses**: a rename carries over into every profile's `default_layout` and `layout` override. Deleting a profile's default layout is refused at save, with the profile named, until the profile names another layout or none.
- **Adding a third monitor that changes the key**: the old profile stops matching; Perch switches to "unknown topology" until the user names the new one. Last-seen restores still work because `state.json` records geometries with explicit monitor names, not profile names.

## What profiles are *not*

- Not a way to group rules. Rules live at top level; use `context.profile` for scope.
- Not a way to persist "current window arrangement for this topology automatically." That would be a *topology-scoped last-seen* feature — plausible, but out of v1 scope. Open question tracked as PERC-0013 in [`ROADMAP.md`](../ROADMAP.md).

## Implementation pointers

- [`src/perch/core/profiles.py`](../src/perch/core/profiles.py) — `Profile` and `ProfileOverride` dataclasses, `compute_topology_key(outputs)`, `parse_profiles(raw)` (validates duplicate names, duplicate topologies, malformed segment strings, and unknown keys in a profile or its overrides), and `select_profile(profiles, key)` (first-match-wins). `src/perch/config/schema.py::validate` delegates `[[profiles]]` parsing to this module.
- [`src/perch/core/layouts.py`](../src/perch/core/layouts.py) — `Layout` / `LayoutEntry` dataclasses, `parse_layouts(raw)`, and `capture_entries(windows, outputs)` for §"Save current as layout" (`Reducer.capture_layout` feeds it the managed main windows). The engine emits an `ApplyActionDecision` per layout-matched window, taking the **last** entry that matches it (`engine.layout_entry_index`). The reducer's apply pass (`Reducer._evaluate_all_open_windows`) groups the windows whose decision came from the layout by that entry and keeps one per group, per §Apply semantics step 2.
- `Reducer.activate_layout` records the windows its pass moves; `Reducer.revert_layout` puts them back (§Revert layout) and `Reducer.can_revert` tells the tray whether to enable the entry.
- Entries skipped for an absent output are collected across one apply pass by `Reducer._evaluate_all_open_windows` and handed to the `notify_skipped` callback that the composition root wires to the tray balloon ([`src/perch/ui/status.py`](../src/perch/ui/status.py)). The pass is the unit — a lone window event logs and does not notify — and the reducer builds no user-facing string, so wording and translation stay in the UI.
- Both sit above the rules engine and below the UI. They emit the same decision types the rules engine does, so the final "push to backend" code is one function either way.
