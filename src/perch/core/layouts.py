"""Named layouts — ``[layouts.<name>]`` + ``[[layouts.<name>.windows]]``.

Spec in ``docs/09-layouts-profiles.md`` §Layouts. A layout is an ordered
list of (match, apply) pairs; when activated, the engine walks the list
top-to-bottom per window and the **last** matching entry wins — the
opposite of ``[[rules]]``, where the first does.

When several windows match one entry in an apply pass, the reducer gives
it to the focused one if it is among them, else to the first
(``docs/09-layouts-profiles.md`` §Apply semantics step 2).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from perch.backend.types import OutputInfo, WindowInfo, WindowState

from .actions import (
    ACTION_KEYS,
    ActionValidationError,
    ApplyAction,
    PercentGeometry,
    parse_action,
)
from .matching import (
    MatchPattern,
    MatchValidationError,
    match_signature,
    parse_match,
)


class LayoutValidationError(ValueError):
    """Raised when a ``[layouts.<name>]`` entry is malformed."""


@dataclass(frozen=True, slots=True)
class LayoutEntry:
    """One (match, apply) pair inside a layout."""

    match: MatchPattern
    apply: ApplyAction


@dataclass(frozen=True, slots=True)
class Layout:
    name: str
    description: str = ""
    windows: tuple[LayoutEntry, ...] = field(default=())

    def with_overrides(
        self, overrides: tuple[LayoutEntry, ...]
    ) -> Layout:
        """Return a new :class:`Layout` with ``overrides`` substituted in.

        Per ``docs/09-layouts-profiles.md`` §Per-profile overrides for
        layouts: each override entry replaces a base entry whose match
        compares equal (via :func:`match_signature`). Overrides whose
        match doesn't correspond to a base entry are appended at the end,
        so a profile can extend as well as replace.
        """
        if not overrides:
            return self
        by_sig = {match_signature(e.match): e for e in overrides}
        replaced_sigs: set[tuple[object, ...]] = set()
        merged: list[LayoutEntry] = []
        for entry in self.windows:
            sig = match_signature(entry.match)
            override = by_sig.get(sig)
            if override is not None:
                merged.append(override)
                replaced_sigs.add(sig)
            else:
                merged.append(entry)
        for override in overrides:
            if match_signature(override.match) not in replaced_sigs:
                merged.append(override)
        return Layout(
            name=self.name, description=self.description, windows=tuple(merged)
        )


def capture_entries(
    windows: Iterable[WindowInfo], outputs: Iterable[OutputInfo]
) -> tuple[LayoutEntry, ...]:
    """Layout entries that put ``windows`` back where they are now.

    ``docs/09-layouts-profiles.md`` §"Save current as layout": one entry per
    application, matched by ``app_id`` (``wm_class`` when it has none), for
    the first of its windows that is on a monitor in ``outputs``. Two
    entries with one match would both go to that window. Geometry is a
    share of the monitor's work area, so the layout survives a resolution
    change; a maximized window is saved as maximized, any other as not, so
    applying the layout un-maximizes it.
    A window with neither name is left out.
    """
    work_areas = {o.name: o.work_area for o in outputs}
    seen: set[MatchPattern] = set()
    entries: list[LayoutEntry] = []
    for window in windows:
        if window.app_id:
            match = MatchPattern(app_id=window.app_id)
        elif window.wm_class:
            match = MatchPattern(wm_class=window.wm_class)
        else:
            continue
        area = work_areas.get(window.monitor)
        if match in seen or area is None or area.w <= 0 or area.h <= 0:
            continue
        seen.add(match)
        if window.state is WindowState.MAXIMIZED:
            action = ApplyAction(monitor=window.monitor, maximized=True)
        else:
            g = window.geometry
            action = ApplyAction(
                geometry=PercentGeometry(
                    x_pct=_share(g.x - area.x, area.w),
                    y_pct=_share(g.y - area.y, area.h),
                    w_pct=_share(g.w, area.w),
                    h_pct=_share(g.h, area.h),
                ),
                monitor=window.monitor,
                maximized=False,
            )
        entries.append(LayoutEntry(match=match, apply=action))
    return tuple(entries)


def _share(part: int, whole: int) -> float:
    """``part`` as a fraction of ``whole``, kept within 0 to 1 and rounded to
    a hundredth of a percent, so config.toml reads ``33.33%``, not 18 digits.

    Computed as the config reader turns ``"33.33%"`` back into a fraction,
    so a saved layout reloads equal to the one captured.
    """
    return round(min(max(part / whole, 0.0), 1.0) * 100, 2) / 100


def parse_layouts(raw: dict[str, Any]) -> dict[str, Layout]:
    """Validate and convert ``[layouts.<name>]`` tables into :class:`Layout`."""
    out: dict[str, Layout] = {}
    for name, entry in raw.items():
        if not name:
            raise LayoutValidationError("[layouts.<name>] key must not be empty")
        prefix = f"[layouts.{name!r}]"
        if not isinstance(entry, dict):
            raise LayoutValidationError(f"{prefix} must be a table")

        known = {"description", "windows"}
        unknown = set(entry.keys()) - known
        if unknown:
            raise LayoutValidationError(
                f"{prefix}: unknown keys {sorted(unknown)!r}"
            )

        description = entry.get("description", "")
        if not isinstance(description, str):
            raise LayoutValidationError(
                f"{prefix}.description must be a string "
                f"(got {type(description).__name__})"
            )

        windows_raw = entry.get("windows", [])
        if not isinstance(windows_raw, list):
            raise LayoutValidationError(
                f"{prefix}.windows must be an array of tables"
            )
        windows = tuple(
            parse_layout_window(f"{prefix}.windows[{i}]", w)
            for i, w in enumerate(windows_raw)
        )

        out[name] = Layout(name=name, description=description, windows=windows)
    return out


def parse_layout_window(prefix: str, raw: Any) -> LayoutEntry:
    """Parse one ``{match, geometry/snap/monitor/desktop/maximized}`` table.

    Public because profile-override ``windows`` entries have the same shape
    (see :class:`perch.core.profiles.ProfileOverride`).
    """
    if not isinstance(raw, dict):
        raise LayoutValidationError(f"{prefix} must be a table")

    # A layout entry writes its action keys beside ``match``, with no
    # ``apply`` wrapper: that is the layout format in docs/09.
    unknown = set(raw.keys()) - {"match", *ACTION_KEYS}
    if unknown:
        raise LayoutValidationError(
            f"{prefix}: unknown keys {sorted(unknown)!r}"
        )

    if "match" not in raw:
        raise LayoutValidationError(f"{prefix}: missing 'match'")
    try:
        pattern = parse_match(raw["match"], f"{prefix}.match")
    except MatchValidationError as exc:
        raise LayoutValidationError(str(exc)) from exc
    if pattern.is_unscoped():
        raise LayoutValidationError(
            f"{prefix}.match: empty match blocks are rejected — set "
            "catch_all = true if you really want to match every unmatched window"
        )

    action_raw = {k: v for k, v in raw.items() if k in ACTION_KEYS}
    try:
        action = parse_action(action_raw, prefix)
    except ActionValidationError as exc:
        raise LayoutValidationError(str(exc)) from exc

    return LayoutEntry(match=pattern, apply=action)
