"""Loader behaviour: seeding, fallback to backup, migration dispatch."""

from __future__ import annotations

from pathlib import Path

import pytest

from perch.config import ConfigError, load_or_create
from perch.config import migrations as migrations_mod


def test_seeds_default_when_missing(tmp_path: Path) -> None:
    target = tmp_path / "config.toml"
    config = load_or_create(config_path=target)
    assert target.exists()
    assert config.schema_version >= 1
    assert config.general.theme == "auto"


def test_malformed_primary_falls_back_to_backup(tmp_path: Path) -> None:
    primary = tmp_path / "config.toml"
    backup = tmp_path / "config.toml.bak"
    primary.write_text("not = valid [ toml", encoding="utf-8")
    backup.write_text('schema_version = 1\n[general]\ntheme = "light"\n', encoding="utf-8")

    config = load_or_create(config_path=primary, backup_path=backup)
    assert config.general.theme == "light"


def test_no_backup_raises_config_error(tmp_path: Path) -> None:
    primary = tmp_path / "config.toml"
    backup = tmp_path / "config.toml.bak"
    primary.write_text("not = valid [ toml", encoding="utf-8")

    with pytest.raises(ConfigError):
        load_or_create(config_path=primary, backup_path=backup)


def test_corrupt_primary_and_corrupt_backup_raises(tmp_path: Path) -> None:
    primary = tmp_path / "config.toml"
    backup = tmp_path / "config.toml.bak"
    primary.write_text("not = valid [ toml", encoding="utf-8")
    backup.write_text("also not = [ valid", encoding="utf-8")

    with pytest.raises(ConfigError, match="both"):
        load_or_create(config_path=primary, backup_path=backup)


def test_schema_error_falls_back_to_backup(tmp_path: Path) -> None:
    primary = tmp_path / "config.toml"
    backup = tmp_path / "config.toml.bak"
    primary.write_text('schema_version = 1\n[general]\ntheme = "sepia"\n', encoding="utf-8")
    backup.write_text('schema_version = 1\n[general]\ntheme = "auto"\n', encoding="utf-8")

    config = load_or_create(config_path=primary, backup_path=backup)
    assert config.general.theme == "auto"


def test_missing_migration_raises_migration_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing step is a config failure, not a programming error.

    docs/02 §Schema reference promises a failing migration surfaces as a
    ConfigError with a pinpoint line. A bare KeyError reached the user as
    a traceback and could not be told apart from a dict lookup gone wrong.
    """
    monkeypatch.setattr(migrations_mod, "MIGRATIONS", {})
    with pytest.raises(migrations_mod.MigrationError):
        migrations_mod.migrate({}, from_version=1, to_version=2)


def test_failing_migration_surfaces_as_config_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "perch.config.schema.CURRENT_SCHEMA_VERSION", 2, raising=False
    )
    monkeypatch.setattr("perch.config.loader.CURRENT_SCHEMA_VERSION", 2)
    monkeypatch.setattr(migrations_mod, "MIGRATIONS", {})
    primary = tmp_path / "config.toml"
    primary.write_text("schema_version = 1\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="no migration registered"):
        load_or_create(config_path=primary, backup_path=tmp_path / "nope.bak")


def test_migration_registry_empty_at_current_version() -> None:
    """Guard: when we bump CURRENT_SCHEMA_VERSION, the migration list must grow too."""
    from perch.config.schema import CURRENT_SCHEMA_VERSION

    expected_migrations = CURRENT_SCHEMA_VERSION - 1
    assert len(migrations_mod.MIGRATIONS) == expected_migrations, (
        f"schema is at v{CURRENT_SCHEMA_VERSION}, so {expected_migrations} migrations "
        f"must be registered; found {len(migrations_mod.MIGRATIONS)}"
    )


def test_missing_primary_recovers_from_backup(tmp_path: Path) -> None:
    """A missing primary beside an intact backup is recovered, not reseeded.

    The atomic recipe's own crash window leaves exactly this state — the old
    config already rotated to .bak, the tmp file not yet renamed into place.
    Seeding defaults there discards the user's whole config, and the next save
    rotates the surviving backup away.
    """
    primary = tmp_path / "config.toml"
    backup = tmp_path / "config.toml.bak"
    backup.write_text(
        'schema_version = 1\n[general]\ntheme = "light"\n', encoding="utf-8"
    )

    config = load_or_create(config_path=primary, backup_path=backup)
    assert config.general.theme == "light"


def test_future_schema_refused_without_backup_fallback(tmp_path: Path) -> None:
    """A too-new config raises ConfigError instead of loading the backup.

    docs/02-state-format.md §Schema reference: it "surfaces as a ConfigError
    that produces a non-zero exit". Falling back would load an older config
    and then rotate the newer one away on the next save.
    """
    primary = tmp_path / "config.toml"
    backup = tmp_path / "config.toml.bak"
    primary.write_text("schema_version = 99\n", encoding="utf-8")
    backup.write_text(
        'schema_version = 1\n[general]\ntheme = "light"\n', encoding="utf-8"
    )

    with pytest.raises(ConfigError, match="newer than this Perch"):
        load_or_create(config_path=primary, backup_path=backup)


def test_non_utf8_primary_falls_back_to_backup(tmp_path: Path) -> None:
    """A non-UTF-8 byte is a parse failure, not an uncaught traceback.

    TOML v1.0.0 requires a UTF-8 document; tomllib surfaces the breach as
    UnicodeDecodeError, which was outside the caught set.
    """
    primary = tmp_path / "config.toml"
    backup = tmp_path / "config.toml.bak"
    primary.write_bytes(b'schema_version = 1\n[general]\ntheme = "\xff\xfe"\n')
    backup.write_text(
        'schema_version = 1\n[general]\ntheme = "light"\n', encoding="utf-8"
    )

    config = load_or_create(config_path=primary, backup_path=backup)
    assert config.general.theme == "light"


# ── Symlinked config (PERC-0148) ────────────────────────────────────────


def _dotfiles_link(tmp_path: Path) -> tuple[Path, Path]:
    dotfiles = tmp_path / "dotfiles"
    dotfiles.mkdir()
    real = dotfiles / "config.toml"
    link = tmp_path / "perch" / "config.toml"
    link.parent.mkdir()
    link.symlink_to(real)
    return link, real


def test_symlinked_corrupt_primary_falls_back_to_backup_beside_target(
    tmp_path: Path,
) -> None:
    # The writer rotates .bak beside the resolved file, so that is where
    # the loader must look for it.
    link, real = _dotfiles_link(tmp_path)
    real.write_text("not = valid [ toml", encoding="utf-8")
    (real.parent / "config.toml.bak").write_text(
        'schema_version = 1\n[general]\ntheme = "light"\n', encoding="utf-8"
    )

    config = load_or_create(config_path=link)
    assert config.general.theme == "light"


def test_dangling_symlink_recovers_from_backup_beside_target(
    tmp_path: Path,
) -> None:
    # The writer's crash window: target rotated to .bak, tmp not yet renamed,
    # so the link dangles. Seeding defaults here would replace the config.
    link, real = _dotfiles_link(tmp_path)
    (real.parent / "config.toml.bak").write_text(
        'schema_version = 1\n[general]\ntheme = "light"\n', encoding="utf-8"
    )

    config = load_or_create(config_path=link)
    assert config.general.theme == "light"
    assert not real.exists()


# ── Migrated configs reach disk with the user's next save (PERC-0152) ───


def _v2_world(monkeypatch: pytest.MonkeyPatch, step: object) -> None:
    """Pretend this Perch is at schema v2 with one v1 -> v2 migration."""
    for target in (
        "perch.config.schema.CURRENT_SCHEMA_VERSION",
        "perch.config.loader.CURRENT_SCHEMA_VERSION",
    ):
        monkeypatch.setattr(target, 2)
    monkeypatch.setattr(migrations_mod, "MIGRATIONS", {1: step})


def _rename_colour_to_theme(doc: dict) -> dict:  # type: ignore[type-arg]
    general = doc["general"]
    general["theme"] = general.pop("colour")
    return doc


_V1_TEXT = '# my settings\n[general]\ncolour = "dark"  # night owl\n'


def test_settings_document_is_migrated_so_a_save_writes_the_new_form(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from perch.config.writer import load_document, write_document

    _v2_world(monkeypatch, _rename_colour_to_theme)
    path = tmp_path / "config.toml"
    path.write_text(_V1_TEXT, encoding="utf-8")

    doc = load_document(path)
    assert path.read_text(encoding="utf-8") == _V1_TEXT  # nothing written yet
    write_document(path, doc)

    text = path.read_text(encoding="utf-8")
    assert "schema_version = 2" in text
    assert "colour" not in text
    assert "# my settings" in text
    config = load_or_create(config_path=path)
    assert config.schema_version == 2
    assert config.general.theme == "dark"


def test_a_migration_step_that_crashes_is_a_migration_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(doc: dict) -> dict:  # type: ignore[type-arg]
        raise KeyError("general")

    _v2_world(monkeypatch, broken)
    path = tmp_path / "config.toml"
    path.write_text("schema_version = 1\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="v1 -> v2"):
        load_or_create(config_path=path, backup_path=tmp_path / "nope.bak")


def test_a_migration_that_replaces_the_document_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from perch.config.writer import load_document

    _v2_world(monkeypatch, lambda doc: {"general": {}})
    path = tmp_path / "config.toml"
    path.write_text(_V1_TEXT, encoding="utf-8")

    with pytest.raises(ConfigError, match="instead of editing"):
        load_document(path)
