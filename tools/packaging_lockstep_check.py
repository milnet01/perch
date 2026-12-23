#!/usr/bin/env python3
"""Prove the distro packages agree on dependencies and installed data files.

Each packaging file is hand-written in its own syntax, so each repeats the
dependency floors and the data-file install list. A missed copy builds cleanly
and fails on the user's machine: a too-old library, or a blank tray icon.

Two questions, both mechanical:

  1. Does every package require each runtime dependency, Python and the build
     backend at pyproject.toml's floor -- no other floor, nothing extra?
  2. Does every package install exactly the shared-data files: what
     pyproject.toml's shared-data table maps, plus the KWin script?

Only floors are compared. pyproject's upper bounds (``<1``) stay out of the
packages on purpose: a distribution ships one version of each library, so a cap
there would make Perch uninstallable rather than pick an older one.

The Flatpak takes its dependencies from pyproject.toml through
generate-pip-sources.sh, so only question 2 applies to it.

Usage: python tools/packaging_lockstep_check.py   (exit 0 clean, 1 with findings)
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PKGBUILDS = ("packaging/aur/PKGBUILD", "packaging/aur/perch-git/PKGBUILD")
SRCINFOS = ("packaging/aur/.SRCINFO", "packaging/aur/perch-git/.SRCINFO")
SPEC = "packaging/rpm/perch.spec"
MANIFEST = "packaging/flathub/io.github.milnet01.Perch.yml"

#: pyproject name -> (Arch name, RPM names). openSUSE and Fedora spell PySide6
#: differently, and the spec carries both behind an %if.
PACKAGE_NAMES: dict[str, tuple[str, tuple[str, ...]]] = {
    "python": ("python", ("python3",)),
    "PySide6": ("pyside6", ("python3-PySide6", "python3-pyside6")),
    "qasync": ("python-qasync", ("python3-qasync",)),
    "sdbus": ("python-sdbus", ("python3-sdbus",)),
    "python-xlib": ("python-xlib", ("python3-xlib",)),
    "tomlkit": ("python-tomlkit", ("python3-tomlkit",)),
    "regex": ("python-regex", ("python3-regex",)),
    "hatchling": ("python-hatchling", ("python3-hatchling",)),
}

#: Runtime requirements only the RPM names: the owner of the icon directories.
RPM_ONLY = {"hicolor-icon-theme"}

KWIN_SCRIPT = "src/perch/backend/kwin/script"

REQUIREMENT = re.compile(r"^([A-Za-z0-9._-]+)\s*(?:>=\s*([0-9.]+))?")
INSTALL = re.compile(r"\binstall -Dm644\s+(\S+)\s+(\S+)")


def _floor(requirement: str) -> tuple[str, str]:
    """Split ``name>=1.2,<2`` into its name and floor ("" when it has none)."""
    match = REQUIREMENT.match(requirement.strip())
    if not match:
        sys.exit(f"FAIL  cannot parse the requirement {requirement!r}")
    return match[1], match[2] or ""


def _pyproject(root: Path) -> dict:
    return tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))


def _shell_array(text: str, name: str) -> dict[str, str]:
    match = re.search(rf"^{name}=\((.*?)^\)", text, re.MULTILINE | re.DOTALL)
    return dict(_floor(item) for item in re.findall(r"'([^']+)'", match[1])) if match else {}


def _tagged(text: str, tag: str, separator: str) -> dict[str, str]:
    lines = re.findall(rf"^\s*{tag}\s*{separator}\s*(\S.*)$", text, re.MULTILINE)
    return dict(_floor(line) for line in lines)


def dependency_findings(root: Path) -> list[str]:
    """Compare every package's floors with pyproject.toml's."""
    project = _pyproject(root)
    runtime = {"python": project["project"]["requires-python"].removeprefix(">=")}
    runtime |= dict(_floor(d) for d in project["project"]["dependencies"])
    build = dict(_floor(d) for d in project["build-system"]["requires"])

    findings = [
        f"pyproject.toml: {name} has no entry in this script's PACKAGE_NAMES"
        for name in runtime | build
        if name not in PACKAGE_NAMES
    ]
    if findings:
        return findings

    arch_runtime = {PACKAGE_NAMES[n][0]: floor for n, floor in runtime.items()}
    arch_build = {PACKAGE_NAMES[n][0]: floor for n, floor in build.items()}
    rpm_runtime = {r: floor for n, floor in runtime.items() for r in PACKAGE_NAMES[n][1]}
    rpm_build = {r: floor for n, floor in build.items() for r in PACKAGE_NAMES[n][1]}

    def compare(path: str, want: dict[str, str], have: dict[str, str], *, exact: bool) -> None:
        for name, floor in want.items():
            if name not in have:
                findings.append(f"{path}: does not require {name}>={floor}")
            elif have[name] != floor:
                findings.append(
                    f"{path}: {name} floor is {have[name] or 'absent'}, pyproject.toml has {floor}"
                )
        if exact:
            for name in sorted(have.keys() - want.keys()):
                findings.append(f"{path}: requires {name}, which pyproject.toml does not")

    for path in PKGBUILDS:
        text = (root / path).read_text(encoding="utf-8")
        compare(path, arch_runtime, _shell_array(text, "depends"), exact=True)
        compare(path, arch_build, _shell_array(text, "makedepends"), exact=False)
    for path in SRCINFOS:
        text = (root / path).read_text(encoding="utf-8")
        compare(path, arch_runtime, _tagged(text, "depends", "="), exact=True)
        compare(path, arch_build, _tagged(text, "makedepends", "="), exact=False)
    spec = (root / SPEC).read_text(encoding="utf-8")
    requires = _tagged(spec, "Requires", ":")
    for name in RPM_ONLY:
        requires.pop(name, None)
    compare(SPEC, rpm_runtime, requires, exact=True)
    compare(SPEC, rpm_build, _tagged(spec, "BuildRequires", ":"), exact=False)
    return findings


def expected_installs(root: Path) -> set[tuple[str, str]]:
    """Every (source, destination below the prefix) a package must install."""
    wheel = _pyproject(root)["tool"]["hatch"]["build"]["targets"]["wheel"]
    pairs: set[tuple[str, str]] = set()
    for source, dest in wheel["shared-data"].items():
        if (root / source).is_dir():
            pairs |= {(f"{source}/{rel}", f"{dest}/{rel}") for rel in _files_below(root / source)}
        else:
            pairs.add((source, dest))
    pairs |= {
        (f"{KWIN_SCRIPT}/{rel}", f"share/perch/kwin/{rel}")
        for rel in _files_below(root / KWIN_SCRIPT)
        if rel != "README.md"
    }
    return pairs


def _files_below(directory: Path) -> list[str]:
    return [p.relative_to(directory).as_posix() for p in directory.rglob("*") if p.is_file()]


def declared_installs(text: str) -> set[tuple[str, str]]:
    """The (source, destination) pairs of a file's ``install -Dm644`` lines.

    Covers all three syntaxes: a shell continuation, a folded YAML scalar, and
    each file's own spelling of the install prefix.
    """
    text = re.sub(r"^\s*#.*$", "", text, flags=re.MULTILINE).replace("\\\n", " ")
    text = text.replace("%{_metainfodir}", "%{_datadir}/metainfo")
    text = text.replace("%{buildroot}%{_datadir}", "share")
    text = text.replace("$pkgdir/usr/", "").replace("${FLATPAK_DEST}/", "")
    pairs = {(source, dest.strip('"')) for source, dest in INSTALL.findall(text)}
    # The licence file is not shared data; each format has its own way to ship it.
    return {(source, dest) for source, dest in pairs if source != "LICENSE"}


def install_findings(root: Path) -> list[str]:
    """Compare every package's install lines with the shared-data files."""
    want = expected_installs(root)
    findings: list[str] = []
    for path in (*PKGBUILDS, SPEC, MANIFEST):
        have = declared_installs((root / path).read_text(encoding="utf-8"))
        for source, dest in sorted(want - have):
            findings.append(f"{path}: does not install {source} to {dest}")
        for source, dest in sorted(have - want):
            findings.append(f"{path}: installs {source} to {dest}, which is not shared data")
    return findings


def main() -> int:
    findings = dependency_findings(ROOT) + install_findings(ROOT)
    if not findings:
        print("packaging lockstep: dependency floors and install lists agree")
        return 0
    print(f"packaging lockstep: {len(findings)} finding(s)")
    for finding in findings:
        print(f"  FAIL  {finding}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
