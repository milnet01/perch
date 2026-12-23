"""Tests for ``scripts/install-gnome-extension.py``.

The script is the dev path ``docs/06-backend-stubs.md`` §"Flatpak Perch
cannot install the extension" documents, and it is the only consumer of
``BUNDLED_EXTENSION_DIR`` and ``EXTENSION_UUID``.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from perch.backend.mutter import EXTENSION_UUID

_SCRIPT = (
    Path(__file__).resolve().parent.parent
    / "scripts"
    / "install-gnome-extension.py"
)


def _load() -> object:
    spec = importlib.util.spec_from_file_location("_install_ext", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_install_copies_the_bundled_extension(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    module = _load()

    assert module.install(force=False) == 0  # type: ignore[attr-defined]

    target = tmp_path / "gnome-shell" / "extensions" / EXTENSION_UUID
    assert (target / "metadata.json").is_file()
    assert (target / "extension.js").is_file()


def test_install_refuses_to_clobber_without_force(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An existing install may be a distro package's or the user's own."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    module = _load()
    assert module.install(force=False) == 0  # type: ignore[attr-defined]

    assert module.install(force=False) == 1  # type: ignore[attr-defined]
    assert module.install(force=True) == 0  # type: ignore[attr-defined]


def test_extensions_dir_honours_xdg_data_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    module = _load()
    assert module.extensions_dir() == (  # type: ignore[attr-defined]
        tmp_path / "share" / "gnome-shell" / "extensions"
    )


def _target(tmp_path: Path) -> Path:
    path = tmp_path / "gnome-shell" / "extensions" / EXTENSION_UUID
    path.parent.mkdir(parents=True)
    return path


@pytest.mark.parametrize("dangling", [False, True])
def test_force_replaces_a_symlinked_install_without_following_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dangling: bool
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    module = _load()
    checkout = tmp_path / "checkout"
    if not dangling:
        checkout.mkdir()
        (checkout / "keep").write_text("mine")
    target = _target(tmp_path)
    target.symlink_to(checkout)

    assert module.install(force=False) == 1  # type: ignore[attr-defined]
    assert module.install(force=True) == 0  # type: ignore[attr-defined]

    assert not target.is_symlink()
    assert (target / "extension.js").is_file()
    assert dangling or (checkout / "keep").read_text() == "mine"


def test_a_failed_copy_leaves_the_old_install_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    module = _load()
    target = _target(tmp_path)
    target.mkdir()
    (target / "extension.js").write_text("old")

    def half_copy(_src: Path, dst: Path) -> None:
        dst.mkdir()
        (dst / "metadata.json").write_text("{}")
        raise OSError("disk full")

    monkeypatch.setattr(module.shutil, "copytree", half_copy)  # type: ignore[attr-defined]

    with pytest.raises(OSError, match="disk full"):
        module.install(force=True)  # type: ignore[attr-defined]

    assert [p.name for p in target.iterdir()] == ["extension.js"]
    assert [p.name for p in target.parent.iterdir()] == [target.name]


def test_a_relative_xdg_data_home_is_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", "relative/share")
    monkeypatch.setenv("HOME", str(tmp_path))
    module = _load()

    assert module.extensions_dir() == (  # type: ignore[attr-defined]
        tmp_path / ".local" / "share" / "gnome-shell" / "extensions"
    )
