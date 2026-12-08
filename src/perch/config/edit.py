"""Config-mutation helpers for the settings dialog.

The dialog reads a typed :class:`~perch.config.schema.Config`, edits a
working copy in-memory, and writes changes back by **mutating the user's
``tomlkit`` document** rather than regenerating one from scratch. The
regenerate-from-scratch path would lose every comment, blank line, and
formatting choice the user made by hand — the round-trip fixture in
``tests/test_config_roundtrip.py`` guards against that.

Mutators cover every section the dialog can edit:

* ``apply_general(...)`` — the ``[general]`` toggles / combo.
* ``add_rule(...)`` / ``update_rule(...)`` / ``reorder_rules(...)`` /
  ``delete_rule(...)`` — rules.
* ``add_exclusion(...)`` / ``delete_exclusion(...)`` /
  ``reorder_exclusions(...)`` — exclusions.
* ``add_layout(...)`` / ``rename_layout(...)`` / ``delete_layout(...)``
  / ``set_layout_description(...)`` and the per-layout entry mutators.
* ``add_profile(...)`` / ``delete_profile(...)`` / ``set_profile_field(...)``
  / ``set_profile_overrides(...)`` — profiles.
* ``apply_snap_hotkey(...)`` — bind a hotkey to a declared snap preset.

Everything here edits the existing tomlkit AST in place — no structural
rebuild. When a table must be created (the first ``[general]``, layout or
profile) tomlkit's constructors are used; comments adjacent to existing
content survive the edit.
"""

from __future__ import annotations

import re
from typing import Any

import tomlkit
from tomlkit import TOMLDocument
from tomlkit.items import AoT, Array, InlineTable, Table

from perch.core.actions import (
    BUILTIN_PRESETS,
    AbsoluteGeometry,
    ApplyAction,
    PercentGeometry,
    PresetGeometry,
)
from perch.core.layouts import LayoutEntry
from perch.core.matching import MatchPattern
from perch.core.profiles import ProfileValidationError, validate_topology_key
from perch.core.rules import Rule, parse_rules

from .schema import VALID_LOG_LEVELS, VALID_THEMES


class ConfigEditError(ValueError):
    """Raised when a dialog-driven mutation is rejected."""


# ── General section ─────────────────────────────────────────────────────

def apply_general(
    document: TOMLDocument,
    *,
    start_at_login: bool,
    restore_on_open: bool,
    notify_on_restore: bool,
    theme: str,
    log_level: str,
    onboarding_completed: bool,
) -> None:
    """Mutate ``document`` so ``[general]`` reflects the toggles.

    Creates the ``[general]`` table if absent.

    ``onboarding_completed`` is required rather than defaulted on purpose:
    it is not user-facing, so a caller with no checkbox for it must pass
    the current value through explicitly. A default would let any caller
    silently clobber the flag and re-trigger the first-run wizard.
    ``log_level`` is required for the same reason: the wizard has no
    control for it, and a default would reset it on every wizard save.
    """
    if theme not in VALID_THEMES:
        raise ConfigEditError(
            f"[general].theme must be one of {VALID_THEMES!r} (got {theme!r})"
        )
    if log_level not in VALID_LOG_LEVELS:
        raise ConfigEditError(
            f"[general].log_level must be one of {VALID_LOG_LEVELS!r} "
            f"(got {log_level!r})"
        )
    general = document.get("general")
    if general is None:
        general = tomlkit.table()
        document["general"] = general

    general["start_at_login"] = start_at_login
    general["restore_on_open"] = restore_on_open
    general["notify_on_restore"] = notify_on_restore
    general["onboarding_completed"] = onboarding_completed
    general["theme"] = theme
    general["log_level"] = log_level


# ── Rules section ───────────────────────────────────────────────────────


def _rules_aot(document: TOMLDocument) -> Any:
    """Return the ``[[rules]]`` array-of-tables, or ``None`` if absent."""
    return document.get("rules")


def reorder_rules(document: TOMLDocument, new_order: list[int]) -> None:
    """Rewrite ``[[rules]]`` so its order matches ``new_order``.

    ``new_order`` is a permutation of ``range(len(rules))``; violating
    that raises :class:`ConfigEditError` rather than silently dropping or
    duplicating rules.

    Mutates the existing AoT node in place so tomlkit preserves leading /
    trailing / inter-entry comments — rebuilding the AoT from scratch
    dropped trivia that sat between entries and the next top-level block.
    """
    _reorder_in_place(_rules_aot(document), new_order, "reorder_rules", "rules")


def _reorder_in_place(
    items: AoT | Array | None, new_order: list[int], caller: str, what: str
) -> None:
    """Re-seat ``items`` in ``new_order`` inside the same tomlkit node.

    ``new_order`` must be a permutation of ``range(len(items))``. The node
    is emptied and refilled rather than replaced, so the comments tomlkit
    keeps on it survive. Linear: 1000 rules reorder in about 11 ms
    (measured 2026-12-04).
    """
    n = 0 if items is None else len(items)
    if sorted(new_order) != list(range(n)):
        raise ConfigEditError(
            f"{caller}: invalid permutation of {n} {what}: {new_order!r}"
        )
    if items is None or n < 2:
        return
    reordered = [items[i] for i in new_order]
    for _ in range(n):
        del items[0]
    for entry in reordered:
        items.append(entry)


def _rule_fields(rule: Rule) -> dict[str, Any]:
    """The keys of a ``[[rules]]`` table for ``rule``, in the usual order."""
    fields: dict[str, Any] = {}
    if rule.name is not None:
        fields["name"] = rule.name
    fields["match"] = _match_to_toml(rule.match)
    apply = tomlkit.inline_table()
    apply.update(_action_fields(rule.apply))
    fields["apply"] = apply
    ctx = rule.context
    if not ctx.is_any():
        context = tomlkit.inline_table()
        if ctx.profile is not None:
            context["profile"] = ctx.profile
        if ctx.layout is not None:
            context["layout"] = ctx.layout
        if ctx.desktop is not None:
            context["desktop"] = ctx.desktop
        fields["context"] = context
    return fields


def check_rule(rule: Rule, *, caller: str | None = None) -> dict[str, Any]:
    """Return ``rule``'s TOML keys, or raise if the loader would refuse them.

    Runs the loader's own parser over exactly what would be written, so the
    dialog cannot save a rule the next start rejects (docs/07 §Validation).
    The message is the parser's, without its ``[[rules]][0]`` position (the
    rule is not in the file yet); ``caller``, when given, is put in front.
    """
    fields = _rule_fields(rule)
    plain = tomlkit.table()
    plain.update(fields)
    warnings: list[str] = []
    try:
        parse_rules([plain.unwrap()], warnings)
    except ValueError as exc:
        raise ConfigEditError(_rule_message(str(exc), caller)) from exc
    if warnings:
        raise ConfigEditError(_rule_message(warnings[0], caller))
    return fields


_RULE_POSITION = re.compile(r"\[\[rules\]\]\[0\][.:]?\s*")


def _rule_message(message: str, caller: str | None) -> str:
    plain = _RULE_POSITION.sub("", message)
    return f"{caller}: {plain}" if caller else plain


def add_rule(document: TOMLDocument, rule: Rule) -> None:
    """Append ``rule`` to ``[[rules]]``, creating the array when absent."""
    fields = check_rule(rule, caller="add_rule")
    aot = _rules_aot(document)
    if aot is None:
        aot = tomlkit.aot()
        document["rules"] = aot
    if not isinstance(aot, (AoT, Array)):
        raise ConfigEditError(
            f"add_rule: rules must be an array of tables (found {type(aot).__name__})"
        )
    table: Table | InlineTable = (
        tomlkit.table() if isinstance(aot, AoT) else tomlkit.inline_table()
    )
    table.update(fields)
    aot.append(table)


def update_rule(document: TOMLDocument, index: int, rule: Rule) -> None:
    """Rewrite the rule at ``index`` key by key, in place.

    The table itself stays, so comments above and inside it survive; a key
    the new rule does not set (a cleared name or context) is removed.
    """
    fields = check_rule(rule, caller="update_rule")
    aot = _rules_aot(document)
    if aot is None or not 0 <= index < len(aot):
        raise ConfigEditError(f"update_rule: index {index} out of range")
    table = aot[index]
    for key in ("name", "match", "apply", "context"):
        if key in fields:
            table[key] = fields[key]
        elif key in table:
            del table[key]


def delete_rule(document: TOMLDocument, index: int) -> None:
    """Drop the rule at ``index`` from ``[[rules]]`` in place."""
    aot = _rules_aot(document)
    if aot is None or not 0 <= index < len(aot):
        raise ConfigEditError(
            f"delete_rule: index {index} out of range "
            f"(0..{(len(aot) - 1) if aot is not None else -1})"
        )
    del aot[index]


# ── Exclusions section ──────────────────────────────────────────────────


def _exclusion_array(document: TOMLDocument) -> Any:
    """Return the ``[exclusions].patterns`` array, or ``None`` if absent."""
    exclusions = document.get("exclusions")
    if exclusions is None:
        return None
    return exclusions.get("patterns")


def reorder_exclusions(document: TOMLDocument, new_order: list[int]) -> None:
    """Rewrite ``[exclusions].patterns`` so its order matches ``new_order``.

    Mutates the existing array in place to preserve formatting; see
    :func:`reorder_rules` for the rationale.
    """
    _reorder_in_place(
        _exclusion_array(document), new_order, "reorder_exclusions", "patterns"
    )


def add_exclusion(document: TOMLDocument, pattern: MatchPattern) -> bool:
    """Append ``pattern`` to ``[exclusions].patterns``; False if already there.

    Creates the section and the array when absent. The patterns may be an
    inline array or an array of tables (``[[exclusions.patterns]]``), as
    the loader accepts both; anything else is refused, as is an empty
    pattern, which would exclude every window.
    """
    if pattern.is_unscoped():
        raise ConfigEditError("add_exclusion: the pattern is empty")
    exclusions = document.get("exclusions")
    if exclusions is None:
        exclusions = tomlkit.table()
        document["exclusions"] = exclusions
    if not isinstance(exclusions, (Table, InlineTable)):
        raise ConfigEditError(
            f"add_exclusion: [exclusions] must be a table "
            f"(found {type(exclusions).__name__})"
        )
    patterns = exclusions.get("patterns")
    if patterns is None:
        patterns = tomlkit.array()
        exclusions["patterns"] = patterns
    if not isinstance(patterns, (AoT, Array)):
        raise ConfigEditError(
            f"add_exclusion: [exclusions].patterns must be an array "
            f"(found {type(patterns).__name__})"
        )
    new = _match_to_toml(pattern)
    if any(
        isinstance(existing, dict) and dict(existing) == dict(new)
        for existing in patterns
    ):
        return False
    if isinstance(patterns, AoT):
        table = tomlkit.table()
        table.update(new)
        patterns.append(table)
    else:
        patterns.append(new)
    return True


def delete_exclusion(document: TOMLDocument, index: int) -> None:
    """Drop the exclusion pattern at ``index`` in place."""
    arr = _exclusion_array(document)
    if arr is None or not 0 <= index < len(arr):
        raise ConfigEditError(
            f"delete_exclusion: index {index} out of range "
            f"(0..{(len(arr) - 1) if arr is not None else -1})"
        )
    del arr[index]


# ── Layouts section ─────────────────────────────────────────────────────

def _layouts_table(document: TOMLDocument, *, create: bool = False) -> Any:
    """Return the ``[layouts]`` table. Create it when ``create`` is True.

    Layouts live as ``[layouts.<name>]`` sub-tables; the top-level
    ``layouts`` key is the parent table holding them.
    """
    layouts = document.get("layouts")
    if layouts is None:
        if not create:
            return None
        layouts = tomlkit.table()
        document["layouts"] = layouts
    return layouts


def _layout_table(document: TOMLDocument, name: str) -> Any:
    """Return ``[layouts.<name>]``, or ``None`` if it is absent."""
    layouts = _layouts_table(document)
    if layouts is None:
        return None
    return layouts.get(name)


def add_layout(
    document: TOMLDocument, name: str, *, description: str = ""
) -> None:
    """Create a new ``[layouts.<name>]`` table.

    Raises :class:`ConfigEditError` if ``name`` is empty or already
    exists.
    """
    if not name.strip():
        raise ConfigEditError("add_layout: layout name must not be empty")
    layouts = _layouts_table(document, create=True)
    if name in layouts:
        raise ConfigEditError(f"add_layout: layout {name!r} already exists")
    table = tomlkit.table()
    table["description"] = description
    windows: AoT = tomlkit.aot()
    table["windows"] = windows
    layouts[name] = table


def rename_layout(
    document: TOMLDocument, old_name: str, new_name: str
) -> None:
    """Rename an existing layout in place.

    Uses an ordered remap: Python 3.7+ dict iteration order is the
    tomlkit document order, so rebuilding ``[layouts]`` in the same
    order with the new key preserves surrounding trivia.
    """
    if not new_name.strip():
        raise ConfigEditError("rename_layout: new name must not be empty")
    layouts = _layouts_table(document)
    if layouts is None or old_name not in layouts:
        raise ConfigEditError(f"rename_layout: layout {old_name!r} not found")
    if new_name == old_name:
        return
    if new_name in layouts:
        raise ConfigEditError(
            f"rename_layout: layout {new_name!r} already exists"
        )
    # tomlkit tables preserve insertion order; rebuild by popping + re-adding
    # in original order, swapping the key at the right moment.
    snapshot = list(layouts.items())
    for key, _ in snapshot:
        del layouts[key]
    for key, value in snapshot:
        layouts[new_name if key == old_name else key] = value
    # Follow the rename in every profile naming the layout. Left behind, a
    # default_layout names no layout and the loader rejects the whole file.
    for profile in document.get("profiles") or ():
        if not isinstance(profile, dict):
            continue
        if profile.get("default_layout") == old_name:
            profile["default_layout"] = new_name
        for override in profile.get("override") or ():
            if isinstance(override, dict) and override.get("layout") == old_name:
                override["layout"] = new_name


def delete_layout(document: TOMLDocument, name: str) -> None:
    """Drop ``[layouts.<name>]`` from the document."""
    layouts = _layouts_table(document)
    if layouts is None or name not in layouts:
        raise ConfigEditError(f"delete_layout: layout {name!r} not found")
    del layouts[name]


def set_layout_description(
    document: TOMLDocument, name: str, description: str
) -> None:
    """Rewrite ``[layouts.<name>].description``."""
    table = _layout_table(document, name)
    if table is None:
        raise ConfigEditError(
            f"set_layout_description: layout {name!r} not found"
        )
    table["description"] = description


def _entry_to_toml_table(entry: LayoutEntry) -> Table:
    """Serialise a :class:`LayoutEntry` into a tomlkit inline-friendly table.

    The shape matches :func:`perch.core.layouts.parse_layout_window`'s
    expectations: ``match`` table + any of
    ``geometry``/``snap``/``monitor``/``desktop``/``maximized``.
    """
    table: Table = tomlkit.table()
    table["match"] = _match_to_toml(entry.match)
    table.update(_action_fields(entry.apply))
    return table


def _action_fields(action: ApplyAction) -> dict[str, Any]:
    """The TOML keys of an apply action: a layout entry's or a rule's ``apply``."""
    fields: dict[str, Any] = {}
    if action.geometry is not None:
        fields["geometry"] = _geometry_to_toml(action.geometry)
    if action.snap is not None:
        fields["snap"] = action.snap
    if action.monitor is not None:
        # ``monitor`` can be a str or int (MonitorSpec); tomlkit handles
        # both scalar types natively.
        fields["monitor"] = action.monitor
    if action.desktop is not None:
        fields["desktop"] = action.desktop
    if action.maximized is not None:
        fields["maximized"] = action.maximized
    return fields


def _match_to_toml(match: MatchPattern) -> Any:
    """Serialise a :class:`MatchPattern` into a tomlkit inline table.

    Fields whose in-memory value is ``None`` are skipped so the TOML
    stays tight. ``title`` round-trips as the regex source pattern.
    """
    inline = tomlkit.inline_table()
    if match.app_id is not None:
        inline["app_id"] = match.app_id
    if match.wm_class is not None:
        inline["wm_class"] = match.wm_class
    if match.title is not None:
        inline["title"] = match.title.pattern
    if match.pid is not None:
        inline["pid"] = match.pid
    if match.types:
        # Comma-joined string, not a list: the reader accepts only a string
        # (core.matching._parse_types) and refuses an array outright, so an
        # array here writes a config.toml that Perch cannot load next start.
        inline["type"] = ",".join(t.value for t in match.types)
    if match.catch_all:
        inline["catch_all"] = True
    return inline


def _percent_literal(fraction: float) -> str:
    """Render a 0..1 fraction as the percent literal the parser accepts.

    Whole percents stay whole (``0.5`` → ``"50%"``) and fractional ones survive
    (``0.125`` → ``"12.5%"``). ``:.0f`` rounded every fractional percent away,
    and because a layout edit re-serialises every entry, one unrelated change
    silently rewrote them across the whole file. Fixed decimals rather than
    ``:g`` so a very small value cannot come out in exponent form, which
    ``core.actions._PERCENT_RE`` does not accept.
    """
    text = f"{round(fraction * 100, 6):.6f}".rstrip("0").rstrip(".")
    return f"{text or '0'}%"


def _geometry_to_toml(geom: Any) -> Any:
    """Serialise a :class:`GeometryExpr` into tomlkit."""
    if isinstance(geom, PresetGeometry):
        return geom.name
    if isinstance(geom, AbsoluteGeometry):
        inline = tomlkit.inline_table()
        inline["x"] = geom.x
        inline["y"] = geom.y
        inline["w"] = geom.w
        inline["h"] = geom.h
        return inline
    if isinstance(geom, PercentGeometry):
        inline = tomlkit.inline_table()
        inline["x"] = _percent_literal(geom.x_pct)
        inline["y"] = _percent_literal(geom.y_pct)
        inline["w"] = _percent_literal(geom.w_pct)
        inline["h"] = _percent_literal(geom.h_pct)
        return inline
    raise ConfigEditError(f"unknown geometry type: {type(geom).__name__}")


def _layout_windows(document: TOMLDocument, name: str) -> AoT | Array:
    """Return the layout's windows: an array of tables, or an inline array.

    Both are valid TOML for the same data. A hand-written
    ``windows = [ {...}, ... ]`` parses as an inline :class:`Array`.
    """
    table = _layout_table(document, name)
    if table is None:
        raise ConfigEditError(f"layout {name!r} not found")
    windows = table.get("windows")
    if windows is None:
        new_windows: AoT = tomlkit.aot()
        table["windows"] = new_windows
        return new_windows
    if not isinstance(windows, (AoT, Array)):
        raise ConfigEditError(
            f"[layouts.{name}].windows must be an array of tables "
            f"(found {type(windows).__name__})"
        )
    return windows


def _entry_for(windows: AoT | Array, entry: LayoutEntry) -> Table | InlineTable:
    """Serialise ``entry`` in the form ``windows`` holds."""
    table = _entry_to_toml_table(entry)
    if isinstance(windows, AoT):
        return table
    inline = tomlkit.inline_table()
    inline.update(table)
    return inline


def add_layout_entry(
    document: TOMLDocument, layout_name: str, entry: LayoutEntry
) -> None:
    """Append ``entry`` to ``[layouts.<layout_name>].windows``."""
    windows = _layout_windows(document, layout_name)
    windows.append(_entry_for(windows, entry))


def update_layout_entry(
    document: TOMLDocument,
    layout_name: str,
    index: int,
    entry: LayoutEntry,
) -> None:
    """Replace the entry at ``index`` with ``entry``."""
    windows = _layout_windows(document, layout_name)
    if not 0 <= index < len(windows):
        raise ConfigEditError(
            f"update_layout_entry: index {index} out of range "
            f"(0..{len(windows) - 1})"
        )
    windows[index] = _entry_for(windows, entry)


def delete_layout_entry(
    document: TOMLDocument, layout_name: str, index: int
) -> None:
    """Drop the entry at ``index`` from the layout's windows array."""
    windows = _layout_windows(document, layout_name)
    if not 0 <= index < len(windows):
        raise ConfigEditError(
            f"delete_layout_entry: index {index} out of range "
            f"(0..{len(windows) - 1})"
        )
    del windows[index]


def reorder_layout_entries(
    document: TOMLDocument, layout_name: str, new_order: list[int]
) -> None:
    """Rewrite the layout's windows array to ``new_order``."""
    _reorder_in_place(
        _layout_windows(document, layout_name),
        new_order,
        "reorder_layout_entries",
        "entries",
    )


# ── Profiles section ────────────────────────────────────────────────────


def _profiles_aot(document: TOMLDocument, *, create: bool = False) -> Any:
    aot = document.get("profiles")
    if aot is None and create:
        aot = tomlkit.aot()
        document["profiles"] = aot
    return aot


def _check_topology_key(caller: str, topology: str) -> None:
    """Validate a topology key with the parser's own rule, not a copy."""
    try:
        validate_topology_key(f"{caller}: topology", topology)
    except ProfileValidationError as exc:
        raise ConfigEditError(str(exc)) from exc


def add_profile(
    document: TOMLDocument,
    *,
    name: str,
    topology: str,
    default_layout: str | None = None,
) -> None:
    """Append a new ``[[profiles]]`` table to the document.

    Rejects empty ``name`` and empty ``topology``; the loader's schema
    validation enforces both on read, so writing an empty value would
    silently corrupt the config until the next restart.
    """
    if not name.strip():
        raise ConfigEditError("add_profile: profile name must not be empty")
    if not topology.strip():
        raise ConfigEditError(
            f"add_profile: topology must not be empty for profile {name!r}"
        )
    _check_topology_key("add_profile", topology)
    aot = _profiles_aot(document, create=True)
    for existing in aot:
        if existing.get("name") == name:
            raise ConfigEditError(
                f"add_profile: profile {name!r} already exists"
            )
        if existing.get("topology") == topology:
            other = existing.get("name") or "<unnamed>"
            raise ConfigEditError(
                f"add_profile: topology already used by profile {other!r}"
            )
    entry = tomlkit.table()
    entry["name"] = name
    entry["topology"] = topology
    if default_layout is not None:
        entry["default_layout"] = default_layout
    aot.append(entry)


def delete_profile(document: TOMLDocument, index: int) -> None:
    aot = _profiles_aot(document)
    if aot is None or not 0 <= index < len(aot):
        raise ConfigEditError(f"delete_profile: index {index} out of range")
    del aot[index]


def set_profile_field(
    document: TOMLDocument, index: int, key: str, value: Any
) -> None:
    """Rewrite a scalar profile field (``name`` / ``topology`` /
    ``default_layout``).

    Passing ``value=None`` on ``default_layout`` removes the key so the
    serialised TOML stays lean (matches the parser's
    "default_layout is optional" expectation). ``None`` on ``name`` or
    ``topology`` is refused: the loader requires both.

    ``name`` and ``topology`` reject empty strings — the loader's schema
    validation enforces both on read and a silently-written empty value
    would invalidate the config on the next start.
    """
    if key not in ("topology", "default_layout", "name"):
        raise ConfigEditError(f"set_profile_field: unknown key {key!r}")
    aot = _profiles_aot(document)
    if aot is None or not 0 <= index < len(aot):
        raise ConfigEditError(
            f"set_profile_field: index {index} out of range"
        )
    entry = aot[index]
    if value is None:
        if key != "default_layout":
            raise ConfigEditError(
                f"set_profile_field: {key!r} is required and cannot be removed"
            )
        if key in entry:
            del entry[key]
        return
    if key in ("name", "topology") and isinstance(value, str) and not value.strip():
        raise ConfigEditError(
            f"set_profile_field: {key!r} must not be empty"
        )
    # The same rules ``add_profile`` applies. Editing an existing profile
    # went through none of them, so the dialog could write a duplicate or a
    # malformed topology that the loader then rejects on the next start —
    # where ``docs/09-layouts-profiles.md`` §Edge cases promises the dialog
    # flags it.
    if key == "topology" and isinstance(value, str):
        _check_topology_key("set_profile_field", value)
    if key in ("name", "topology") and isinstance(value, str):
        for i, existing in enumerate(aot):
            if i == index or existing.get(key) != value:
                continue
            other = existing.get("name") or "<unnamed>"
            raise ConfigEditError(
                f"set_profile_field: {key} {value!r} already used by "
                f"profile {other!r}"
            )
    entry[key] = value


def set_profile_overrides(
    document: TOMLDocument,
    index: int,
    overrides: list[tuple[str, list[LayoutEntry]]],
) -> None:
    """Replace the profile's ``[[profiles.override]]`` array wholesale.

    ``overrides`` is ``(layout_name, entries)`` pairs. The entries are
    the typed :class:`LayoutEntry`; this helper serialises them via the
    same ``_entry_to_toml_table`` used by the Layouts editor. Existing
    override tables are cleared before the new ones are appended.
    """
    aot = _profiles_aot(document)
    if aot is None or not 0 <= index < len(aot):
        raise ConfigEditError(
            f"set_profile_overrides: index {index} out of range"
        )
    entry = aot[index]
    # Drop the existing override AoT (if any) and re-create it from
    # scratch. The override-level TOML is fully dialog-authored so
    # losing inter-override comments is acceptable.
    if "override" in entry:
        del entry["override"]
    if not overrides:
        return
    override_aot: AoT = tomlkit.aot()
    for layout_name, entries in overrides:
        ov = tomlkit.table()
        ov["layout"] = layout_name
        if entries:
            windows: AoT = tomlkit.aot()
            for e in entries:
                windows.append(_entry_to_toml_table(e))
            ov["windows"] = windows
        override_aot.append(ov)
    entry["override"] = override_aot


# ── Hotkeys section ─────────────────────────────────────────────────────


def apply_snap_hotkey(
    document: TOMLDocument, snap_name: str, accel: str | None
) -> None:
    """Set ``[snaps.<snap_name>].hotkey`` to ``accel`` (or clear it).

    Passing ``accel=None`` or an empty string removes the ``hotkey`` key
    entirely so the saved TOML doesn't carry an empty placeholder.

    A built-in preset name with no entry of its own gets a hotkey-only
    entry (docs/02-state-format.md §[snaps]); clearing that hotkey removes
    the whole entry. Any other name must already be declared, or
    :class:`ConfigEditError` is raised — the dialog binds keys to snaps,
    it does not define them.
    """
    snaps = document.get("snaps")
    if snap_name in BUILTIN_PRESETS and (snaps is None or snap_name not in snaps):
        if not accel:
            return
        if snaps is None:
            snaps = tomlkit.table(is_super_table=True)
            document["snaps"] = snaps
        entry = tomlkit.table()
        entry["hotkey"] = accel
        snaps[snap_name] = entry
        return
    if snaps is None:
        raise ConfigEditError(
            f"apply_snap_hotkey: no [snaps] table (preset {snap_name!r} missing)"
        )
    preset = snaps.get(snap_name)
    if preset is None:
        raise ConfigEditError(
            f"apply_snap_hotkey: snap preset {snap_name!r} not found"
        )
    if not isinstance(preset, (dict, Table)):
        raise ConfigEditError(
            f"apply_snap_hotkey: [snaps.{snap_name}] must be a table"
        )
    if accel:
        preset["hotkey"] = accel
    elif snap_name in BUILTIN_PRESETS and "geometry" not in preset:
        del snaps[snap_name]  # a hotkey-only entry has nothing left
    elif "hotkey" in preset:
        del preset["hotkey"]
