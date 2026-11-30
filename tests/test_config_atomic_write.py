"""Atomic-write behaviour and backup rotation."""

from __future__ import annotations

from pathlib import Path

import pytest

from perch.config.writer import atomic_write


def test_atomic_write_creates_file(tmp_path: Path) -> None:
    target = tmp_path / "sub" / "out.toml"
    atomic_write(target, "hello = 1\n")
    assert target.read_text(encoding="utf-8") == "hello = 1\n"
    # Tmp and bak must not linger after a clean write.
    assert not target.with_suffix(target.suffix + ".tmp").exists()
    assert not target.with_suffix(target.suffix + ".bak").exists()


def test_atomic_write_rotates_previous_to_bak(tmp_path: Path) -> None:
    target = tmp_path / "out.toml"
    atomic_write(target, "first = 1\n")
    atomic_write(target, "second = 2\n")

    assert target.read_text(encoding="utf-8") == "second = 2\n"
    bak = target.with_suffix(target.suffix + ".bak")
    assert bak.exists()
    assert bak.read_text(encoding="utf-8") == "first = 1\n"


def test_atomic_write_overwrites_existing_backup(tmp_path: Path) -> None:
    target = tmp_path / "out.toml"
    bak = target.with_suffix(target.suffix + ".bak")
    bak.write_text("stale\n", encoding="utf-8")
    target.write_text("primary\n", encoding="utf-8")

    atomic_write(target, "new\n")

    assert target.read_text(encoding="utf-8") == "new\n"
    assert bak.read_text(encoding="utf-8") == "primary\n"


def test_atomic_write_leaves_no_tmp_on_success(tmp_path: Path) -> None:
    target = tmp_path / "out.toml"
    atomic_write(target, "x = 1\n")
    stray = list(tmp_path.glob("*.tmp"))
    assert stray == [], f"unexpected temp files: {stray}"


def test_atomic_write_is_byte_exact_utf8(tmp_path: Path) -> None:
    target = tmp_path / "out.toml"
    payload = 'title = "Perch \u2728 bird"\n'
    atomic_write(target, payload)
    assert target.read_bytes() == payload.encode("utf-8")


@pytest.mark.parametrize("suffix", ["", ".toml", ".json"])
def test_atomic_write_works_with_various_suffixes(tmp_path: Path, suffix: str) -> None:
    target = tmp_path / f"out{suffix}"
    atomic_write(target, "data\n")
    assert target.read_text(encoding="utf-8") == "data\n"


# ── config.toml-specific write rules (PERC-0147, PERC-0149) ────────────

_GOOD_CONFIG = 'schema_version = 1\n[general]\ntheme = "light"\n'


def test_write_document_keeps_good_backup_when_primary_is_broken(
    tmp_path: Path,
) -> None:
    # The loader serves .bak when the primary fails, so the user edits and
    # saves from it. Rotating the broken primary over .bak would leave two
    # bad copies and nothing to fall back to (PERC-0147).
    import tomlkit

    from perch.config.writer import write_document

    target = tmp_path / "config.toml"
    bak = tmp_path / "config.toml.bak"
    target.write_text("not = valid [ toml", encoding="utf-8")
    bak.write_text(_GOOD_CONFIG, encoding="utf-8")

    write_document(target, tomlkit.parse('schema_version = 1\n[general]\ntheme = "dark"\n'))

    assert 'theme = "dark"' in target.read_text(encoding="utf-8")
    assert bak.read_text(encoding="utf-8") == _GOOD_CONFIG


def test_write_document_still_rotates_a_valid_primary(tmp_path: Path) -> None:
    import tomlkit

    from perch.config.writer import write_document

    target = tmp_path / "config.toml"
    target.write_text(_GOOD_CONFIG, encoding="utf-8")

    write_document(target, tomlkit.parse('schema_version = 1\n[general]\ntheme = "dark"\n'))

    assert (tmp_path / "config.toml.bak").read_text(encoding="utf-8") == _GOOD_CONFIG


def test_atomic_write_refuses_a_short_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # os.write may write fewer bytes than asked (a nearly full disk). A
    # truncated config must never be renamed into place (PERC-0149).
    import os

    target = tmp_path / "out.toml"
    target.write_text("old = 1\n", encoding="utf-8")
    real_write = os.write

    def short_write(fd: int, data: bytes) -> int:
        if len(data) <= 1:
            raise OSError(28, "No space left on device")
        return real_write(fd, data[: len(data) // 2])

    monkeypatch.setattr("perch.config.writer.os.write", short_write)

    with pytest.raises(OSError):
        atomic_write(target, "new_value = 12345678\n")

    assert target.read_text(encoding="utf-8") == "old = 1\n"
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_write_completes_a_write_split_over_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    target = tmp_path / "out.toml"
    real_write = os.write

    def partial_write(fd: int, data: bytes) -> int:
        return real_write(fd, bytes(data[:3]))

    monkeypatch.setattr("perch.config.writer.os.write", partial_write)
    atomic_write(target, "complete = true\n")
    assert target.read_text(encoding="utf-8") == "complete = true\n"


def test_atomic_write_logs_but_does_not_raise_on_directory_fsync_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The rename has landed by the time the directory is fsynced, so the
    # file IS saved; raising made the dialog say "not saved" (PERC-0149).
    import os
    import stat

    target = tmp_path / "out.toml"
    real_fsync = os.fsync

    def fsync(fd: int) -> None:
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError(5, "Input/output error")
        real_fsync(fd)

    monkeypatch.setattr("perch.config.writer.os.fsync", fsync)
    with caplog.at_level("WARNING", logger="perch.config.writer"):
        atomic_write(target, "saved = true\n")

    assert target.read_text(encoding="utf-8") == "saved = true\n"
    assert any("fsync" in r.getMessage() for r in caplog.records)


def test_write_document_refuses_a_config_the_loader_rejects(tmp_path: Path) -> None:
    # Written, it would make the next start fall back to .bak and drop the
    # edit (PERC-0146). Nothing on disk may change.
    import tomlkit

    from perch.config.schema import SchemaError
    from perch.config.writer import write_document

    target = tmp_path / "config.toml"
    target.write_text(_GOOD_CONFIG, encoding="utf-8")
    dangling = tomlkit.parse(
        'schema_version = 1\n[[profiles]]\nname = "p"\n'
        'topology = "eDP-1:1920x1200@0,0"\ndefault_layout = "gone"\n'
    )

    with pytest.raises(SchemaError, match="gone"):
        write_document(target, dangling)

    assert target.read_text(encoding="utf-8") == _GOOD_CONFIG
    assert not (tmp_path / "config.toml.bak").exists()


def test_write_document_backs_up_a_config_from_a_newer_perch(tmp_path: Path) -> None:
    # Unreadable here is not broken: a newer Perch's file is kept as .bak.
    import tomlkit

    from perch.config.writer import write_document

    target = tmp_path / "config.toml"
    newer = "schema_version = 99\n"
    target.write_text(newer, encoding="utf-8")

    write_document(target, tomlkit.parse(_GOOD_CONFIG))

    assert (tmp_path / "config.toml.bak").read_text(encoding="utf-8") == newer
