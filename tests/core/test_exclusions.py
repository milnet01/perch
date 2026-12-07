"""Tests for :mod:`perch.core.exclusions`."""

from __future__ import annotations

from dataclasses import replace

import pytest

from perch.backend.types import Geometry, WindowInfo, WindowState, WindowType
from perch.core.exclusions import (
    BUILTIN_EXCLUDED_TYPES,
    ExclusionValidationError,
    exclusion_for_window,
    is_builtin_excluded,
    is_user_excluded,
    parse_user_exclusions,
)
from perch.core.matching import MatchPattern


def _w(type_: WindowType) -> WindowInfo:
    return WindowInfo(
        id="w",
        app_id="plasmashell",
        wm_class="plasmashell",
        title="",
        pid=10,
        type=type_,
        state=WindowState.NORMAL,
        geometry=Geometry(0, 0, 100, 100),
        monitor="DP-1",
        desktop=0,
    )


def test_builtin_covers_system_surfaces_menus_and_splash() -> None:
    assert frozenset(
        {WindowType.DESKTOP, WindowType.DOCK, WindowType.MENU, WindowType.SPLASH}
    ) == BUILTIN_EXCLUDED_TYPES


def test_is_builtin_excluded_positive() -> None:
    assert is_builtin_excluded(_w(WindowType.DESKTOP))
    assert is_builtin_excluded(_w(WindowType.DOCK))
    assert is_builtin_excluded(_w(WindowType.MENU))
    assert is_builtin_excluded(_w(WindowType.SPLASH))


def test_is_builtin_excluded_negative() -> None:
    assert not is_builtin_excluded(_w(WindowType.NORMAL))
    assert not is_builtin_excluded(_w(WindowType.DIALOG))


def test_parse_user_exclusions_happy_path() -> None:
    patterns = parse_user_exclusions(
        [
            {"app_id": "plasmashell"},
            {"wm_class": "Plasma*", "type": "splash"},
        ]
    )
    assert len(patterns) == 2
    assert patterns[0].app_id == "plasmashell"
    assert patterns[1].wm_class == "Plasma*"
    assert patterns[1].types == (WindowType.SPLASH,)


def test_parse_user_exclusions_rejects_empty_pattern() -> None:
    """An empty pattern would silently exclude every window."""
    with pytest.raises(ExclusionValidationError, match="at least one match field"):
        parse_user_exclusions([{}])


def test_parse_user_exclusions_rejects_bad_field() -> None:
    with pytest.raises(ExclusionValidationError, match="unknown keys"):
        parse_user_exclusions([{"app_id": "x", "bogus": True}])


def test_is_user_excluded_matches_any() -> None:
    patterns = parse_user_exclusions(
        # The window is plasmashell, and its pattern is second, so checking
        # only the first pattern fails.
        [{"app_id": "firefox"}, {"app_id": "plasmashell"}]
    )
    window = _w(WindowType.NORMAL)
    assert is_user_excluded(window, patterns)


def test_is_user_excluded_no_match() -> None:
    patterns = parse_user_exclusions([{"app_id": "konsole"}])
    window = _w(WindowType.NORMAL)
    assert not is_user_excluded(window, patterns)


# ── exclusion_for_window (PERC-0043) ──────────────────────────────────────
def _named(app_id: str, wm_class: str) -> WindowInfo:
    return replace(_w(WindowType.NORMAL), app_id=app_id, wm_class=wm_class)


def test_exclusion_for_window_prefers_app_id() -> None:
    window = _named("org.kde.dolphin", "dolphin")
    pattern = exclusion_for_window(window)
    assert pattern == MatchPattern(app_id="org.kde.dolphin")
    assert is_user_excluded(window, [pattern])


def test_exclusion_for_window_falls_back_to_wm_class() -> None:
    assert exclusion_for_window(_named("", "Gimp")) == MatchPattern(wm_class="Gimp")


def test_exclusion_for_window_without_a_name_is_none() -> None:
    assert exclusion_for_window(_named("", "")) is None


def test_exclusion_for_window_matches_glob_characters_literally() -> None:
    window = _named("weird[1]*?", "")
    pattern = exclusion_for_window(window)
    assert pattern is not None
    assert is_user_excluded(window, [pattern])
    assert not is_user_excluded(_named("weird1xx", ""), [pattern])
