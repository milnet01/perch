#!/usr/bin/env bash
# openSUSE Build Service submission — create / update the
# home:<user>:perch SUBPROJECT from packaging/rpm/perch.spec and the release tarball.
#
# A subproject (home:milnet:perch), not a package in home:milnet. That is
# the convention already used on this account for ants-terminal and
# finbreak, and it gives each project its own repository list -- Perch
# builds RPMs for Tumbleweed and Fedora only, where finbreak also targets
# Debian and Ubuntu.
#
# The subproject must exist before the first run. Create it with:
#   osc meta prj home:<user>:perch -e
#
# Preconditions:
#   * `osc` installed.  On Tumbleweed:
#       SUDO_ASKPASS=/usr/libexec/ssh/ksshaskpass sudo -A \
#           zypper install --no-recommends osc
#   * `osc -A https://api.opensuse.org login` completed (prompts once
#     for your openSUSE account password; osc writes its config with a
#     username + password / token pair). Modern osc uses
#     ~/.config/osc/oscrc; older versions used ~/.oscrc.
#   * The subproject exists (above). The script creates only the package
#     inside it.
#
# This uploads the spec plus the release TARBALL, and uses no OBS source
# service; packaging/rpm/README.md says why one must not come back.
#
# Source0 in the spec is the GitHub archive URL and %autosetup expects
# perch-<version>/, which is exactly what that archive contains -- so
# uploading the tarball is all OBS needs. Re-run this script for each release.

set -euo pipefail

usage() {
    cat <<'HELP'
Usage: packaging/submit/obs.sh [--dry-run]

Env:
  OBS_API       OBS API URL (default: https://api.opensuse.org).
  OBS_USER      OBS username (default: read from osc's own config file).
  OBS_PROJECT   Override the target project (default: home:<OBS_USER>:perch).
HELP
}

[[ "${1:-}" == "-h" || "${1:-}" == "--help" ]] && { usage; exit 0; }
DRY="${1:-}"

REPO_ROOT="$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"
cd "$REPO_ROOT"

if ! command -v osc >/dev/null; then
    echo "error: osc not installed. Install with:" >&2
    echo "  SUDO_ASKPASS=/usr/libexec/ssh/ksshaskpass sudo -A zypper install osc" >&2
    exit 1
fi

# osc moved its config to ~/.config/osc/oscrc; older versions used ~/.oscrc.
# Checking only the old path made this script refuse to run on a machine
# where osc was perfectly well configured.
OSCRC=""
for candidate in "${XDG_CONFIG_HOME:-$HOME/.config}/osc/oscrc" "$HOME/.oscrc"; do
    [[ -f $candidate ]] && { OSCRC="$candidate"; break; }
done
if [[ -z $OSCRC ]]; then
    echo "error: osc is not configured (looked for ~/.config/osc/oscrc and ~/.oscrc). Run:" >&2
    echo "  osc -A https://api.opensuse.org login" >&2
    exit 1
fi

API="${OBS_API:-https://api.opensuse.org}"
# Not $USER: assigning that clobbers the login name for osc, curl and every
# child process.
OBS_USER_NAME="${OBS_USER:-$(awk -F= '/^user/ { gsub(/ /, "", $2); print $2; exit }' "$OSCRC")}"
if [[ -z "$OBS_USER_NAME" && -z "${OBS_PROJECT:-}" ]]; then
    echo "error: no OBS username -- set OBS_USER or add 'user =' to $OSCRC" >&2
    exit 1
fi
PROJECT="${OBS_PROJECT:-home:$OBS_USER_NAME:perch}"
PACKAGE="perch"

echo ">> OBS project: $PROJECT"
echo ">> OBS package: $PACKAGE"

SCRATCH="$(mktemp -d -t perch-obs-XXXX)"
trap 'rm -rf "$SCRATCH"' EXIT

cd "$SCRATCH"

echo ">> checking out project..."
osc -A "$API" co "$PROJECT" || {
    echo "error: cannot access $PROJECT on $API." >&2
    echo "       If it does not exist yet, create the subproject first:" >&2
    echo "         osc -A $API meta prj $PROJECT -e" >&2
    exit 1
}

cd "$PROJECT"
if [[ ! -d "$PACKAGE" ]]; then
    echo ">> creating $PACKAGE package..."
    osc -A "$API" mkpac "$PACKAGE"
fi
cd "$PACKAGE"

# The version comes from pyproject.toml, as in packaging/appimage/build.sh.
VERSION="$(cd "$REPO_ROOT" && python3 -c 'import tomllib; print(tomllib.load(open("pyproject.toml","rb"))["project"]["version"])')"
TARBALL="perch-${VERSION}.tar.gz"
TARBALL_URL="https://github.com/milnet01/perch/archive/v${VERSION}/${TARBALL}"

# Copy the spec. Re-runs overwrite.
cp "$REPO_ROOT/packaging/rpm/perch.spec" ./

echo ">> fetching $TARBALL_URL"
if ! curl -fsSL -o "$TARBALL" "$TARBALL_URL"; then
    echo "error: could not fetch $TARBALL_URL" >&2
    echo "       Is v$VERSION tagged and pushed on GitHub?" >&2
    exit 1
fi

# Drop a stale _service and any older tarball -- OBS keeps whatever was
# committed before, and a leftover source is a build that succeeds against
# the wrong version.
for stale in _service perch-*.tar.gz; do
    [[ "$stale" == "$TARBALL" || ! -e "$stale" ]] && continue
    osc rm --force "$stale" >/dev/null 2>&1 || true
done

# Only "already tracked" is tolerable. Any other failure means osc commit would
# proceed WITHOUT the tarball and OBS would build the previous source -- the
# exact failure the stale-source sweep above exists to prevent.
if ! add_err=$(osc add perch.spec "$TARBALL" 2>&1); then
    grep -qiE 'already (under version control|added|tracked)' <<<"$add_err" || {
        echo "$add_err" >&2
        echo "error: osc add failed -- refusing to commit without the tarball." >&2
        exit 1
    }
fi

echo ">> staged files:"
osc status

if [[ "$DRY" == "--dry-run" ]]; then
    echo ">> --dry-run — skipping commit."
    exit 0
fi

read -r -p ">> commit to $PROJECT/$PACKAGE ? [y/N] " confirm
case "$confirm" in
    y|Y|yes|YES) ;;
    *) echo "aborted."; exit 1 ;;
esac

osc commit -m "release: v$VERSION"

echo ">> committed. OBS will build it on its nodes."
echo ">> track build: $API/package/show/$PROJECT/$PACKAGE"
echo ">>              https://build.opensuse.org/package/show/$PROJECT/$PACKAGE"
