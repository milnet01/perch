"""Perch's GNOME extension on this machine: each status, and what a start may
and may not do to it (PERC-0092 §4.7)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from perch import paths
from perch.backend.mutter import BUNDLED_EXTENSION_DIR, EXTENSION_UUID, PROTOCOL_VERSION, install
from perch.backend.mutter.install import ExtensionInstallRefused, ExtensionStatus
from perch.backend.mutter.proxy import SHELL_EXTENSIONS_NAME

#: The fixture below replaces it.
_REAL_ENABLE = install.enable_extension

BUNDLED_VERSION = json.loads((BUNDLED_EXTENSION_DIR / "metadata.json").read_text())["version"]


class Gnome:
    """GNOME's answers about the extension; unanswered when ``info`` is None."""

    def __init__(self) -> None:
        self.protocol: str | None = None
        self.allowed = True
        self.info: dict[str, Any] | None = {}
        self.enable_calls = 0

    async def running_protocol(self) -> str | None:
        return self.protocol

    async def ask(self) -> tuple[bool, dict[str, Any]]:
        if self.info is None:
            raise TimeoutError
        return self.allowed, self.info

    async def enable(self) -> bool:
        self.enable_calls += 1
        return True


@pytest.fixture
def gnome(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Gnome:
    fake = Gnome()
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(install, "_running_protocol", fake.running_protocol)
    monkeypatch.setattr(install, "_ask_gnome", fake.ask)
    monkeypatch.setattr(install, "enable_extension", fake.enable)
    return fake


def _installed(version: int) -> Path:
    folder = install.extension_dir()
    folder.mkdir(parents=True)
    (folder / "metadata.json").write_text(json.dumps({"version": version}))
    return folder


def _files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _known(state: int, enabled: bool = True, error: str = "", version: int = 2) -> dict[str, Any]:
    return {"state": float(state), "enabled": enabled, "error": error, "version": float(version)}


# ── Status ─────────────────────────────────────────────────────────────────

_S = ExtensionStatus


@pytest.mark.parametrize(
    ("installed", "allowed", "info", "expected"),
    [
        (None, True, {}, _S.NOT_INSTALLED),
        (None, True, None, _S.NOT_INSTALLED),
        (2, True, {}, _S.NEEDS_LOGIN),
        (2, True, None, _S.NEEDS_LOGIN),
        (2, True, _known(1), _S.READY),
        (2, True, _known(8), _S.READY),
        (2, True, _known(3), _S.READY),  # still loading: an error state, no error
        (2, True, _known(2, enabled=False), _S.DISABLED),
        (2, True, _known(6, enabled=False), _S.DISABLED),
        # GNOME still holds the older files: switching it on would run those.
        (2, True, _known(2, enabled=False, version=1), _S.NEEDS_LOGIN),
        (2, False, _known(2, enabled=False), _S.EXTENSIONS_OFF),
        (2, True, _known(4), _S.UNSUPPORTED_GNOME),
        (2, True, _known(4, version=1), _S.NEEDS_LOGIN),
        (2, True, _known(3, error="boom"), _S.FAILED),
        (2, True, _known(3, error="boom", version=1), _S.NEEDS_LOGIN),
        # An older GNOME sends no "enabled".
        (2, True, {"state": 6.0, "error": "", "version": 2.0}, _S.DISABLED),
        (2, True, {"state": 1.0, "error": ""}, _S.READY),
    ],
)
def test_status(
    gnome: Gnome,
    installed: int | None,
    allowed: bool,
    info: dict[str, Any] | None,
    expected: ExtensionStatus,
) -> None:
    if installed is not None:
        _installed(installed)
    gnome.allowed, gnome.info = allowed, info
    assert asyncio.run(install.extension_status()) is expected


@pytest.mark.parametrize(
    ("protocol", "expected"), [(PROTOCOL_VERSION, _S.READY), ("1", _S.NEEDS_LOGIN)]
)
def test_a_running_extension_speaks_for_itself(
    gnome: Gnome, protocol: str, expected: ExtensionStatus
) -> None:
    gnome.protocol, gnome.info = protocol, None
    assert asyncio.run(install.extension_status()) is expected


def test_the_flatpaks_empty_folder_is_not_an_install(gnome: Gnome) -> None:
    install.extension_dir().mkdir(parents=True)
    assert asyncio.run(install.extension_status()) is _S.NOT_INSTALLED


# ── What a start may do (INV-8) ────────────────────────────────────────────


@pytest.mark.parametrize(
    ("installed", "info"),
    [
        (None, {}),
        (BUNDLED_VERSION, {}),
        (BUNDLED_VERSION, _known(1)),
        (BUNDLED_VERSION, _known(2, enabled=False)),
        (BUNDLED_VERSION, _known(4)),
        (BUNDLED_VERSION, _known(3, error="boom")),
    ],
)
def test_a_start_without_a_click_changes_nothing(
    gnome: Gnome, tmp_path: Path, installed: int | None, info: dict[str, Any]
) -> None:
    if installed is not None:
        _installed(installed)
    gnome.info = info
    before = _files(tmp_path)
    asyncio.run(install.prepare_extension())
    assert _files(tmp_path) == before
    assert gnome.enable_calls == 0


def test_the_start_after_an_install_switches_it_on_once(gnome: Gnome) -> None:
    install.install_extension()
    asyncio.run(install.prepare_extension())
    assert install.pending_marker().exists()  # GNOME has not read the files yet

    gnome.info = _known(6, enabled=False)
    assert asyncio.run(install.prepare_extension()) is _S.READY
    assert gnome.enable_calls == 1
    assert not install.pending_marker().exists()

    # Switched off by the user afterwards: it stays off.
    assert asyncio.run(install.prepare_extension()) is _S.DISABLED
    assert gnome.enable_calls == 1


def test_turning_it_on_ends_the_install(
    gnome: Gnome, monkeypatch: pytest.MonkeyPatch
) -> None:
    """INV-8: the user may switch it off again before Perch next starts."""

    class Shell:
        @classmethod
        def new_proxy(cls, *_args: str) -> Shell:
            return cls()

        async def enable_extension(self, _uuid: str) -> bool:
            return True

    install.install_extension()
    monkeypatch.setattr(install, "ShellExtensionsProxy", Shell)
    assert asyncio.run(_REAL_ENABLE())
    assert not install.pending_marker().exists()


def test_a_note_met_by_a_ready_extension_goes(gnome: Gnome) -> None:
    install.install_extension()
    gnome.info = _known(1)
    asyncio.run(install.prepare_extension())
    assert not install.pending_marker().exists()
    assert gnome.enable_calls == 0


def test_an_older_copy_is_updated(gnome: Gnome) -> None:
    folder = _installed(BUNDLED_VERSION - 1)
    asyncio.run(install.prepare_extension())
    assert _files(folder) == _files(BUNDLED_EXTENSION_DIR)
    assert not install.pending_marker().exists()


def test_a_newer_copy_is_left_alone(gnome: Gnome) -> None:
    folder = _installed(BUNDLED_VERSION + 1)
    asyncio.run(install.prepare_extension())
    assert list(_files(folder)) == ["metadata.json"]


# ── Where installing writes (INV-9) ────────────────────────────────────────


def test_installing_writes_only_its_own_folder_and_note(gnome: Gnome, tmp_path: Path) -> None:
    install.install_extension()
    folder = tmp_path / "data" / "gnome-shell" / "extensions" / EXTENSION_UUID
    assert _files(folder) == _files(BUNDLED_EXTENSION_DIR)
    rest = {name for name in _files(tmp_path) if EXTENSION_UUID not in name}
    assert rest == {str(install.pending_marker().relative_to(tmp_path))}


def test_a_half_written_copy_is_written_again(
    gnome: Gnome, monkeypatch: pytest.MonkeyPatch
) -> None:
    """metadata.json goes last, so the old version still shows."""
    folder = _installed(BUNDLED_VERSION - 1)
    real = Path.write_bytes

    def full_disk(self: Path, data: bytes) -> int:
        if self.name == "metadata.json":
            raise OSError("No space left on device")
        return real(self, data)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_bytes", full_disk)
        asyncio.run(install.prepare_extension())
    assert (folder / "extension.js").exists()
    asyncio.run(install.prepare_extension())
    assert _files(folder) == _files(BUNDLED_EXTENSION_DIR)


@pytest.mark.parametrize("link", ["", "extension.js"])
def test_a_symlink_is_refused(gnome: Gnome, tmp_path: Path, link: str) -> None:
    elsewhere = tmp_path / "elsewhere"
    folder = install.extension_dir()
    if link:
        folder.mkdir(parents=True)
        elsewhere.write_text("mine")
        (folder / link).symlink_to(elsewhere)
    else:
        elsewhere.mkdir()
        folder.parent.mkdir(parents=True)
        folder.symlink_to(elsewhere)
    before = _files(tmp_path)
    with pytest.raises(ExtensionInstallRefused):
        install.install_extension()
    assert _files(tmp_path) == before
    assert not install.pending_marker().exists()


def test_the_flatpak_writes_to_the_hosts_folder(
    gnome: Gnome, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(paths, "is_flatpak", lambda: True)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("HOST_XDG_DATA_HOME", raising=False)
    share = tmp_path / ".local" / "share"
    assert install.extension_dir() == share / "gnome-shell" / "extensions" / EXTENSION_UUID
    # A host that keeps its data elsewhere: Flatpak passes that on.
    monkeypatch.setenv("HOST_XDG_DATA_HOME", "/data/me")
    assert paths.host_data_home() == Path("/data/me")


def test_the_flatpak_may_reach_exactly_what_this_module_uses() -> None:
    manifest = Path(__file__).parents[3] / "packaging/flathub/io.github.milnet01.Perch.yml"
    grants = manifest.read_text()
    assert f"--filesystem=xdg-data/gnome-shell/extensions/{EXTENSION_UUID}:create\n" in grants
    assert f"--talk-name={SHELL_EXTENSIONS_NAME}\n" in grants
