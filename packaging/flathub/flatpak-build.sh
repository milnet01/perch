#!/usr/bin/env bash
# flatpak-build.sh — build + install + smoke-test the Perch Flatpak locally.
#
# The Flatpak ships as a .flatpak file on the GitHub release, not on Flathub
# (docs/10-packaging.md). This script builds it the way Flathub's builders
# would, so the result is reproducible from pinned sources.
#
#   packaging/flathub/flatpak-build.sh          # build + install --user + smoke
#   packaging/flathub/flatpak-build.sh --run    # ...then launch the tray app
#   LOCAL=0 packaging/flathub/flatpak-build.sh  # build the manifest verbatim
#   BUNDLE=out/perch.flatpak packaging/flathub/flatpak-build.sh
#                                               # ...and write the release file
#
# The build phase runs with NO network -- every source is sha256- or
# commit-pinned. A dependency that slips to an offline-unbuildable sdist
# fails here.
#
# Requires: flatpak-builder, and from Flathub:
#   flatpak install flathub org.freedesktop.Platform//26.08 \
#       org.freedesktop.Sdk//26.08
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
APP_ID="io.github.milnet01.Perch"
MANIFEST="$HERE/${APP_ID}.yml"
BUILDDIR="${BUILDDIR:-$HERE/.build}"
REPODIR="${REPODIR:-$HERE/.repo}"

# Progress for `quiet-machine queue`; does nothing where that tool is absent.
progress() { command -v quiet-machine >/dev/null && quiet-machine tasks "$1" || true; }
# Build, install, three smoke checks, and the release file when asked for.
if [[ -n "${BUNDLE:-}" ]]; then progress 6; else progress 5; fi

if [[ ! -f "$HERE/python3-deps.yaml" ]]; then
    echo "!! python3-deps.yaml missing -- run generate-pip-sources.sh first" >&2
    exit 1
fi

# LOCAL=1 (the default, for dev iteration) builds the CURRENT checkout: it
# rewrites the perch module's git source to file://$REPO at branch HEAD, so
# committed-but-unpushed work can be validated without pushing and re-pinning.
# The committed manifest stays tag+commit pinned for submission.
#
# LOCAL=0 builds it verbatim -- which is what Flathub builds, and the only
# mode that proves anything about the submission. The two CAN disagree: a
# dependency bump in HEAD is invisible to a manifest still pinned to an older
# tag, so every default build stays green while the submission build fails.
# LOCAL=0 is the pre-submit path.
#
# NOTE: a git source builds COMMITTED state -- commit before a LOCAL build.
if [[ "${LOCAL:-1}" == "1" ]]; then
    BRANCH="$(git -C "$REPO" rev-parse --abbrev-ref HEAD)"
    MANIFEST="$HERE/.local-manifest.yml"
    REPO="$REPO" BRANCH="$BRANCH" SRC="$HERE/${APP_ID}.yml" OUT="$MANIFEST" \
        "${PYTHON:-python3}" - <<'PY'
import os, sys, yaml
m = yaml.safe_load(open(os.environ["SRC"]))
repo, branch = os.environ["REPO"], os.environ["BRANCH"]
rewritten = 0
for mod in m["modules"]:
    if isinstance(mod, dict) and mod.get("name") == "perch":
        mod["sources"] = [{"type": "git", "url": f"file://{repo}", "branch": branch}]
        rewritten += 1
# Rename or nest the module and the rewrite matches nothing: the script would
# print its LOCAL banner and build the PINNED TAG instead of the working tree.
if rewritten != 1:
    sys.exit(f"manifest rewrite matched {rewritten} 'perch' modules, expected 1")
yaml.safe_dump(m, open(os.environ["OUT"], "w"), sort_keys=False)
PY
    echo ">> LOCAL build: perch source = file://$REPO @ $BRANCH (HEAD)"
else
    echo ">> SUBMISSION build: manifest verbatim (pinned tag + commit)"
fi

# flatpak-builder clones the git source and runs `git lfs install` in the
# clone. On a machine with a global core.hooksPath (this one uses
# ~/.claude/githooks for the push gate), that clone inherits the hooks
# directory, git-lfs finds a pre-push hook it did not write, refuses to
# overwrite it, and the module fails with exit 2 -- nothing to do with the
# manifest. Neutralising the global git config for the build subprocesses
# avoids it. Flathub's builders have no such global config, so this is a
# local-environment fix and changes nothing about what is built.
#
# The caveat: it also hides global git identity and proxy settings from the
# build. Nothing here commits or fetches through a proxy, so that is free
# today; a module that needed either would have to narrow this.
export GIT_CONFIG_GLOBAL=/dev/null

# A failed run must not leave an earlier build's release file looking current.
[[ -z "${BUNDLE:-}" ]] || rm -f "$BUNDLE"

echo ">> flatpak-builder: build (offline; all sources pinned)"
flatpak-builder \
    --user --force-clean --disable-rofiles-fuse \
    --repo="$REPODIR" \
    "$BUILDDIR" "$MANIFEST"
progress +1

echo ">> install --user from the local repo"
flatpak-builder --user --force-clean --install \
    "$BUILDDIR" "$MANIFEST"
progress +1

# --- Smoke. Three checks, because they fail differently. ---------------------
# `--check-config` returns BEFORE any Qt import (see src/perch/__main__.py), so
# on its own it proves the config layer and nothing about Qt. The import check
# catches a Qt wheel whose shared-library dependencies the runtime does not
# ship -- an ImportError before any window appears, which is the failure mode
# a display-less build cannot otherwise see. It covers only what is imported,
# so the ldd check covers the rest: every bundled library and Qt plugin, which
# Qt loads later and by name. It is also what proves trim-pyside6.sh removed
# nothing a kept library needs.
echo ">> smoke 1/3: perch --version and --check-config"
flatpak run --command=perch "$APP_ID" --version
flatpak run --command=perch "$APP_ID" --check-config
progress +1

echo ">> smoke 2/3: the runtime imports resolve inside the sandbox"
flatpak run --command=python3 "$APP_ID" -c \
    'import PySide6.QtWidgets, PySide6.QtNetwork, PySide6.QtDBus, PySide6.QtSvg, qasync, sdbus, Xlib, tomlkit, regex, perch.instance; print("PERCH_IMPORTS_OK")'
progress +1

echo ">> smoke 3/3: every bundled library finds its dependencies"
# shellcheck disable=SC2016  # expanded inside the sandbox, not here
flatpak run --command=sh "$APP_ID" -c '
    missing=0
    # /app/lib/debug holds split debug symbols, not loadable code: ldd on one
    # crashes the loader and leaves a core dump per file.
    for f in $(find /app/lib -path /app/lib/debug -prune -o -name "*.so*" -type f -print); do
        out=$(ldd "$f" 2>&1 | grep "not found") || continue
        echo "!! $f: $out" >&2
        missing=1
    done
    exit "$missing"'
echo "   all bundled libraries resolve"
progress +1

# Written only once the smoke checks pass, so a file at $BUNDLE is one that
# passed them.
# The release file. --runtime-repo lets `flatpak install perch.flatpak`
# fetch org.freedesktop.Platform itself on a machine that lacks it.
if [[ -n "${BUNDLE:-}" ]]; then
    echo ">> bundle: $BUNDLE"
    mkdir -p "$(dirname "$BUNDLE")"
    flatpak build-bundle \
        --runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo \
        "$REPODIR" "$BUNDLE" "$APP_ID" master
    progress +1
fi

cat <<'EOT'

>> Build + smoke green.

   Manual checks a headless build cannot make (do these before releasing):
     - tray icon appears on a real Plasma session, and its menu opens
     - the KWin script installs to ~/.local/share/kwin/scripts/ on first run
     - a window's geometry is remembered and restored across a close/reopen
     - the config dialog opens and saves

   Run the GUI with: packaging/flathub/flatpak-build.sh --run
EOT

if [[ "${1:-}" == "--run" ]]; then
    echo ">> launching"
    flatpak run "$APP_ID"
fi
