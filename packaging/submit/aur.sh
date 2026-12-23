#!/usr/bin/env bash
# AUR submission — push packaging/aur/PKGBUILD (or packaging/aur/perch-git/)
# to the matching AUR repository.
#
# Preconditions:
#   * SSH key registered on your AUR account at
#     https://aur.archlinux.org/account/  (add your public key under
#     "My Account" → "SSH Public Key").
#   * git knows to use that key for aur.archlinux.org. Either:
#       - Put it in ~/.ssh/config:
#           Host aur.archlinux.org
#               IdentityFile ~/.ssh/aur_ed25519
#               User aur
#       - Or ensure your default SSH identity is the registered one.
#   * The package does not yet exist on AUR → the first push creates
#     it; subsequent pushes update it.
#
# Idempotent: re-runs overwrite the AUR-side branch with the current
# packaging/aur/<pkg>/ contents plus a fresh .SRCINFO.

set -euo pipefail

usage() {
    cat <<'HELP'
Usage: packaging/submit/aur.sh <perch|perch-git>

Pushes the selected PKGBUILD + .SRCINFO to
  ssh://aur@aur.archlinux.org/<pkgname>.git

Environment:
  AUR_DRY_RUN=1   Do everything except the final `git push`.
  AUR_REMOTE      Override the AUR remote URL.
HELP
}

if [[ $# -ne 1 ]]; then
    usage >&2
    exit 2
fi

case "$1" in
    -h|--help) usage; exit 0 ;;
    perch) PKG_DIR="packaging/aur" ; PKGNAME="perch" ;;
    perch-git) PKG_DIR="packaging/aur/perch-git" ; PKGNAME="perch-git" ;;
    *) usage >&2 ; exit 2 ;;
esac

REPO_ROOT="$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"
cd "$REPO_ROOT"

if [[ ! -f "$PKG_DIR/PKGBUILD" ]]; then
    echo "error: missing $PKG_DIR/PKGBUILD" >&2
    exit 1
fi

if [[ ! -f "$PKG_DIR/.SRCINFO" ]]; then
    echo "error: missing $PKG_DIR/.SRCINFO — regenerate with 'makepkg --printsrcinfo > .SRCINFO'" >&2
    exit 1
fi

# .SRCINFO is what the AUR actually reads, and it is copied verbatim below,
# so check it before anything leaves the machine. The version lockstep covers
# pkgver and source for the release package; regenerating .SRCINFO covers
# everything else (depends, sums) wherever makepkg exists.
if [[ "$PKGNAME" == "perch" ]]; then
    python3 tools/version_lockstep_check.py
    # The lockstep cannot see the digest: a version bump leaves the previous
    # release's there until it is re-pinned.
    URL="$(sed -n 's/^\tsource = .*:://p' "$PKG_DIR/.SRCINFO")"
    if ! DIGEST="$(curl -fsSL --connect-timeout 10 --max-time 120 "$URL" | sha256sum | cut -d' ' -f1)"; then
        echo "error: could not fetch $URL -- is the release tagged and pushed?" >&2
        exit 1
    fi
    for f in PKGBUILD .SRCINFO; do
        if ! grep -qF "$DIGEST" "$PKG_DIR/$f"; then
            echo "error: $PKG_DIR/$f does not carry the release tarball's sha256, $DIGEST" >&2
            exit 1
        fi
    done
fi
if command -v makepkg >/dev/null 2>&1; then
    if ! diff -u "$PKG_DIR/.SRCINFO" <(cd "$PKG_DIR" && makepkg --printsrcinfo); then
        echo "error: $PKG_DIR/.SRCINFO does not match its PKGBUILD -- regenerate it" >&2
        exit 1
    fi
else
    echo "warning: makepkg not found; $PKG_DIR/.SRCINFO was not regenerated and compared" >&2
fi

REMOTE="${AUR_REMOTE:-ssh://aur@aur.archlinux.org/$PKGNAME.git}"

# Use a scratch clone so the user's main checkout is not touched.
SCRATCH="$(mktemp -d -t perch-aur-$PKGNAME-XXXX)"
trap 'rm -rf "$SCRATCH"' EXIT

echo ">> cloning AUR remote: $REMOTE"
# The AUR serves a package that does not exist yet as an empty repository, so
# a failed clone is a real error: network, SSH key or URL.
if ! git clone "$REMOTE" "$SCRATCH/repo"; then
    echo "error: could not clone $REMOTE" >&2
    exit 1
fi

# Copy PKGBUILD + .SRCINFO (and any extra files like perch.install).
cp "$PKG_DIR/PKGBUILD" "$SCRATCH/repo/PKGBUILD"
cp "$PKG_DIR/.SRCINFO" "$SCRATCH/repo/.SRCINFO"
[[ -f "$PKG_DIR/perch.install" ]] && cp "$PKG_DIR/perch.install" "$SCRATCH/repo/perch.install"

git -C "$SCRATCH/repo" add -A
if git -C "$SCRATCH/repo" diff --cached --quiet; then
    echo ">> no changes to submit — AUR repo is already current."
    exit 0
fi

# Uses your git identity; git refuses to commit when none is configured.
git -C "$SCRATCH/repo" commit -m "release: $PKGNAME $(grep -m1 '^pkgver=' $PKG_DIR/PKGBUILD | cut -d= -f2)"

echo ">> staged commit in scratch clone:"
git -C "$SCRATCH/repo" --no-pager log -1 --stat

if [[ "${AUR_DRY_RUN:-0}" == "1" ]]; then
    echo ">> AUR_DRY_RUN=1 — skipping push."
    exit 0
fi

read -r -p ">> push to $REMOTE ? [y/N] " confirm
case "$confirm" in
    y|Y|yes|YES) ;;
    *) echo "aborted."; exit 1 ;;
esac

# The AUR accepts only master; the clone's branch follows init.defaultBranch.
git -C "$SCRATCH/repo" push origin HEAD:master
echo ">> pushed. AUR listing: https://aur.archlinux.org/packages/$PKGNAME"
