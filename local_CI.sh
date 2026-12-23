#!/usr/bin/env bash
#
# local_CI.sh — run the same checks as .github/workflows/ci.yml, locally,
# BEFORE pushing. Catches ruff/mypy/pytest/packaging failures here so a push
# doesn't burn a CI run to tell us what we could have known in 30 seconds.
# Goal: a green local_CI implies a green CI.
#
# HARD RULE: keep this script in lockstep with .github/workflows/ci.yml. If you
# edit one, edit the other in the SAME commit — drift between them defeats the
# entire purpose of the script.
#
# Behaviour vs CI: a CI job stops at its first failing step (the runner shell
# uses `bash -e`). This script instead runs EVERY check and lists all failures
# at the end, so a single local run tells you everything to fix rather than one
# thing at a time. The pass/fail verdict (exit status) is identical to CI.
#
# The test job runs once per interpreter in ci.yml's matrix, exactly as CI
# does. The versions are READ from ci.yml rather than listed here, so the two
# cannot drift; each gets a uv-managed venv under .venvs/py<version> holding
# the same `-e .[dev]` install CI performs. A version CI tests and this box
# cannot build is a FAILURE, never a silent skip -- a matrix entry that
# quietly drops is the hole this closes (CI run 33145715623: a green local run
# under 3.13 preceded a 3.14-only failure).
#
# One deliberate deviation remains:
#   - Live tests: the pytest step excludes the `x11`/`kwin` markers (see the
#     note at that step). CI installs no compositor so those tests skip there;
#     excluding them locally keeps the "green local ⟹ green CI" implication.
#
# --docs runs the documentation job ALONE, for a documentation-only push. The
# machine-wide pre-push hook selects it through two git config keys this repo
# sets (see docs/contributing-dev-setup.md):
#   git config ants.gate.docsMode --docs
#   git config ants.gate.docsGlob 'docs/*.md|*.md|LICENSE'
# The glob is deliberately narrow: data/*.metainfo.xml is NOT documentation
# here, because appstreamcli validates it in the packaging job -- it is a gate
# input wearing an XML extension. A wrong guess here must cost time, never
# coverage, so anything not listed takes the full gate.
#
# Output is quiet by default: one PASS line per check, and for a failing check
# the tail of its output plus the path of its full log. Whoever reads the run --
# a person, or a Claude session behind the pre-push hook -- needs the verdict
# and the failures, not every passing check's output. -v / --verbose streams
# every check's output as it runs.

set -uo pipefail
cd "$(dirname "$0")" || exit 2

DOCS_ONLY=false
VERBOSE=false
for arg in "$@"; do
  case "$arg" in
    --docs)       DOCS_ONLY=true ;;
    -v|--verbose) VERBOSE=true ;;
    *)            printf 'usage: %s [--docs] [-v|--verbose]\n' "$0" >&2; exit 2 ;;
  esac
done

# Use the project's .venv (the documented dev environment, see
# docs/contributing-dev-setup.md) if present, so python/ruff/mypy/pytest all
# resolve to the interpreter the editable `perch` install lives in — the local
# equivalent of CI's `pip install -e ".[dev]"`. We prepend .venv/bin to PATH
# directly rather than sourcing .venv/bin/activate: activate bakes in an
# absolute VIRTUAL_ENV that silently points at the wrong bin dir if the
# checkout was ever moved, sending pytest to the system interpreter.
#
# A detached worktree (the pre-push hook gates the tip being pushed in one, so
# the gate sees the commit rather than the dirty tree) has no .venv of its own
# -- .venv is gitignored and therefore never checked out. Fall back to the main
# worktree's .venv in that case, otherwise every check that needs the editable
# `perch` install fails to import it and the gate reports a false failure.
VENV_DIR=""
if [[ -x .venv/bin/python ]]; then
  VENV_DIR="$PWD/.venv"
else
  _common_dir=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null || true)
  if [[ -n $_common_dir && -x "${_common_dir%/.git}/.venv/bin/python" ]]; then
    VENV_DIR="${_common_dir%/.git}/.venv"
  fi
fi
if [[ -z "${VIRTUAL_ENV:-}" && -n $VENV_DIR ]]; then
  export VIRTUAL_ENV="$VENV_DIR"
  export PATH="$VIRTUAL_ENV/bin:$PATH"
  hash -r 2>/dev/null || true
fi

# --- pretty output (plain when not a TTY) ------------------------------------
if [[ -t 1 ]]; then
  RED=$'\e[31m'; GREEN=$'\e[32m'; BOLD=$'\e[1m'; RESET=$'\e[0m'
else
  RED=''; GREEN=''; BOLD=''; RESET=''
fi

PYTHON="$(command -v python || command -v python3)"
FAILED=()
# One log per check. Outside the checkout, because the pre-push hook runs this
# script in a throwaway worktree and a log inside it would vanish with it.
# Removed on a green run, kept on a red one for the FAIL lines to point at.
LOG_DIR=$(mktemp -d "${TMPDIR:-/tmp}/perch-local-ci.XXXXXX") ||
  { printf 'local_CI.sh: cannot create a log directory\n' >&2; exit 2; }
FAIL_TAIL=60

# CI runs the test job once per entry in its `python-version` matrix. Read those
# versions out of ci.yml so adding one to the matrix cannot leave this script
# testing the old set.
mapfile -t MATRIX < <(
  sed -n '/python-version: \[/p' .github/workflows/ci.yml |
    grep -o '[0-9]\+\.[0-9]\+' | sort -u -V
)

# Progress for `quiet-machine queue`: one task per `run` line below, the pytest
# line once per interpreter. Counted from this file, so a new check is included.
# Does nothing where quiet-machine is absent.
progress() { command -v quiet-machine >/dev/null && quiet-machine tasks "$1" || true; }
# "[r]un" keeps tools/ci_lockstep_check.py from reading this line as a check.
count_checks() { grep -cE '^ *(&& )?[r]un "'; }
if $DOCS_ONLY; then
  progress "$(sed '/^\$DOCS_ONLY && verdict/q' local_CI.sh | count_checks)"
else
  progress "$(($(count_checks <local_CI.sh) - 1 + ${#MATRIX[@]}))"
fi

run() {  # run "<label>" <command...>
  local label="$1"; shift
  if $VERBOSE; then
    printf '%s\n' "${BOLD}== ${label} ==${RESET}"
    if "$@"; then
      printf '   %sPASS%s: %s\n\n' "$GREEN" "$RESET" "$label"
    else
      printf '   %sFAIL%s: %s\n\n' "$RED" "$RESET" "$label"
      FAILED+=("$label")
    fi
    progress +1
    return
  fi
  local log="$LOG_DIR/${label//[^[:alnum:]]/_}.log"
  if "$@" >"$log" 2>&1; then
    printf '   %sPASS%s: %s\n' "$GREEN" "$RESET" "$label"
  else
    printf '   %sFAIL%s: %s -- last %d lines (full log: %s)\n' \
      "$RED" "$RESET" "$label" "$FAIL_TAIL" "$log"
    tail -n "$FAIL_TAIL" "$log" | sed 's/^/   | /'
    printf '\n'
    FAILED+=("$label")
  fi
  progress +1
}

need() {  # need <tool> "<install hint>" — records a failure if the tool is absent
  local tool="$1" hint="$2"
  if ! command -v "$tool" >/dev/null 2>&1; then
    printf '%s\n\n' "${RED}   MISSING TOOL: ${tool} — install with: ${hint}${RESET}"
    FAILED+=("missing:${tool}")
    return 1
  fi
}

verdict() {  # verdict "<label>" -- print the summary and exit
  local label="$1"
  if ((${#FAILED[@]})); then
    printf '%s\n' "${RED}${BOLD}${label} FAILED — ${#FAILED[@]} check(s) below. Fix before pushing.${RESET}"
    for f in "${FAILED[@]}"; do printf '  %s- %s%s\n' "$RED" "$f" "$RESET"; done
    if $VERBOSE; then rm -rf "$LOG_DIR"; else printf 'Full logs: %s\n' "$LOG_DIR"; fi
    exit 1
  fi
  rm -rf "$LOG_DIR"
  printf '%s\n' "${GREEN}${BOLD}All ${label} checks passed — safe to push.${RESET}"
  exit 0
}

# ==== job: docs (ci.yml) =====================================================
# Every relative link in the docs set resolves, and no retired or forbidden
# string has crept outside the documents that exist to record it. Stdlib-only,
# so it needs neither the venv nor a system package; of this job's checks only
# eslint needs more (Node.js and npm). The wider drift scan (does a doc still
# match the shipped code; is a swapped library in prose history or a live claim) needs a
# reader and is the global debt-sweep and check-doc-facts skills' job.
run "docs check (links + drift)" "$PYTHON" tools/docs_check.py
# Mirrors ci.yml's docs job: every file .claude/bump.json lists carries
# pyproject's version, so a hand edit that breaks the lockstep is caught
# before push rather than at release time.
run "version lockstep" "$PYTHON" tools/version_lockstep_check.py
# Mirrors ci.yml's docs job: the packages agree with pyproject on dependency
# floors and install the same data files.
run "packaging lockstep" "$PYTHON" tools/packaging_lockstep_check.py
# Mirrors ci.yml's docs job. `npm ci` is skipped when node_modules is already
# current, which keeps a repeat run fast.
eslint_js() {
    [[ -x node_modules/.bin/eslint && node_modules/.package-lock.json -nt package-lock.json ]] \
        || npm ci --no-audit --no-fund --silent
    npx eslint src/perch/backend/kwin/script src/perch/backend/mutter/extension
}
run "eslint (compositor JavaScript)" eslint_js

$DOCS_ONLY && verdict "docs"

# ==== job: test (ci.yml) =====================================================
if ((${#MATRIX[@]} == 0)); then
  printf '%s\n\n' "${RED}   could not read the python-version matrix from .github/workflows/ci.yml${RESET}"
  FAILED+=("matrix:unreadable")
fi

# Each matrix interpreter gets its own venv holding the same `-e .[dev]`
# install CI does. They live beside the main worktree's .venv (never inside a
# detached pre-push worktree, which is thrown away) and are gitignored.
GATE_ROOT="${VENV_DIR:-$PWD}"; GATE_ROOT="${GATE_ROOT%/.venv}"

matrix_bin() {  # matrix_bin <version> — print its venv's bin dir, building it if needed
  local ver="$1"
  local dir="$GATE_ROOT/.venvs/py$ver"
  mkdir -p "$GATE_ROOT/.venvs" || return 1
  # The editable install always points at the main worktree, never at a
  # pre-push worktree that is deleted when the gate ends; the lock stops two
  # gates running at once from building the same venv together.
  (
    flock 9 || exit 1
    if [[ ! -x $dir/bin/python ]]; then
      uv venv --python "$ver" "$dir" >/dev/null 2>&1 || exit 1
    fi
    # Cheap when already satisfied; this is the local `pip install -e ".[dev]"`.
    uv pip install --quiet --python "$dir/bin/python" -e "${GATE_ROOT}[dev]" >/dev/null
  ) 9>"$dir.lock" || return 1
  printf '%s/bin' "$dir"
}

# The venvs' editable install points at the main worktree, so put this
# checkout's own src first: the gate tests the commit it runs in.
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"

need uv "curl -LsSf https://astral.sh/uv/install.sh | sh"

# ==== job: lint (ci.yml) =====================================================
# Once, not per interpreter: ruff and mypy target 3.12 whatever runs them.
if BIN=$(matrix_bin 3.14); then
  run "ruff"                  env PATH="$BIN:$PATH" ruff check .
  run "mypy"                  env PATH="$BIN:$PATH" mypy
  run "intent-dispatch audit" "$BIN/python" tools/intent_dispatch_audit.py
  # The hard rule above says this script and ci.yml must never drift. This is
  # what enforces it: until it existed, a check added to ci.yml alone still let
  # this script print "safe to push".
  run "CI/local lockstep"     "$BIN/python" tools/ci_lockstep_check.py
else
  printf '%s\n\n' "${RED}   LINT: could not build .venvs/py3.14, which the lint checks run in${RESET}"
  FAILED+=("lint:venv")
fi

# ==== job: test, once per interpreter ========================================
for ver in "${MATRIX[@]}"; do
  if ! BIN=$(matrix_bin "$ver"); then
    printf '%s\n\n' "${RED}   MATRIX ${ver}: could not build .venvs/py${ver} — CI tests this version and this run did not${RESET}"
    FAILED+=("matrix:${ver}")
    continue
  fi
  # The `x11` / `kwin` markers gate LIVE integration tests that spawn a real
  # Xvfb+openbox / kwin_wayland session. CI installs neither compositor, so
  # those tests skip there — but this dev box has openbox installed, so they
  # would run (and they are live + flaky). Exclude them so a green local_CI
  # implies a green CI (the whole point of the gate); run them deliberately
  # with `pytest -m x11`. DBUS_SESSION_BUS_ADDRESS points at nothing, as in
  # ci.yml: no test may reach this desktop's real session bus. `timeout`
  # stops a hang: the suite takes seconds, so a run past ten minutes is a hang
  # and fails rather than stalling the push (CI's job limit is looser because
  # it also installs)
  # (PERC-0088); pyproject's faulthandler_timeout has already printed where.
  run "pytest ($ver)" timeout --kill-after=10 600 \
    env PATH="$BIN:$PATH" QT_QPA_PLATFORM=offscreen \
    DBUS_SESSION_BUS_ADDRESS=unix:path=/nonexistent/perch-test-bus \
    pytest -ra -m "not x11 and not kwin and not sway and not hyprland and not gnome"
done

# ==== job: packaging (ci.yml) ================================================
need appstreamcli "zypper in appstream" \
  && run "appstreamcli validate (metainfo)" \
       appstreamcli validate --no-net data/io.github.milnet01.Perch.metainfo.xml

need desktop-file-validate "zypper in desktop-file-utils" \
  && run "desktop-file-validate" \
       desktop-file-validate data/io.github.milnet01.Perch.desktop

need yamllint "zypper in python3-yamllint" \
  && run "yamllint (Flatpak manifest)" \
       yamllint -d "{extends: relaxed, rules: {line-length: disable}}" \
       packaging/flathub/io.github.milnet01.Perch.yml

need rpmspec "zypper in rpm-build" \
  && run "rpmspec parse (OBS spec)" \
       bash -c 'rpmspec -P packaging/rpm/perch.spec > /dev/null'

run "PKGBUILD bash -n (release)" bash -n packaging/aur/PKGBUILD
run "PKGBUILD bash -n (git)"     bash -n packaging/aur/perch-git/PKGBUILD

run "KWin script metadata.json well-formedness" \
  "$PYTHON" -c 'import json; json.load(open("src/perch/backend/kwin/script/metadata.json"))'

# ==== verdict ================================================================
verdict "CI"
