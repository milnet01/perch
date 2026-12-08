"""Reusable config-dialog widgets.

Each widget round-trips through a typed core dataclass:

* :class:`~perch.ui.widgets.apply_editor.ApplyEditor` —
  :class:`~perch.core.actions.ApplyAction` (placement, monitor, desktop,
  maximized)
* :class:`~perch.ui.widgets.match_editor.MatchEditor` —
  :class:`~perch.core.matching.MatchPattern`
* :class:`~perch.ui.widgets.geometry_editor.GeometryEditor` —
  :class:`~perch.core.actions.GeometryExpr`
  (absolute / percent / preset variants)
* :class:`~perch.ui.widgets.key_capture.HotkeyEdit` — a single-chord
  :class:`PySide6.QtGui.QKeySequence` in Portable Text form.

Hosting dialogs read each value when they need it (on accept or at
commit); a ``value()`` that cannot compose one raises
:class:`~perch.ui.widgets.validation.FieldError`. See ``docs/08-ui.md`` §Rules,
§Hotkeys, §Key-capture widget for the UI spec.
"""

from __future__ import annotations

from .apply_editor import ApplyEditor
from .geometry_editor import GeometryEditor
from .key_capture import HotkeyEdit
from .match_editor import MatchEditor
from .validation import FieldError, mark_field

__all__ = [
    "ApplyEditor",
    "FieldError",
    "GeometryEditor",
    "HotkeyEdit",
    "MatchEditor",
    "mark_field",
]
