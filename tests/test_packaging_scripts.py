"""The packaging shell scripts, run against stub commands.

Each script is copied into a scratch tree and run with fakes for the tools
that would build, download or publish something, so nothing leaves the test.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _stub(bin_dir: Path, name: str, body: str) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    path = bin_dir / name
    path.write_text(f"#!/bin/bash\n{body}\n", encoding="utf-8")
    path.chmod(0o755)


def _copy(tree: Path, *relative: str) -> None:
    for rel in relative:
        target = tree / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, target)


def _run(
    tree: Path, script: str, *args: str, stdin: str = "", **env: str
) -> subprocess.CompletedProcess[str]:
    """Run ``script`` from ``tree``, with ``tree/bin`` first on PATH."""
    return subprocess.run(
        ["bash", str(tree / script), *args],
        cwd=tree,
        env={
            "PATH": f"{tree / 'bin'}:{os.environ['PATH']}",
            "HOME": str(tree),
            "TMPDIR": str(tree),
            **env,
        },
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
    )


# --- AppImage ----------------------------------------------------------------

#: Stands in for python3 and for the build venv's python and pip.
_FAKE_PYTHON = """
case "$*" in
  *tomllib*) echo 9.9.9 ;;
  *"pip wheel"*) mkdir -p "${@: -1}"; touch "${@: -1}/perch-9.9.9-py3-none-any.whl" ;;
  "-m venv "*) mkdir -p "$3/bin"; cp "$0" "$3/bin/python"; cp "$0" "$3/bin/pip" ;;
  *python_appimage\\ build*) mkdir -p Perch-x86_64 ;;
  *ensure_appimagetool*) echo "$FAKE_APPIMAGETOOL" ;;
esac
"""


def test_appimage_refuses_a_runtime_stub_with_the_wrong_hash(tmp_path: Path) -> None:
    _copy(
        tmp_path,
        "packaging/appimage/build.sh",
        "packaging/appimage/entrypoint.sh",
        "packaging/appimage/harvest-libs.sh",
        "packaging/appimage/perch.desktop",
        "data/icons/hicolor/scalable/apps/io.github.milnet01.Perch.svg",
    )
    bin_dir = tmp_path / "bin"
    _stub(bin_dir, "python3", _FAKE_PYTHON)
    _stub(
        bin_dir,
        "podman",
        'for a in "$@"; do\n'
        '  [[ "$a" != *:/out:z ]] || touch "${a%:/out:z}/host-provided.txt"\n'
        "done",
    )
    _stub(bin_dir, "curl", 'while [ "$1" != -o ]; do shift; done; echo tampered > "$2"')
    _stub(bin_dir, "appimagetool", 'touch "${@: -1}"')

    done = _run(
        tmp_path,
        "packaging/appimage/build.sh",
        CONTAINER=str(bin_dir / "podman"),
        FAKE_APPIMAGETOOL=str(bin_dir / "appimagetool"),
    )

    assert done.returncode != 0
    assert "sha256" in done.stderr
    assert not list((tmp_path / "dist").iterdir()), "packed an AppImage around an unverified stub"


def test_appimage_entrypoint_becomes_the_interpreter(tmp_path: Path) -> None:
    """A signal sent to the AppImage must reach Perch, not a parent shell.

    python-appimage's own ``usr/bin/python3.x`` is a shell wrapper that stays as
    the parent, so the entry point has to go past it (PERC-0094).
    """
    source = (ROOT / "packaging/appimage/entrypoint.sh").read_text(encoding="utf-8")
    _stub(tmp_path / "opt/python3.99/bin", "python3.99", "echo $$")
    interpreter = tmp_path / "usr/bin/python3.99"
    _stub(interpreter.parent, interpreter.name, '"$APPDIR/opt/python3.99/bin/python3.99" "$@"')
    script = tmp_path / "AppRun"
    script.write_text(
        source.replace("{{ python-executable }}", str(interpreter)), encoding="utf-8"
    )
    with subprocess.Popen(
        ["bash", str(script)],
        env={"PATH": os.environ["PATH"], "APPDIR": str(tmp_path)},
        stdout=subprocess.PIPE,
        text=True,
    ) as launched:
        out, _ = launched.communicate(timeout=60)
    assert int(out) == launched.pid


# --- Flatpak -----------------------------------------------------------------

#: ``flatpak``: the ldd smoke check exits with $LDD_RC; build-bundle writes its file.
_FAKE_FLATPAK = """
case "$*" in
  *--command=sh*) exit "$LDD_RC" ;;
  build-bundle*) echo bundle > "${@: -3:1}" ;;
esac
"""


def _flatpak_build(tree: Path, ldd_rc: int) -> tuple[int, Path]:
    _copy(
        tree,
        "packaging/flathub/flatpak-build.sh",
        "packaging/flathub/io.github.milnet01.Perch.yml",
        "packaging/flathub/python3-deps.yaml",
    )
    _stub(tree / "bin", "flatpak-builder", "exit 0")
    _stub(tree / "bin", "flatpak", _FAKE_FLATPAK)
    bundle = tree / "dist" / "perch.flatpak"
    bundle.parent.mkdir()
    bundle.write_text("from an earlier build", encoding="utf-8")
    done = _run(
        tree,
        "packaging/flathub/flatpak-build.sh",
        LOCAL="0",
        BUNDLE=str(bundle),
        LDD_RC=str(ldd_rc),
    )
    return done.returncode, bundle


def test_flatpak_smoke_failure_leaves_no_bundle(tmp_path: Path) -> None:
    returncode, bundle = _flatpak_build(tmp_path, ldd_rc=1)
    assert returncode != 0
    assert not bundle.exists()


def test_flatpak_bundle_is_written_after_a_green_smoke(tmp_path: Path) -> None:
    returncode, bundle = _flatpak_build(tmp_path, ldd_rc=0)
    assert returncode == 0
    assert bundle.read_text(encoding="utf-8") == "bundle\n"


def test_pip_generator_is_refetched_when_its_pin_moves(tmp_path: Path) -> None:
    _copy(tmp_path, "packaging/flathub/generate-pip-sources.sh")
    bin_dir = tmp_path / "bin"
    _stub(bin_dir, "fake-python", "exit 0")
    _stub(bin_dir, "flatpak", "exit 1")  # stop once the generator is in place
    _stub(
        bin_dir,
        "curl",
        'while [ "$1" != -o ]; do shift; done; echo "$3" >> "$HOME/fetched"; touch "$2"',
    )
    for ref in ("aaaa", "aaaa", "bbbb"):
        _run(
            tmp_path,
            "packaging/flathub/generate-pip-sources.sh",
            GEN_REF=ref,
            PYGEN=str(bin_dir / "fake-python"),
        )
    fetched = (tmp_path / "fetched").read_text(encoding="utf-8").splitlines()
    assert [url.split("/")[5] for url in fetched] == ["aaaa", "bbbb"]


# --- AUR ---------------------------------------------------------------------


def _aur(
    tree: Path, package: str, remote: Path, *, dry_run: bool
) -> subprocess.CompletedProcess[str]:
    pkg_dir = "packaging/aur" if package == "perch" else "packaging/aur/perch-git"
    _copy(tree, "packaging/submit/aur.sh")
    for name in ("PKGBUILD", ".SRCINFO"):
        if not (tree / pkg_dir / name).exists():
            _copy(tree, f"{pkg_dir}/{name}")
    # An Arch machine has the real makepkg; this one always agrees.
    _stub(tree / "bin", "makepkg", "cat .SRCINFO")
    config = tree / "gitconfig"
    config.write_text(
        "[user]\nname = Test\nemail = test@example.invalid\n[init]\ndefaultBranch = main\n",
        encoding="utf-8",
    )
    git_env = {"GIT_CONFIG_GLOBAL": str(config), "GIT_CONFIG_SYSTEM": os.devnull}
    subprocess.run(["git", "init", "-q", str(tree)], check=True, env=os.environ | git_env)
    return _run(
        tree,
        "packaging/submit/aur.sh",
        package,
        stdin="y\n",
        AUR_REMOTE=str(remote),
        AUR_DRY_RUN="1" if dry_run else "0",
        **git_env,
    )


def test_aur_stops_when_the_clone_fails(tmp_path: Path) -> None:
    done = _aur(tmp_path, "perch-git", tmp_path / "no-such-remote", dry_run=True)
    assert done.returncode != 0
    assert "no-such-remote" in done.stderr
    assert "staged commit" not in done.stdout


def test_aur_first_push_goes_to_master_whatever_the_default_branch(tmp_path: Path) -> None:
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    done = _aur(tmp_path, "perch-git", remote, dry_run=False)
    assert done.returncode == 0, done.stderr
    heads = subprocess.run(
        ["git", "-C", str(remote), "for-each-ref", "--format=%(refname)"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    assert heads == ["refs/heads/master"]


@pytest.mark.parametrize("served", ["the pinned tarball", "another tarball"])
def test_aur_stable_needs_the_release_tarballs_digest(tmp_path: Path, served: str) -> None:
    """A version bump leaves the previous release's digest behind."""
    pinned = hashlib.sha256(b"the pinned tarball").hexdigest()
    for name in ("PKGBUILD", ".SRCINFO"):
        _copy(tmp_path, f"packaging/aur/{name}")
        path = tmp_path / "packaging/aur" / name
        text = path.read_text(encoding="utf-8")
        old = text.split("sha256sums")[1].splitlines()[0].strip("=() '")
        path.write_text(text.replace(old, pinned), encoding="utf-8")
    lockstep = tmp_path / "tools/version_lockstep_check.py"
    lockstep.parent.mkdir()
    lockstep.touch()
    _stub(tmp_path / "bin", "curl", f"printf %s '{served}'")
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)

    done = _aur(tmp_path, "perch", remote, dry_run=True)

    if served == "the pinned tarball":
        assert done.returncode == 0, done.stderr
    else:
        assert done.returncode != 0
        assert "sha256" in done.stderr
