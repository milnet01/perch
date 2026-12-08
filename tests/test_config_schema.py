"""Schema validation tests."""

from __future__ import annotations

import pytest

from perch.config.schema import CURRENT_SCHEMA_VERSION, SchemaError, validate


def test_empty_document_validates_to_defaults() -> None:
    config = validate({})
    assert config.schema_version == CURRENT_SCHEMA_VERSION
    assert config.general.start_at_login is True
    assert config.general.theme == "auto"
    assert config.exclusions == []
    assert config.rules == []


def test_future_schema_version_rejected() -> None:
    with pytest.raises(SchemaError, match="newer than this Perch"):
        validate({"schema_version": CURRENT_SCHEMA_VERSION + 1})


def test_non_integer_schema_version_rejected() -> None:
    with pytest.raises(SchemaError, match="must be an integer"):
        validate({"schema_version": "1"})


def test_zero_schema_version_rejected() -> None:
    with pytest.raises(SchemaError, match=">= 1"):
        validate({"schema_version": 0})


def test_invalid_theme_rejected() -> None:
    with pytest.raises(SchemaError, match=r"\[general\].theme"):
        validate({"general": {"theme": "sepia"}})


def test_non_bool_toggle_rejected() -> None:
    with pytest.raises(SchemaError, match="must be a boolean"):
        validate({"general": {"start_at_login": "yes"}})


def test_onboarding_completed_defaults_false_when_absent() -> None:
    """An upgrading user's config lacks the key; it must parse, not raise.

    Same default as a freshly-seeded config, so both audiences see the
    first-run wizard exactly once.
    """
    config = validate({"general": {"start_at_login": True}})
    assert config.general.onboarding_completed is False


def test_onboarding_completed_is_read_back() -> None:
    """Without this the wizard's write is never read and it shows every launch."""
    config = validate({"general": {"onboarding_completed": True}})
    assert config.general.onboarding_completed is True


def test_unknown_general_key_is_tolerated_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A key a newer Perch added must not make an older one call the file
    # corrupt and fall back to .bak (PERC-0151, user decision 2026-11-30).
    with caplog.at_level("INFO", logger="perch.config.schema"):
        config = validate({"general": {"theme": "dark", "from_the_future": 1}})
    assert config.general.theme == "dark"
    assert any("from_the_future" in r.getMessage() for r in caplog.records)


def test_unknown_general_key_survives_a_settings_save() -> None:
    import tomlkit

    from perch.config.edit import apply_general

    doc = tomlkit.parse('[general]\ntheme = "auto"\nfrom_the_future = 1\n')
    apply_general(
        doc,
        start_at_login=True,
        restore_on_open=True,
        notify_on_restore=False,
        theme="dark",
        log_level="info",
        onboarding_completed=True,
    )
    assert doc["general"]["from_the_future"] == 1


def test_rules_must_be_array_of_tables() -> None:
    with pytest.raises(SchemaError, match=r"\[\[rules\]\]"):
        validate({"rules": {"not": "a list"}})


def test_layouts_must_be_table_of_tables() -> None:
    with pytest.raises(SchemaError, match=r"\[layouts\.coding\]"):
        validate({"layouts": {"coding": "not a table"}})


def test_exclusions_patterns_must_be_list() -> None:
    with pytest.raises(SchemaError, match="patterns"):
        validate({"exclusions": {"patterns": "not a list"}})


def test_representative_full_config_validates() -> None:
    document = {
        "schema_version": 1,
        "general": {
            "start_at_login": True,
            "restore_on_open": True,
            "notify_on_restore": False,
            "theme": "dark",
        },
        "exclusions": {"patterns": [{"app_id": "plasmashell"}]},
        "snaps": {
            "center-60": {
                "geometry": {
                    "x": "20%", "y": "20%", "w": "60%", "h": "60%",
                    "monitor": "current",
                },
                "hotkey": "Meta+C",
            }
        },
        "rules": [
            {
                "name": "Firefox",
                "match": {"app_id": "firefox"},
                "apply": {"geometry": "maximize", "monitor": "HDMI-1"},
            }
        ],
        "layouts": {"coding": {"description": "x"}},
        "profiles": [{"name": "Laptop", "topology": "eDP-1:1920x1200@0,0"}],
    }
    config = validate(document)
    assert config.general.theme == "dark"
    assert len(config.exclusions) == 1
    assert "center-60" in config.snaps
    assert len(config.rules) == 1
    assert config.rules[0].name == "Firefox"
    assert "coding" in config.layouts
    assert len(config.profiles) == 1


def test_profile_default_layout_must_name_a_declared_layout() -> None:
    """A dangling ``default_layout`` would otherwise fail only at runtime.

    docs/09 §Activation applies it when the profile activates, so the
    config loader is the last place a typo can be reported to the user.
    """
    with pytest.raises(SchemaError, match="not a declared layout"):
        validate(
            {
                "profiles": [
                    {
                        "name": "Docked",
                        "topology": "DP-1:2560x1440@0,0",
                        "default_layout": "codign",
                    }
                ]
            }
        )


def test_boolean_schema_version_is_rejected() -> None:
    """``bool`` is an ``int`` in Python, so the isinstance check alone let
    ``schema_version = true`` through and then compared it as 1."""
    with pytest.raises(SchemaError, match="schema_version"):
        validate({"schema_version": True})


def test_unknown_top_level_table_is_rejected() -> None:
    """docs/07 §Validation: Perch does not silently drop bad rules.

    Unknown keys inside [general] and [exclusions] were already rejected;
    a typo'd top-level table was a whole section going unread.
    """
    with pytest.raises(SchemaError, match="unknown top-level"):
        validate({"rule": [{"match": {"app_id": "firefox"}}]})


# ── PERC-0161: an empty name skips its entry with a warning ────────────────
_RULE = {"match": {"app_id": "firefox"}, "apply": {"geometry": "maximize"}}


@pytest.mark.parametrize(
    ("bad", "field"),
    [
        ({"name": ""}, "name"),
        ({"context": {"profile": ""}}, "context.profile"),
        ({"context": {"layout": ""}}, "context.layout"),
    ],
)
def test_a_rule_with_an_empty_name_is_skipped_with_a_warning(
    bad: dict[str, object], field: str
) -> None:
    """User decision 2026-11-30: an empty name is a warning, not a load
    failure. Only that rule is skipped; the rest of the file loads."""
    config = validate({"rules": [{**_RULE, **bad}, {**_RULE, "name": "kept"}]})
    assert [r.name for r in config.rules] == ["kept"]
    assert len(config.warnings) == 1
    assert f"[[rules]][0].{field} must not be empty" in config.warnings[0]


def test_a_profile_with_an_empty_default_layout_is_skipped_with_a_warning() -> None:
    config = validate(
        {
            "profiles": [
                {"name": "Laptop", "topology": "eDP-1:1920x1200@0,0", "default_layout": ""},
                {"name": "Desk", "topology": "DP-1:2560x1440@0,0"},
            ]
        }
    )
    assert [p.name for p in config.profiles] == ["Desk"]
    assert len(config.warnings) == 1
    assert "default_layout must not be empty" in config.warnings[0]
    assert "Laptop" in config.warnings[0]


def test_a_clean_config_has_no_warnings() -> None:
    assert validate({"rules": [_RULE]}).warnings == []


def test_log_level_defaults_to_info_and_accepts_debug() -> None:
    assert validate({"general": {}}).general.log_level == "info"
    assert validate({"general": {"log_level": "debug"}}).general.log_level == "debug"


def test_invalid_log_level_rejected() -> None:
    with pytest.raises(SchemaError, match=r"\[general\].log_level"):
        validate({"general": {"log_level": "trace"}})
