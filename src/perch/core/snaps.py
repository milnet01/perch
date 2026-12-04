"""Snap presets — named geometries with optional global hotkeys.

Spec in ``docs/02-state-format.md`` §``[snaps]``. Built-in presets live in
:data:`perch.core.actions.BUILTIN_PRESETS`; user-defined presets parsed
here extend (and can shadow) those names at apply time.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .actions import (
    BUILTIN_PRESETS,
    ActionValidationError,
    GeometryExpr,
    MonitorSpec,
    parse_geometry_dict,
    parse_monitor,
)
from .matching import opt_str


class SnapValidationError(ValueError):
    """Raised when a ``[snaps."<name>"]`` table is malformed."""


@dataclass(frozen=True, slots=True)
class SnapPreset:
    name: str
    geometry: GeometryExpr
    monitor: MonitorSpec | None = None
    hotkey: str | None = None


def split_builtin_hotkeys(
    raw: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Take out the entries that only bind a hotkey to a built-in preset.

    ``[snaps."left-half"]`` holding just ``hotkey`` binds that key to the
    built-in left-half; the built-in keeps its own shape. Returns the
    remaining entries (for :func:`parse_snaps`) and ``{name: hotkey}``.
    """
    rest: dict[str, dict[str, Any]] = {}
    hotkeys: dict[str, str] = {}
    for name, entry in raw.items():
        if name in BUILTIN_PRESETS and isinstance(entry, dict) and "geometry" not in entry:
            prefix = f"[snaps.{name!r}]"
            unknown = set(entry) - {"hotkey"}
            if unknown:
                raise SnapValidationError(
                    f"{prefix}: unknown keys {sorted(unknown)!r} "
                    "(an entry without 'geometry' only binds a hotkey)"
                )
            hotkey = opt_str(entry, "hotkey", prefix, error=SnapValidationError)
            if not hotkey:
                raise SnapValidationError(f"{prefix}: missing 'geometry' or 'hotkey'")
            hotkeys[name] = hotkey
        else:
            rest[name] = entry
    return rest, hotkeys


def parse_snaps(raw: dict[str, dict[str, Any]]) -> dict[str, SnapPreset]:
    """Convert the raw ``[snaps]`` table-of-tables into typed presets."""
    out: dict[str, SnapPreset] = {}
    for name, entry in raw.items():
        prefix = f"[snaps.{name!r}]"
        if not isinstance(entry, dict):
            raise SnapValidationError(f"{prefix} must be a table")
        if not name:
            raise SnapValidationError("[snaps.<name>] key must not be empty")

        known = {"geometry", "hotkey"}
        unknown = set(entry.keys()) - known
        if unknown:
            raise SnapValidationError(
                f"{prefix}: unknown keys {sorted(unknown)!r}"
            )
        if "geometry" not in entry:
            raise SnapValidationError(f"{prefix}: missing 'geometry'")

        geom_raw = entry["geometry"]
        if not isinstance(geom_raw, dict):
            raise SnapValidationError(
                f"{prefix}.geometry must be a table "
                "(a snap preset is a concrete geometry, not a preset reference)"
            )
        # Peel monitor off the geometry table; snap presets keep it as a
        # first-class attribute so the UI can display "preset X targets
        # monitor Y".
        geom_dict = dict(geom_raw)
        monitor = geom_dict.pop("monitor", None)
        try:
            monitor_spec = parse_monitor(monitor, f"{prefix}.geometry.monitor")
            geometry = parse_geometry_dict(geom_dict, f"{prefix}.geometry")
        except ActionValidationError as exc:
            raise SnapValidationError(str(exc)) from exc

        hotkey = opt_str(entry, "hotkey", prefix, error=SnapValidationError)

        out[name] = SnapPreset(
            name=name,
            geometry=geometry,
            monitor=monitor_spec,
            hotkey=hotkey,
        )
    return out
