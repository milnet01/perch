"""Tests for the config-mutation helpers used by the dialog."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import tomlkit

from perch.config.edit import (
    ConfigEditError,
    add_exclusion,
    add_layout,
    add_layout_entry,
    add_rule,
    apply_general,
    apply_snap_hotkey,
    check_rule,
    delete_exclusion,
    delete_layout,
    delete_layout_entry,
    delete_rule,
    rename_layout,
    reorder_exclusions,
    reorder_layout_entries,
    reorder_rules,
    set_layout_description,
    update_layout_entry,
    update_rule,
)
from perch.config.loader import validate_text
from perch.core.actions import (
    AbsoluteGeometry,
    ApplyAction,
    PercentGeometry,
    PresetGeometry,
)
from perch.core.layouts import LayoutEntry
from perch.core.matching import MatchPattern
from perch.core.rules import Context, Rule

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
COMMENTED_CONFIG = FIXTURES / "commented_config.toml"


def _load_fixture() -> tomlkit.toml_document.TOMLDocument:
    return tomlkit.parse(COMMENTED_CONFIG.read_text(encoding="utf-8"))


def _coding_windows(doc: tomlkit.TOMLDocument) -> list[dict[str, Any]]:
    """The ``coding`` layout's entries as plain dicts."""
    return [w.unwrap() for w in doc["layouts"]["coding"]["windows"]]


# ── apply_general ───────────────────────────────────────────────────────


def test_apply_general_flips_toggles_and_preserves_comments() -> None:
    doc = _load_fixture()
    apply_general(
        doc,
        start_at_login=False,
        restore_on_open=False,
        notify_on_restore=True,
        theme="light",
        log_level="info",
        onboarding_completed=False,
    )
    out = tomlkit.dumps(doc)
    general = tomlkit.parse(out)["general"]
    assert (
        general["start_at_login"],
        general["restore_on_open"],
        general["notify_on_restore"],
        general["theme"],
    ) == (False, False, True, "light")
    assert "Top-of-file comment — must survive round-trip." in out
    assert "# Comment directly above [general]." in out
    assert "start_at_login    = false" in out or "start_at_login = false" in out
    assert 'theme             = "light"' in out or 'theme = "light"' in out
    # Inline comments on the edited keys survive tomlkit's in-place rewrite.
    assert "inline comment on start_at_login" in out
    assert "inline comment on theme" in out


def test_apply_general_rejects_unknown_theme() -> None:
    doc = _load_fixture()
    with pytest.raises(ConfigEditError):
        apply_general(
            doc,
            start_at_login=True,
            restore_on_open=True,
            notify_on_restore=False,
            theme="solarized",
            log_level="info",
            onboarding_completed=False,
        )


def test_apply_general_writes_and_checks_the_log_level() -> None:
    doc = tomlkit.parse("schema_version = 1\n")
    apply_general(
        doc,
        start_at_login=True,
        restore_on_open=True,
        notify_on_restore=False,
        theme="auto",
        log_level="debug",
        onboarding_completed=True,
    )
    assert doc["general"]["log_level"] == "debug"
    with pytest.raises(ConfigEditError):
        apply_general(
            doc,
            start_at_login=True,
            restore_on_open=True,
            notify_on_restore=False,
            theme="auto",
            log_level="trace",
            onboarding_completed=True,
        )


def test_apply_general_creates_section_when_absent() -> None:
    doc = tomlkit.parse("schema_version = 1\n")
    apply_general(
        doc,
        start_at_login=True,
        restore_on_open=False,
        notify_on_restore=True,
        theme="dark",
        log_level="info",
        onboarding_completed=True,
    )
    rendered = tomlkit.dumps(doc)
    assert "[general]" in rendered
    assert 'theme = "dark"' in rendered


# ── reorder_rules / delete_rule ─────────────────────────────────────────


def _two_rule_doc() -> tomlkit.toml_document.TOMLDocument:
    return tomlkit.parse(
        "# top comment\n"
        "schema_version = 1\n"
        "\n"
        "[[rules]]\n"
        'name = "first"\n'
        'match = { app_id = "firefox" }\n'
        'apply = { geometry = "maximize" }\n'
        "\n"
        "[[rules]]\n"
        'name = "second"\n'
        'match = { app_id = "konsole" }\n'
        'apply = { geometry = "left-half" }\n'
    )


def test_reorder_rules_swaps_entries() -> None:
    doc = _two_rule_doc()
    reorder_rules(doc, [1, 0])
    rules = doc.get("rules")
    assert rules is not None
    assert rules[0]["name"] == "second"
    assert rules[1]["name"] == "first"


def test_reorder_rules_rejects_invalid_permutation() -> None:
    doc = _two_rule_doc()
    with pytest.raises(ConfigEditError):
        reorder_rules(doc, [0, 0])
    with pytest.raises(ConfigEditError):
        reorder_rules(doc, [0, 1, 2])


def test_delete_rule_drops_entry_and_preserves_others() -> None:
    doc = _two_rule_doc()
    delete_rule(doc, 0)
    rules = doc.get("rules")
    assert rules is not None
    assert len(rules) == 1
    assert rules[0]["name"] == "second"


def test_delete_rule_rejects_out_of_range_index() -> None:
    doc = _two_rule_doc()
    with pytest.raises(ConfigEditError):
        delete_rule(doc, 5)


# ── reorder_exclusions / delete_exclusion ───────────────────────────────


def test_reorder_exclusions_swaps_entries() -> None:
    doc = _load_fixture()
    # fixture has two exclusion patterns.
    reorder_exclusions(doc, [1, 0])
    exclusions: Any = doc["exclusions"]
    patterns: Any = exclusions["patterns"]
    assert patterns[0]["wm_class"] == "Plasma*"
    assert patterns[1]["app_id"] == "plasmashell"


def test_delete_exclusion_drops_entry() -> None:
    doc = _load_fixture()
    delete_exclusion(doc, 0)  # drop the plasmashell entry
    exclusions: Any = doc["exclusions"]
    patterns = exclusions["patterns"]
    assert len(patterns) == 1
    assert patterns[0]["wm_class"] == "Plasma*"


def test_delete_exclusion_rejects_out_of_range_index() -> None:
    doc = _load_fixture()
    with pytest.raises(ConfigEditError):
        delete_exclusion(doc, 10)


def test_fixture_file_round_trips_after_edits() -> None:
    """Whole-doc round-trip: mutate + serialise + ensure comments survive."""
    doc = _load_fixture()
    apply_general(
        doc,
        start_at_login=False,
        restore_on_open=True,
        notify_on_restore=False,
        theme="auto",
        log_level="info",
        onboarding_completed=False,
    )
    delete_exclusion(doc, 0)
    out = tomlkit.dumps(doc)
    # Major comment anchors survive every operation above.
    assert "Top-of-file comment — must survive round-trip." in out
    assert "# Exclusions section — mid-document comment." in out
    assert "# Comment inside the snaps table." in out
    assert "# A representative rule." in out


# ── Layout mutators ─────────────────────────────────────────────────────


def _entry(app_id: str, preset: str) -> LayoutEntry:
    return LayoutEntry(
        match=MatchPattern(app_id=app_id),
        apply=ApplyAction(geometry=PresetGeometry(preset)),
    )


def test_add_layout_creates_new_table() -> None:
    doc = _load_fixture()
    add_layout(doc, "media", description="Media layout")
    out = tomlkit.dumps(doc)
    assert "[layouts.media]" in out
    assert 'description = "Media layout"' in out


def test_add_layout_rejects_duplicate() -> None:
    doc = _load_fixture()
    with pytest.raises(ConfigEditError):
        add_layout(doc, "coding")


def test_add_layout_rejects_empty_name() -> None:
    doc = _load_fixture()
    with pytest.raises(ConfigEditError):
        add_layout(doc, "   ")


def test_rename_layout_swaps_key_preserves_entries() -> None:
    doc = _load_fixture()
    rename_layout(doc, "coding", "dev")
    out = tomlkit.dumps(doc)
    assert "[layouts.dev]" in out
    assert "[layouts.coding]" not in out
    # The sub-table entry survives the rename.
    assert '"code"' in out or "'code'" in out


def test_rename_layout_rejects_missing_source() -> None:
    doc = _load_fixture()
    with pytest.raises(ConfigEditError):
        rename_layout(doc, "nope", "something")


def test_rename_layout_rejects_colliding_target() -> None:
    doc = _load_fixture()
    add_layout(doc, "dev")
    with pytest.raises(ConfigEditError):
        rename_layout(doc, "coding", "dev")


def test_delete_layout_removes_table() -> None:
    doc = _load_fixture()
    delete_layout(doc, "coding")
    out = tomlkit.dumps(doc)
    assert "[layouts.coding]" not in out


def test_set_layout_description_rewrites_in_place() -> None:
    doc = _load_fixture()
    set_layout_description(doc, "coding", "Two panes")
    out = tomlkit.dumps(doc)
    assert 'description = "Two panes"' in out


def test_add_layout_entry_appends() -> None:
    doc = _load_fixture()
    add_layout_entry(doc, "coding", _entry("firefox", "right-half"))
    windows = _coding_windows(doc)
    assert len(windows) == 2
    assert windows[-1]["match"] == {"app_id": "firefox"}
    assert "right-half" in tomlkit.dumps(doc)


def test_update_layout_entry_replaces_at_index() -> None:
    doc = _load_fixture()
    update_layout_entry(doc, "coding", 0, _entry("neovim", "left-half"))
    # Replaced, not appended: the one entry is the new one.
    assert [w["match"] for w in _coding_windows(doc)] == [{"app_id": "neovim"}]
    assert "left-half" in tomlkit.dumps(doc)


def test_update_layout_entry_rejects_out_of_range() -> None:
    doc = _load_fixture()
    with pytest.raises(ConfigEditError):
        update_layout_entry(doc, "coding", 99, _entry("x", "maximize"))


def test_delete_layout_entry_removes_at_index() -> None:
    doc = _load_fixture()
    add_layout_entry(doc, "coding", _entry("zzz-added-then-deleted", "right-half"))
    delete_layout_entry(doc, "coding", 1)
    out = tomlkit.dumps(doc)
    assert "zzz-added-then-deleted" not in out


def test_reorder_layout_entries_respects_permutation() -> None:
    doc = _load_fixture()
    add_layout_entry(doc, "coding", _entry("firefox", "right-half"))
    add_layout_entry(doc, "coding", _entry("konsole", "bottom-half"))
    reorder_layout_entries(doc, "coding", [2, 0, 1])
    order = [w["match"]["app_id"] for w in _coding_windows(doc)]
    assert order == ["konsole", "code", "firefox"]


def test_reorder_layout_entries_rejects_bad_permutation() -> None:
    doc = _load_fixture()
    with pytest.raises(ConfigEditError):
        reorder_layout_entries(doc, "coding", [0, 0])


def test_layout_entry_with_percent_geometry_roundtrips() -> None:
    doc = _load_fixture()
    add_layout_entry(
        doc,
        "coding",
        LayoutEntry(
            match=MatchPattern(wm_class="Emacs"),
            apply=ApplyAction(
                geometry=PercentGeometry(0.0, 0.0, 0.5, 1.0),
                monitor="primary",
            ),
        ),
    )
    # The fixture already says "primary" elsewhere; check the new entry.
    added = _coding_windows(doc)[-1]
    assert added["match"] == {"wm_class": "Emacs"}
    assert added["geometry"]["w"] == "50%"
    assert added["monitor"] == "primary"


def test_layout_entry_with_absolute_geometry_roundtrips() -> None:
    doc = _load_fixture()
    add_layout_entry(
        doc,
        "coding",
        LayoutEntry(
            match=MatchPattern(app_id="term"),
            apply=ApplyAction(
                geometry=AbsoluteGeometry(x=10, y=20, w=800, h=600),
            ),
        ),
    )
    out = tomlkit.dumps(doc)
    assert '"term"' in out or "'term'" in out
    assert "800" in out
    assert "600" in out


# ── apply_snap_hotkey ───────────────────────────────────────────────────


def test_apply_snap_hotkey_sets_new_binding() -> None:
    doc = _load_fixture()
    apply_snap_hotkey(doc, "center-60", "Meta+Shift+C")
    out = tomlkit.dumps(doc)
    assert 'hotkey   = "Meta+Shift+C"' in out or '"Meta+Shift+C"' in out


def test_apply_snap_hotkey_none_removes_key() -> None:
    doc = _load_fixture()
    apply_snap_hotkey(doc, "center-60", None)
    out = tomlkit.dumps(doc)
    assert "hotkey" not in out.split("[snaps.\"center-60\"]")[1].split("[")[0]


def test_apply_snap_hotkey_missing_snap_raises() -> None:
    doc = _load_fixture()
    with pytest.raises(ConfigEditError):
        apply_snap_hotkey(doc, "no-such-snap", "Meta+X")


def test_apply_snap_hotkey_on_a_built_in_writes_a_hotkey_only_entry() -> None:
    from perch.config.schema import validate

    doc = tomlkit.parse("schema_version = 1\n")
    apply_snap_hotkey(doc, "left-half", "Meta+Left")
    assert validate(doc.unwrap()).builtin_hotkeys == {"left-half": "Meta+Left"}
    apply_snap_hotkey(doc, "left-half", None)
    assert "left-half" not in doc.get("snaps", {})


# ── Profile mutators ────────────────────────────────────────────────────


def _profile_doc() -> tomlkit.toml_document.TOMLDocument:
    return tomlkit.parse(
        "schema_version = 1\n"
        "\n"
        "[[profiles]]\n"
        'name = "Laptop only"\n'
        'topology = "eDP-1:1920x1200@0,0"\n'
        'default_layout = "coding"\n'
    )


def test_add_profile_appends_new_table() -> None:
    doc = _profile_doc()
    from perch.config.edit import add_profile

    add_profile(doc, name="Docked", topology="DP-1:1920x1080@0,0")
    out = tomlkit.dumps(doc)
    assert "Docked" in out
    assert "DP-1" in out


def test_add_profile_rejects_duplicate_name() -> None:
    doc = _profile_doc()
    from perch.config.edit import add_profile

    with pytest.raises(ConfigEditError):
        add_profile(doc, name="Laptop only", topology="DP-1:1920x1080@0,0")


def test_add_profile_rejects_duplicate_topology() -> None:
    doc = _profile_doc()
    from perch.config.edit import add_profile

    with pytest.raises(ConfigEditError):
        add_profile(
            doc, name="Second", topology="eDP-1:1920x1200@0,0"
        )


def test_renaming_a_profile_changes_its_name_in_place() -> None:
    doc = _profile_doc()
    from perch.config.edit import set_profile_field

    set_profile_field(doc, 0, "name", "Mobile")
    out = tomlkit.dumps(doc)
    assert "Mobile" in out
    assert "Laptop only" not in out


def test_delete_profile_drops_array_entry() -> None:
    doc = _profile_doc()
    from perch.config.edit import add_profile, delete_profile

    add_profile(doc, name="Docked", topology="DP-1:1920x1080@0,0")
    delete_profile(doc, 0)  # drop the laptop entry
    out = tomlkit.dumps(doc)
    assert "Laptop only" not in out
    assert "Docked" in out


def test_set_profile_field_rewrites_topology() -> None:
    doc = _profile_doc()
    from perch.config.edit import set_profile_field

    set_profile_field(doc, 0, "topology", "HDMI-1:2560x1440@0,0")
    out = tomlkit.dumps(doc)
    assert "HDMI-1" in out
    assert "eDP-1" not in out


def test_set_profile_field_none_removes_default_layout() -> None:
    doc = _profile_doc()
    from perch.config.edit import set_profile_field

    set_profile_field(doc, 0, "default_layout", None)
    out = tomlkit.dumps(doc)
    assert "default_layout" not in out


def test_set_profile_overrides_replaces_wholesale() -> None:
    doc = _profile_doc()
    from perch.config.edit import set_profile_overrides

    set_profile_overrides(
        doc,
        0,
        [
            (
                "coding",
                [
                    LayoutEntry(
                        match=MatchPattern(app_id="code"),
                        apply=ApplyAction(
                            geometry=PresetGeometry("maximize"),
                            monitor="DP-1",
                        ),
                    ),
                ],
            ),
        ],
    )
    out = tomlkit.dumps(doc)
    assert "[[profiles.override]]" in out
    assert "maximize" in out
    assert "DP-1" in out


def test_set_profile_overrides_empty_clears_the_array() -> None:
    doc = _profile_doc()
    from perch.config.edit import set_profile_overrides

    # First add something.
    set_profile_overrides(
        doc,
        0,
        [("coding", [LayoutEntry(MatchPattern(app_id="code"),
                                  ApplyAction(geometry=PresetGeometry("maximize")))])],
    )
    # Then clear it.
    set_profile_overrides(doc, 0, [])
    out = tomlkit.dumps(doc)
    assert "[[profiles.override]]" not in out


# ── set_profile_field validates what add_profile validates ───────────────


def _two_profile_doc() -> tomlkit.toml_document.TOMLDocument:
    doc = _profile_doc()
    from perch.config.edit import add_profile

    add_profile(doc, name="Docked", topology="DP-1:2560x1440@0,0")
    return doc


def test_set_profile_field_rejects_a_duplicate_name() -> None:
    """docs/09 §Edge cases: the dialog flags a collision.

    Editing an existing profile went through none of add_profile's checks,
    so the dialog could write a config the loader then refuses on the next
    start — with nothing said at the time.
    """
    from perch.config.edit import set_profile_field

    doc = _two_profile_doc()
    with pytest.raises(ConfigEditError, match="already used"):
        set_profile_field(doc, 1, "name", "Laptop only")


def test_set_profile_field_rejects_a_duplicate_topology() -> None:
    from perch.config.edit import set_profile_field

    doc = _two_profile_doc()
    with pytest.raises(ConfigEditError, match="already used"):
        set_profile_field(doc, 1, "topology", "eDP-1:1920x1200@0,0")


def test_set_profile_field_rejects_a_malformed_topology() -> None:
    from perch.config.edit import set_profile_field

    doc = _two_profile_doc()
    with pytest.raises(ConfigEditError, match="malformed"):
        set_profile_field(doc, 1, "topology", "not-a-topology-key")


def test_set_profile_field_allows_its_own_current_value() -> None:
    """The duplicate check must skip the entry being edited, or renaming a
    profile to the name it already has would fail."""
    from perch.config.edit import set_profile_field

    doc = _two_profile_doc()
    set_profile_field(doc, 1, "name", "Docked")
    assert "Docked" in tomlkit.dumps(doc)


def test_add_profile_rejects_a_malformed_topology() -> None:
    from perch.config.edit import add_profile

    doc = _profile_doc()
    with pytest.raises(ConfigEditError, match="malformed"):
        add_profile(doc, name="Docked", topology="DP-1")


# ── Profile references survive layout edits (PERC-0146) ─────────────────


def _layout_and_profile_doc() -> tomlkit.toml_document.TOMLDocument:
    return tomlkit.parse(
        "schema_version = 1\n"
        "\n"
        "[layouts.coding]\n"
        'description = ""\n'
        "\n"
        "[[profiles]]\n"
        'name = "Laptop only"\n'
        'topology = "eDP-1:1920x1200@0,0"\n'
        'default_layout = "coding"\n'
        "\n"
        "[[profiles.override]]\n"
        'layout = "coding"\n'
    )


def test_rename_layout_rewrites_profile_references() -> None:
    doc = _layout_and_profile_doc()
    rename_layout(doc, "coding", "dev")
    profile = doc["profiles"][0]
    assert profile["default_layout"] == "dev"
    assert profile["override"][0]["layout"] == "dev"


@pytest.mark.parametrize("key", ["name", "topology"])
def test_set_profile_field_refuses_to_delete_a_required_key(key: str) -> None:
    from perch.config.edit import set_profile_field

    doc = _profile_doc()
    with pytest.raises(ConfigEditError):
        set_profile_field(doc, 0, key, None)
    assert key in doc["profiles"][0]


# ── Inline-array windows (PERC-0150) ────────────────────────────────────


def _inline_windows_doc() -> tomlkit.toml_document.TOMLDocument:
    return tomlkit.parse(
        "schema_version = 1\n"
        "\n"
        "[layouts.coding]\n"
        'windows = [ { match = { app_id = "a" }, snap = "left-half" },'
        ' { match = { app_id = "b" }, snap = "right-half" } ]\n'
    )


def _app_ids(doc: tomlkit.TOMLDocument) -> list[str | None]:
    from perch.config.loader import validate_text

    config = validate_text(tomlkit.dumps(doc), "test")
    return [e.match.app_id for e in config.layouts["coding"].windows]


def test_layout_entry_mutators_accept_an_inline_windows_array() -> None:
    doc = _inline_windows_doc()
    add_layout_entry(doc, "coding", _entry("c", "maximized"))
    update_layout_entry(doc, "coding", 0, _entry("z", "left-half"))
    reorder_layout_entries(doc, "coding", [2, 1, 0])
    delete_layout_entry(doc, "coding", 1)
    assert _app_ids(doc) == ["c", "z"]


def test_layout_entry_mutators_reject_a_non_array_windows_value() -> None:
    doc = tomlkit.parse('[layouts.coding]\nwindows = "oops"\n')
    with pytest.raises(ConfigEditError):
        add_layout_entry(doc, "coding", _entry("c", "maximized"))


# ── add_rule / update_rule (PERC-0043) ─────────────────────────────────


def _new_rule(
    name: str | None = "third", app_id: str = "code", **context: Any
) -> Rule:
    return Rule(
        name=name,
        match=MatchPattern(app_id=app_id),
        apply=ApplyAction(
            geometry=PercentGeometry(0.125, 0.0, 0.5, 1.0),
            monitor="primary",
            desktop=2,
            maximized=False,
        ),
        context=Context(**context),
    )


def _rules_as_loaded(doc: tomlkit.TOMLDocument) -> list[Rule]:
    return validate_text(tomlkit.dumps(doc), "test").rules


def test_add_rule_appends_a_rule_the_loader_reads_back() -> None:
    doc = _two_rule_doc()
    rule = _new_rule(profile="Laptop only", layout="coding", desktop=1)
    add_rule(doc, rule)
    loaded = _rules_as_loaded(doc)
    assert [r.name for r in loaded] == ["first", "second", "third"]
    assert loaded[2] == rule
    assert tomlkit.dumps(doc).startswith("# top comment\n")


def test_add_rule_creates_the_rules_array_when_absent() -> None:
    doc = tomlkit.parse("schema_version = 1\n")
    add_rule(doc, _new_rule(name=None))
    loaded = _rules_as_loaded(doc)
    assert len(loaded) == 1
    assert loaded[0].name is None


@pytest.mark.parametrize(
    "rule",
    [
        Rule(name="x", match=MatchPattern(), apply=ApplyAction(snap="maximize")),
        Rule(name="x", match=MatchPattern(app_id="a"), apply=ApplyAction()),
        Rule(
            name="x",
            match=MatchPattern(app_id="a"),
            apply=ApplyAction(snap="maximize", maximized=True),
        ),
        Rule(
            name="",
            match=MatchPattern(app_id="a"),
            apply=ApplyAction(snap="maximize"),
        ),
        Rule(
            name="x",
            match=MatchPattern(app_id="a"),
            apply=ApplyAction(snap="maximize"),
            context=Context(desktop=-1),
        ),
    ],
)
def test_add_rule_refuses_what_the_loader_refuses(rule: Rule) -> None:
    doc = _two_rule_doc()
    before = tomlkit.dumps(doc)
    with pytest.raises(ConfigEditError):
        add_rule(doc, rule)
    assert tomlkit.dumps(doc) == before


def _commented_rules_doc() -> tomlkit.toml_document.TOMLDocument:
    return tomlkit.parse(
        "[[rules]]\n"
        "# keep the first\n"
        'name = "first"  # first name\n'
        'match = { app_id = "firefox" }\n'
        'apply = { geometry = "maximize" }\n'
        "\n"
        "[[rules]]\n"
        "# keep the second\n"
        'name = "second"\n'
        'match = { app_id = "konsole" }\n'
        'apply = { geometry = "left-half" }\n'
        'context = { profile = "Desk" }\n'
    )


def test_update_rule_rewrites_one_rule_in_place() -> None:
    doc = _commented_rules_doc()
    update_rule(doc, 1, _new_rule(name=None, app_id="kate"))
    text = tomlkit.dumps(doc)
    assert "# keep the first" in text
    assert "# first name" in text
    assert "# keep the second" in text
    loaded = _rules_as_loaded(doc)
    assert loaded[0].name == "first"
    assert loaded[1] == _new_rule(name=None, app_id="kate")


def test_update_rule_rejects_out_of_range_and_invalid_rules() -> None:
    doc = _commented_rules_doc()
    with pytest.raises(ConfigEditError):
        update_rule(doc, 2, _new_rule())
    with pytest.raises(ConfigEditError):
        update_rule(
            doc, 0, Rule(name="x", match=MatchPattern(app_id="a"), apply=ApplyAction())
        )
    assert _rules_as_loaded(doc)[0].name == "first"


# ── add_exclusion (PERC-0043) ──────────────────────────────────────────


def test_add_exclusion_appends_and_keeps_comments() -> None:
    doc = _load_fixture()
    assert add_exclusion(doc, MatchPattern(app_id="org.kde.dolphin"))
    text = tomlkit.dumps(doc)
    assert "# KDE shell, never manage" in text
    patterns = validate_text(text, "test").exclusions
    assert patterns[-1] == MatchPattern(app_id="org.kde.dolphin")
    assert len(patterns) == 3


def test_add_exclusion_creates_the_section() -> None:
    doc = tomlkit.parse("schema_version = 1\n")
    assert add_exclusion(doc, MatchPattern(wm_class="Foo"))
    patterns = validate_text(tomlkit.dumps(doc), "test").exclusions
    assert patterns == [MatchPattern(wm_class="Foo")]


def test_add_exclusion_skips_a_pattern_already_there() -> None:
    doc = _load_fixture()
    assert not add_exclusion(doc, MatchPattern(app_id="plasmashell"))
    assert len(validate_text(tomlkit.dumps(doc), "test").exclusions) == 2


def test_add_exclusion_refuses_an_empty_pattern() -> None:
    doc = _load_fixture()
    with pytest.raises(ConfigEditError):
        add_exclusion(doc, MatchPattern())


def test_add_exclusion_appends_to_an_array_of_tables() -> None:
    """Review C5: [[exclusions.patterns]] is valid TOML for the same list."""
    doc = tomlkit.parse('[[exclusions.patterns]]\napp_id = "kate"\n')
    assert add_exclusion(doc, MatchPattern(app_id="dolphin"))
    patterns = validate_text(tomlkit.dumps(doc), "test").exclusions
    assert patterns == [MatchPattern(app_id="kate"), MatchPattern(app_id="dolphin")]
    assert not add_exclusion(doc, MatchPattern(app_id="kate"))


@pytest.mark.parametrize(
    "text", ["exclusions = 3\n", "[exclusions]\npatterns = 5\n"]
)
def test_add_exclusion_refuses_a_malformed_section(text: str) -> None:
    doc = tomlkit.parse(text)
    with pytest.raises(ConfigEditError):
        add_exclusion(doc, MatchPattern(app_id="kate"))


def test_update_rule_keeps_the_comment_on_a_key_it_replaces() -> None:
    """Review C8: the trailing comment on a rewritten key survives."""
    doc = _commented_rules_doc()
    update_rule(doc, 0, _new_rule(name="renamed", app_id="firefox"))
    text = tomlkit.dumps(doc)
    assert 'name = "renamed"  # first name' in text
    assert _rules_as_loaded(doc)[0].name == "renamed"


def test_check_rule_messages_read_plainly() -> None:
    """Review C9: no caller prefix or [[rules]][0] index in what a user sees."""
    rule = Rule(name="x", match=MatchPattern(app_id="a"), apply=ApplyAction())
    with pytest.raises(ConfigEditError) as exc:
        check_rule(rule)
    message = str(exc.value)
    assert "[[rules]]" not in message
    assert not message.startswith("rule:")
    assert "no effect" in message
