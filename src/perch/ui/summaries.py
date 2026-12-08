"""One-line summaries of a match pattern and an apply action.

The Settings tables (Rules, Layouts entries, profile overrides, Exclusions)
show a rule's or entry's match and effect through these, so a value reads
the same in every table.
"""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from perch.core.actions import (
    AbsoluteGeometry,
    ApplyAction,
    GeometryExpr,
    PercentGeometry,
    PresetGeometry,
)
from perch.core.matching import MatchPattern


def summarise_match(pattern: MatchPattern) -> str:
    """One-line summary of a ``MatchPattern``.

    The one copy: the Rules, Layouts and Exclusions tables all render
    through it, so the same value reads the same everywhere.
    """
    parts: list[str] = []
    if pattern.catch_all:
        parts.append("catch_all")
    if pattern.app_id is not None:
        parts.append(f"app_id={pattern.app_id}")
    if pattern.wm_class is not None:
        parts.append(f"wm_class={pattern.wm_class}")
    if pattern.title is not None:
        parts.append(f"title=~{pattern.title.pattern}")
    if pattern.pid is not None:
        parts.append(f"pid={pattern.pid}")
    if pattern.types:
        parts.append("type=" + ",".join(t.value for t in pattern.types))
    return " ".join(parts) or QCoreApplication.translate(
        "perch.ui.summaries", "<empty>"
    )


def _summarise_geometry(expr: GeometryExpr) -> str:
    if isinstance(expr, AbsoluteGeometry):
        return f"{expr.w}x{expr.h}+{expr.x},{expr.y}"
    if isinstance(expr, PercentGeometry):
        return (
            f"{expr.w_pct * 100:.0f}%x{expr.h_pct * 100:.0f}%"
            f"+{expr.x_pct * 100:.0f}%,{expr.y_pct * 100:.0f}%"
        )
    if isinstance(expr, PresetGeometry):
        return f"preset:{expr.name}"
    # CenterKeepSize — spelled as the built-in preset that expands to it.
    return "center-in-place"


def summarise_apply(action: ApplyAction) -> str:
    """One-line summary of an ``ApplyAction`` — see :func:`summarise_match`."""
    parts: list[str] = []
    if action.geometry is not None:
        parts.append(_summarise_geometry(action.geometry))
    if action.snap is not None:
        parts.append(f"snap={action.snap}")
    if action.monitor is not None:
        parts.append(f"monitor={action.monitor}")
    if action.desktop is not None:
        parts.append(f"desktop={action.desktop}")
    if action.maximized is True:
        parts.append("maximized")
    elif action.maximized is False:
        parts.append("unmaximize")
    return " ".join(parts) or QCoreApplication.translate(
        "perch.ui.summaries", "<no-op>"
    )


__all__ = ["summarise_apply", "summarise_match"]
