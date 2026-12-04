"""Profiles: per-topology activation of layouts and rule scoping.

Owns the :class:`Profile` dataclass, the canonical topology-key format
(``<output>:<w>x<h>@<x>,<y>`` segments sorted alphabetically and joined by
``;``), the TOML parser that turns raw ``[[profiles]]`` tables into typed
:class:`Profile` objects, and the first-match-wins activation rule.

Authoritative reference: ``docs/09-layouts-profiles.md``. What the key does
*not* include — refresh rate, scale, output serial — is documented there.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from perch.backend.types import OutputInfo

from .layouts import LayoutEntry, LayoutValidationError, parse_layout_window
from .matching import EmptyNameError, opt_str, skip_entry

TOPOLOGY_SEPARATOR = ";"

# Segment shape: ``<output-name>:<w>x<h>@<x>,<y>``. Output names follow
# compositor conventions (``DP-1``, ``eDP-1``, ``XWAYLAND0``, ``HDMI-2-1``).
_SEGMENT_RE = re.compile(r"^([A-Za-z0-9_\-]+):(\d+)x(\d+)@(-?\d+),(-?\d+)$")


class ProfileValidationError(ValueError):
    """Raised when a raw ``[[profiles]]`` table does not satisfy the schema."""


@dataclass(frozen=True, slots=True)
class ProfileOverride:
    """Per-profile tweak to a named layout.

    ``windows`` carries typed :class:`LayoutEntry` objects; the reducer
    calls :meth:`Layout.with_overrides` with them when activating the
    override's target layout under this profile.
    """

    layout: str
    windows: tuple[LayoutEntry, ...] = ()


@dataclass(frozen=True, slots=True)
class Profile:
    """A named topology → default-layout binding."""

    name: str
    topology: str
    default_layout: str | None = None
    overrides: tuple[ProfileOverride, ...] = field(default=())


def compute_topology_key(outputs: list[OutputInfo]) -> str:
    """Canonical topology key for a connected output set.

    Drops disconnected outputs, sorts the surviving segments as whole
    strings (so ``DP-1-1:…`` sorts before ``DP-1:…``), and joins with
    ``;``. Returns ``""`` for an empty topology (no outputs at all — a rare
    but legitimate state during KWin reconfigure races).
    """
    segments = sorted(
        f"{o.name}:{o.geometry.w}x{o.geometry.h}@{o.geometry.x},{o.geometry.y}"
        for o in outputs
        if o.is_connected
    )
    return TOPOLOGY_SEPARATOR.join(segments)


def profile_output_names(topology_key: str) -> list[str]:
    """Return the output names in ``topology_key`` order.

    Matches the segment sort used by :func:`compute_topology_key`, so
    integer monitor indices in rules (``monitor = 0``, ``monitor = 1``) map
    to the same output in the same topology on every evaluation.
    """
    if not topology_key:
        return []
    return [seg.split(":", 1)[0] for seg in topology_key.split(TOPOLOGY_SEPARATOR)]


def select_profile(
    profiles: list[Profile], topology_key: str
) -> Profile | None:
    """Return the first profile matching ``topology_key``, or ``None``.

    Duplicate-topology collisions are rejected at :func:`parse_profiles`
    time, so at runtime this scan is unambiguous.
    """
    if not topology_key:
        return None
    for p in profiles:
        if p.topology == topology_key:
            return p
    return None


def parse_profiles(
    raw: list[dict[str, Any]], warnings: list[str] | None = None
) -> list[Profile]:
    """Validate and convert ``[[profiles]]`` tables into :class:`Profile`.

    A profile with an empty ``default_layout`` is skipped, and a message
    naming it is appended to ``warnings``.
    """
    out: list[Profile] = []
    seen_names: set[str] = set()
    seen_topologies: dict[str, str] = {}

    for i, entry in enumerate(raw):
        prefix = f"[[profiles]][{i}]"
        try:
            profile = _parse_profile(entry, prefix)
        except EmptyNameError as exc:
            name = entry.get("name") if isinstance(entry, dict) else None
            skip_entry(warnings, f"{exc}; profile {name!r} is skipped")
            continue
        if profile.name in seen_names:
            raise ProfileValidationError(
                f"{prefix}: duplicate profile name {profile.name!r}"
            )
        seen_names.add(profile.name)
        if profile.topology in seen_topologies:
            raise ProfileValidationError(
                f"{prefix}.topology {profile.topology!r} already used by "
                f"profile {seen_topologies[profile.topology]!r}"
            )
        seen_topologies[profile.topology] = profile.name
        out.append(profile)

    return out


def _parse_profile(entry: dict[str, Any], prefix: str) -> Profile:
    _reject_unknown_keys(
        entry, {"name", "topology", "default_layout", "override"}, prefix
    )
    name = _require_str(entry, "name", prefix)
    topology = _require_str(entry, "topology", prefix)
    validate_topology_key(f"{prefix}.topology", topology)
    default_layout = opt_str(
        entry,
        "default_layout",
        prefix,
        error=ProfileValidationError,
        empty_error=EmptyNameError,
    )

    overrides_raw = entry.get("override", [])
    if not isinstance(overrides_raw, list):
        raise ProfileValidationError(
            f"{prefix}.override must be an array of tables"
        )
    overrides = tuple(
        _parse_override(f"{prefix}.override[{j}]", o)
        for j, o in enumerate(overrides_raw)
    )
    return Profile(
        name=name,
        topology=topology,
        default_layout=default_layout,
        overrides=overrides,
    )


def _parse_override(prefix: str, raw: Any) -> ProfileOverride:
    if not isinstance(raw, dict):
        raise ProfileValidationError(f"{prefix} must be a table")
    _reject_unknown_keys(raw, {"layout", "windows"}, prefix)
    layout = _require_str(raw, "layout", prefix)
    windows_raw = raw.get("windows", [])
    if not isinstance(windows_raw, list):
        raise ProfileValidationError(
            f"{prefix}.windows must be an array of tables"
        )
    entries: list[LayoutEntry] = []
    for j, w in enumerate(windows_raw):
        try:
            entries.append(parse_layout_window(f"{prefix}.windows[{j}]", w))
        except LayoutValidationError as exc:
            raise ProfileValidationError(str(exc)) from exc
    return ProfileOverride(layout=layout, windows=tuple(entries))


def _reject_unknown_keys(
    entry: dict[str, Any], known: set[str], prefix: str
) -> None:
    unknown = set(entry.keys()) - known
    if unknown:
        raise ProfileValidationError(
            f"{prefix}: unknown keys {sorted(unknown)!r}"
        )


def _require_str(entry: dict[str, Any], key: str, prefix: str) -> str:
    if key not in entry:
        raise ProfileValidationError(f"{prefix}: missing {key!r}")
    value = entry[key]
    if not isinstance(value, str):
        raise ProfileValidationError(
            f"{prefix}.{key} must be a string (got {type(value).__name__})"
        )
    if not value:
        raise ProfileValidationError(f"{prefix}.{key} must not be empty")
    return value


def validate_topology_key(prefix: str, key: str) -> None:
    """Raise :class:`ProfileValidationError` unless ``key`` is canonical.

    Public because the config-edit helpers validate a topology before
    writing it, and a second copy of this rule would be a second answer
    to what a topology key is.
    """
    segments = key.split(TOPOLOGY_SEPARATOR)
    if len(segments) != len(set(segments)):
        raise ProfileValidationError(
            f"{prefix} has duplicate segments: {key!r}"
        )
    expected = sorted(segments)
    if segments != expected:
        raise ProfileValidationError(
            f"{prefix} segments must be sorted alphabetically; "
            f"expected {TOPOLOGY_SEPARATOR.join(expected)!r}, got {key!r}"
        )
    for seg in segments:
        if not _SEGMENT_RE.match(seg):
            raise ProfileValidationError(
                f"{prefix} segment {seg!r} is malformed; "
                f"expected 'name:WxH@X,Y'"
            )
