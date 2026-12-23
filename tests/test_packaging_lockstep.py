"""``tools/packaging_lockstep_check.py`` notices each kind of drift."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOL = "tools/packaging_lockstep_check.py"

PKGBUILD = "packaging/aur/PKGBUILD"
GIT_SRCINFO = "packaging/aur/perch-git/.SRCINFO"
SPEC = "packaging/rpm/perch.spec"
MANIFEST = "packaging/flathub/io.github.milnet01.Perch.yml"
WARNING_ICON = "data/icons/hicolor/symbolic/status/perch-tray-warning-symbolic.svg"


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    for directory in ("data", "packaging", "src/perch/backend/kwin/script"):
        shutil.copytree(
            ROOT / directory,
            tmp_path / directory,
            ignore=shutil.ignore_patterns(".build", ".repo", ".flatpak-builder"),
        )
    (tmp_path / "tools").mkdir()
    for name in (TOOL, "pyproject.toml"):
        shutil.copy2(ROOT / name, tmp_path / name)
    return tmp_path


def _check(tree: Path) -> tuple[int, str]:
    done = subprocess.run(
        [sys.executable, str(tree / TOOL)], capture_output=True, text=True, timeout=60
    )
    assert not done.stderr
    return done.returncode, done.stdout


def _replace(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_the_committed_packaging_agrees(tree: Path) -> None:
    returncode, out = _check(tree)
    assert returncode == 0, out


@pytest.mark.parametrize(
    ("path", "old", "new", "expected"),
    [
        (PKGBUILD, "python-qasync>=0.28", "python-qasync>=0.27", "python-qasync floor is 0.27"),
        (PKGBUILD, "    'python-regex>=2020.11.13'\n", "", "does not require python-regex"),
        (PKGBUILD, "hatchling>=1.24", "hatchling>=1.20", "python-hatchling floor is 1.20"),
        (GIT_SRCINFO, "depends = pyside6>=6.8", "depends = pyside6", "pyside6 floor is absent"),
        (SPEC, "python3-pyside6 >= 6.8", "python3-pyside6 >= 6.7", "python3-pyside6 floor is 6.7"),
        (SPEC, "Requires:       python3-xlib", "Requires: foo\nRequires: python3-xlib", "foo"),
        (SPEC, f"install -Dm644 {WARNING_ICON}", "true", f"does not install {WARNING_ICON}"),
        (MANIFEST, "share/perch/kwin/metadata.json", "share/perch/metadata.json", "not shared"),
        ("pyproject.toml", '"tomlkit>=0.13,<1"', '"tomlkit>=0.14,<1"', "pyproject.toml has 0.14"),
        ("pyproject.toml", '"tomlkit>=0.13,<1"', '"newdep>=1"', "newdep has no entry"),
    ],
)
def test_drift_is_reported(tree: Path, path: str, old: str, new: str, expected: str) -> None:
    _replace(tree / path, old, new)
    returncode, out = _check(tree)
    assert returncode == 1
    assert expected in out


def test_a_new_icon_must_be_installed_by_every_package(tree: Path) -> None:
    icon = "data/icons/hicolor/symbolic/status/perch-tray-new-symbolic.svg"
    (tree / icon).touch()
    returncode, out = _check(tree)
    assert returncode == 1
    assert out.count(f"does not install {icon}") == 4
