"""UI → core intents.

Per ``docs/01-architecture.md`` §UI layer the UI never calls backend methods
directly — it emits typed intents that the core translates into reducer /
backend work. Keeping intents as a small frozen ADT means
:func:`perch.app._handle_intent` can match on them exhaustively (its
``assert_never`` makes a forgotten branch a mypy error) and
the tray / dialog tests can assert on the intent without touching a real
backend.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from perch.backend.types import WindowId, WindowInfo


@dataclass(frozen=True, slots=True)
class ActivateLayout:
    """Switch the active layout. ``name=None`` deactivates the current one."""

    name: str | None


@dataclass(frozen=True, slots=True)
class SaveCurrentLayout:
    """Capture the open windows as a new layout and open Settings → Layouts
    with it filled in (``docs/09-layouts-profiles.md`` §"Save current as
    layout")."""


@dataclass(frozen=True, slots=True)
class RevertLayout:
    """Put back the windows the last layout activation moved, and switch the
    layout off (``docs/09-layouts-profiles.md`` §Revert layout)."""


@dataclass(frozen=True, slots=True)
class SnapFocused:
    """Apply a snap preset (builtin or user-defined) to the focused window."""

    preset: str


@dataclass(frozen=True, slots=True)
class TogglePause:
    """Toggle the "Pause Perch" flag (middle-click / menu toggle).

    When paused, the reducer drops every placement decision — rules,
    layouts, and last-seen restore — so no window is moved automatically.
    Manual snap is unaffected (it bypasses the reducer). See
    ``docs/08-ui.md`` §Menu structure.
    """


@dataclass(frozen=True, slots=True)
class ReapplyRules:
    """Re-evaluate every known window under the current profile + layout."""


@dataclass(frozen=True, slots=True)
class OpenConfigDialog:
    """Open the config dialog. The section name preselects a sidebar row."""

    section: str | None = None


@dataclass(frozen=True, slots=True)
class ForgetWindow:
    """Drop the remembered position of the window's application
    (its last-seen entry in ``state.json``, keyed by identity)."""

    identity: str


@dataclass(frozen=True, slots=True)
class ExcludeWindow:
    """Add an exclusion for the window's application to ``config.toml``
    (by ``app_id``, or ``wm_class`` when it has none) and apply it at once."""

    window: WindowInfo


@dataclass(frozen=True, slots=True)
class ShowWindowInSettings:
    """Open the config dialog on the Windows section with this window selected."""

    window_id: WindowId


@dataclass(frozen=True, slots=True)
class OpenConfigFolder:
    """Reveal the XDG config directory in the user's file manager."""


@dataclass(frozen=True, slots=True)
class OpenUrl:
    """Open a URL in the user's browser.

    Under Flatpak this resolves to the ``org.freedesktop.portal.OpenURI``
    portal, which needs no extra manifest permission.
    """

    url: str


@dataclass(frozen=True, slots=True)
class SetUpExtension:
    """Open the dialog about Perch's GNOME Shell extension."""


@dataclass(frozen=True, slots=True)
class ShowAbout:
    """Open the About dialog."""


@dataclass(frozen=True, slots=True)
class Quit:
    """Shut Perch down cleanly."""


Intent = (
    ActivateLayout
    | SaveCurrentLayout
    | RevertLayout
    | SnapFocused
    | TogglePause
    | ReapplyRules
    | OpenConfigDialog
    | ForgetWindow
    | ExcludeWindow
    | ShowWindowInSettings
    | OpenConfigFolder
    | OpenUrl
    | SetUpExtension
    | ShowAbout
    | Quit
)
