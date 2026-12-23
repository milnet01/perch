"""Tests for :mod:`perch.core.layouts`."""

from __future__ import annotations

import pytest
import tomlkit

from perch.backend.types import (
    Geometry,
    OutputInfo,
    WindowInfo,
    WindowState,
    WindowType,
)
from perch.config.edit import add_layout, add_layout_entry
from perch.core.actions import (
    ApplyAction,
    PercentGeometry,
    PresetGeometry,
)
from perch.core.layouts import (
    Layout,
    LayoutEntry,
    LayoutValidationError,
    capture_entries,
    parse_layouts,
)
from perch.core.matching import MatchPattern


def test_parse_minimal_layout() -> None:
    layouts = parse_layouts(
        {"coding": {"description": "Editor + browser"}}
    )
    assert layouts["coding"].name == "coding"
    assert layouts["coding"].description == "Editor + browser"
    assert layouts["coding"].windows == ()


def test_parse_layout_with_windows() -> None:
    layouts = parse_layouts(
        {
            "coding": {
                "description": "Editor + browser",
                "windows": [
                    {
                        "match": {"app_id": "code"},
                        "geometry": {
                            "x": "0%", "y": "0%", "w": "60%", "h": "100%",
                            "monitor": "primary",
                        },
                    },
                    {
                        "match": {"app_id": "firefox"},
                        "geometry": "maximize",
                        "monitor": "HDMI-1",
                    },
                ],
            }
        }
    )
    entries = layouts["coding"].windows
    assert len(entries) == 2
    assert entries[0].match.app_id == "code"
    geometry = entries[0].apply.geometry
    assert isinstance(geometry, PercentGeometry)
    assert (
        geometry.x_pct, geometry.y_pct, geometry.w_pct, geometry.h_pct
    ) == pytest.approx(
        (0.0, 0.0, 0.6, 1.0)
    )
    assert entries[0].apply.monitor == "primary"
    assert entries[1].apply.geometry == PresetGeometry(name="maximize")
    assert entries[1].apply.monitor == "HDMI-1"


def test_layout_empty_name_rejected() -> None:
    with pytest.raises(LayoutValidationError, match="must not be empty"):
        parse_layouts({"": {"description": "x"}})


def test_layout_non_table_rejected() -> None:
    with pytest.raises(LayoutValidationError, match="must be a table"):
        parse_layouts({"coding": "not a table"})


def test_layout_unknown_key_rejected() -> None:
    with pytest.raises(LayoutValidationError, match="unknown keys"):
        parse_layouts({"coding": {"description": "x", "bogus": True}})


def test_layout_non_string_description_rejected() -> None:
    with pytest.raises(LayoutValidationError, match="description must be a string"):
        parse_layouts({"coding": {"description": 42}})


def test_layout_windows_must_be_list() -> None:
    with pytest.raises(LayoutValidationError, match="array of tables"):
        parse_layouts({"coding": {"windows": "nope"}})


def test_layout_window_missing_match_rejected() -> None:
    with pytest.raises(LayoutValidationError, match="missing 'match'"):
        parse_layouts(
            {
                "coding": {
                    "windows": [{"geometry": "maximize"}],
                }
            }
        )


def test_layout_window_empty_match_rejected() -> None:
    with pytest.raises(LayoutValidationError, match="empty match"):
        parse_layouts(
            {
                "coding": {
                    "windows": [
                        {"match": {}, "geometry": "maximize"},
                    ],
                }
            }
        )


def test_layout_window_unknown_key_rejected() -> None:
    with pytest.raises(LayoutValidationError, match="unknown keys"):
        parse_layouts(
            {
                "coding": {
                    "windows": [
                        {
                            "match": {"app_id": "x"},
                            "geometry": "maximize",
                            "colour": "blue",
                        }
                    ],
                }
            }
        )


def test_layout_window_invalid_match_rewrapped() -> None:
    """``MatchValidationError`` from inside a layout window surfaces as
    :class:`LayoutValidationError` so callers have a single exception."""
    with pytest.raises(LayoutValidationError, match="not a valid regex"):
        parse_layouts(
            {
                "coding": {
                    "windows": [
                        {
                            "match": {"title": r"[unclosed"},
                            "geometry": "maximize",
                        }
                    ],
                }
            }
        )


def test_layout_window_contradictory_action_rewrapped() -> None:
    with pytest.raises(LayoutValidationError, match="contradiction"):
        parse_layouts(
            {
                "coding": {
                    "windows": [
                        {
                            "match": {"app_id": "x"},
                            "maximized": True,
                            "geometry": "maximize",
                        }
                    ],
                }
            }
        )


# ── with_overrides (profile override merging) ──────────────────────────────
def _entry(app_id: str, preset: str) -> LayoutEntry:
    return LayoutEntry(
        match=MatchPattern(app_id=app_id),
        apply=ApplyAction(geometry=PresetGeometry(name=preset)),
    )


def test_with_overrides_empty_is_identity() -> None:
    layout = Layout(name="coding", windows=(_entry("code", "left-half"),))
    assert layout.with_overrides(()) is layout


def test_with_overrides_replaces_matching_base_entry() -> None:
    base = Layout(
        name="coding",
        windows=(
            _entry("code", "left-half"),
            _entry("firefox", "right-half"),
        ),
    )
    override = _entry("code", "maximize")
    merged = base.with_overrides((override,))

    # `code` entry replaced, `firefox` untouched.
    assert merged.windows[0].apply.geometry == PresetGeometry(name="maximize")
    assert merged.windows[1].apply.geometry == PresetGeometry(name="right-half")


def test_with_overrides_appends_unmatched_entries() -> None:
    base = Layout(name="coding", windows=(_entry("code", "left-half"),))
    new_entry = _entry("konsole", "bottom-half")
    merged = base.with_overrides((new_entry,))
    assert len(merged.windows) == 2
    assert merged.windows[1].match.app_id == "konsole"


def test_with_overrides_preserves_name_and_description() -> None:
    base = Layout(
        name="coding",
        description="editor + browser",
        windows=(_entry("code", "left-half"),),
    )
    merged = base.with_overrides((_entry("code", "maximize"),))
    assert merged.name == "coding"
    assert merged.description == "editor + browser"


def test_with_overrides_match_compared_by_signature_not_identity() -> None:
    """Two ``MatchPattern`` s with identical source shape must compare equal
    for override purposes, even though their compiled regexes don't."""
    from perch.core.matching import parse_match

    base_match = parse_match({"app_id": "code", "title": r"main"}, "x")
    override_match = parse_match({"app_id": "code", "title": r"main"}, "y")

    base = Layout(
        name="l",
        windows=(LayoutEntry(
            match=base_match,
            apply=ApplyAction(geometry=PresetGeometry(name="left-half")),
        ),),
    )
    override = LayoutEntry(
        match=override_match,
        apply=ApplyAction(geometry=PresetGeometry(name="maximize")),
    )
    merged = base.with_overrides((override,))
    assert len(merged.windows) == 1
    assert merged.windows[0].apply.geometry == PresetGeometry(name="maximize")


# ── docs/09 §"Save current as layout" (PERC-0109) ─────────────────────────


def _output(name: str, x: int, w: int, h: int) -> OutputInfo:
    return OutputInfo(
        name=name,
        geometry=Geometry(x, 0, w, h),
        work_area=Geometry(x, 0, w, h),
        scale=1.0,
        refresh_mhz=60000,
        is_primary=x == 0,
        is_connected=True,
    )


_OUTPUTS = (_output("DP-1", 0, 2000, 1000), _output("HDMI-1", 2000, 1200, 900))


def _open(
    wid: str,
    app_id: str,
    geometry: Geometry,
    *,
    monitor: str = "DP-1",
    wm_class: str | None = None,
    state: WindowState = WindowState.NORMAL,
) -> WindowInfo:
    return WindowInfo(
        id=wid,
        app_id=app_id,
        wm_class=app_id if wm_class is None else wm_class,
        title=wid,
        pid=None,
        type=WindowType.NORMAL,
        state=state,
        geometry=geometry,
        monitor=monitor,
        desktop=0,
    )


def test_capture_records_each_window_as_a_share_of_its_monitor() -> None:
    entries = capture_entries(
        [
            _open("a", "code", Geometry(0, 0, 1000, 500)),
            _open("b", "firefox", Geometry(2400, 300, 800, 600), monitor="HDMI-1"),
        ],
        _OUTPUTS,
    )
    assert entries == (
        LayoutEntry(
            match=MatchPattern(app_id="code"),
            apply=ApplyAction(
                geometry=PercentGeometry(0.0, 0.0, 0.5, 0.5),
                monitor="DP-1",
                maximized=False,
            ),
        ),
        LayoutEntry(
            match=MatchPattern(app_id="firefox"),
            apply=ApplyAction(
                # As config.toml's "33.33%" and "66.67%" read back.
                geometry=PercentGeometry(33.33 / 100, 33.33 / 100, 66.67 / 100, 66.67 / 100),
                monitor="HDMI-1",
                maximized=False,
            ),
        ),
    )


def test_capture_keeps_the_first_window_of_each_app() -> None:
    """Two entries with one match would both go to the same window."""
    entries = capture_entries(
        [
            _open("a", "konsole", Geometry(0, 0, 1000, 500)),
            _open("b", "konsole", Geometry(1000, 500, 1000, 500)),
        ],
        _OUTPUTS,
    )
    assert len(entries) == 1
    assert entries[0].apply.geometry == PercentGeometry(0.0, 0.0, 0.5, 0.5)


def test_capture_matches_by_wm_class_when_there_is_no_app_id() -> None:
    entries = capture_entries(
        [
            _open("a", "", Geometry(0, 0, 1000, 500), wm_class="xterm"),
            _open("b", "", Geometry(0, 0, 1000, 500), wm_class=""),
        ],
        _OUTPUTS,
    )
    assert [e.match for e in entries] == [MatchPattern(wm_class="xterm")]


def test_capture_saves_a_maximized_window_as_maximized() -> None:
    entries = capture_entries(
        [_open("a", "code", Geometry(0, 0, 2000, 1000), state=WindowState.MAXIMIZED)],
        _OUTPUTS,
    )
    assert entries[0].apply == ApplyAction(monitor="DP-1", maximized=True)


def test_capture_skips_a_window_on_an_unknown_monitor() -> None:
    entries = capture_entries(
        [_open("a", "code", Geometry(0, 0, 100, 100), monitor="gone")], _OUTPUTS
    )
    assert entries == ()


def test_capture_keeps_a_part_off_screen_window_inside_its_monitor() -> None:
    entries = capture_entries(
        [_open("a", "code", Geometry(-200, 900, 2400, 300))], _OUTPUTS
    )
    assert entries[0].apply.geometry == PercentGeometry(0.0, 0.9, 1.0, 0.3)


def test_captured_entries_survive_a_save_and_reload() -> None:
    entries = capture_entries(
        [
            _open("a", "code", Geometry(0, 0, 1000, 500)),
            _open("b", "firefox", Geometry(2400, 300, 800, 600), monitor="HDMI-1"),
            _open("c", "kate", Geometry(0, 0, 1, 1), state=WindowState.MAXIMIZED),
        ],
        _OUTPUTS,
    )
    document = tomlkit.document()
    add_layout(document, "saved")
    for entry in entries:
        add_layout_entry(document, "saved", entry)
    reloaded = tomlkit.parse(tomlkit.dumps(document)).unwrap()
    assert parse_layouts(reloaded["layouts"])["saved"].windows == entries
