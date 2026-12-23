# Contributing — dev setup

How to get a working Perch dev environment and run the checks CI runs.

## Requirements

- **Python `>=3.12`** (see [`docs/01-architecture.md`](01-architecture.md) §Dependencies). Every version from there to the latest stable is supported; CI's matrix lists them.
- A Linux session. Perch is Linux-only by design.
- `git`, a POSIX shell.
- System packages for a Qt runtime.

  openSUSE Tumbleweed:
  ```sh
  sudo zypper install libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 \
      libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 \
      libxcb-shape0 libxcb-xkb1 Mesa-libEGL1 Mesa-libGL1 libdbus-1-3 \
      fontconfig libgthread-2_0-0 krb5
  ```
  Fedora:
  ```sh
  sudo dnf install libxkbcommon-x11 xcb-util-cursor xcb-util-image \
      xcb-util-keysyms xcb-util-renderutil xcb-util-wm libglvnd-egl \
      libglvnd-glx dbus-libs fontconfig freetype
  ```
  Debian 13 or Ubuntu 24.04 (`python3-venv` is for the next section):
  ```sh
  sudo apt install python3-venv libxkbcommon-x11-0 libxcb-cursor0 \
      libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 \
      libxcb-render-util0 libxcb-shape0 libxcb-xkb1 libegl1 libgl1 \
      libdbus-1-3 libfontconfig1 libglib2.0-0 libgssapi-krb5-2
  ```
- `xvfb` if you want to run the full test suite without a real X server.

## Clone + editable install

```sh
git clone https://github.com/milnet01/perch.git
cd perch
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

The editable install gives you `perch` as a console script driven by `src/perch/__main__.py::cli`.

## Smoke-test

```sh
perch --version          # prints: perch <version>
perch --check-config                 # loads (or seeds) ~/.config/perch/config.toml and exits
PERCH_DEBUG=1 perch --check-config   # same, with DEBUG-level logging
perch                                # starts the tray app
```

Fresh-environment behaviour (no existing config) is that `perch --check-config` writes a default `config.toml` into `$XDG_CONFIG_HOME/perch/` and exits `0`. A malformed `config.toml` with no `config.toml.bak` makes it exit non-zero, with a pinpoint error in `$XDG_STATE_HOME/perch/perch.log` and on stderr. Plain `perch` starts on built-in defaults instead and opens Settings with the error.

## Checks CI runs

**Before every push, run [`local_CI.sh`](../local_CI.sh)** — it runs the same
checks as `.github/workflows/ci.yml` (every job), so a failure surfaces locally
in a few minutes instead of burning a CI run.

```sh
./local_CI.sh
```

It runs every check rather than stopping at the first failure like CI does, and
prints `safe to push` only when all pass. Output is quiet: one `PASS` line per
check, and for a failing check the end of its output and the path of its full
log. Logs go in a `perch-local-ci.*` directory under `$TMPDIR` (or `/tmp`); a
green run deletes its own. `./local_CI.sh -v` streams every check's output. It must stay in lockstep with
`ci.yml` — see the hard rule in [`CLAUDE.md`](../CLAUDE.md), which
`tools/ci_lockstep_check.py` enforces mechanically.

**The test job runs once per interpreter in `ci.yml`'s matrix**, as CI does —
the versions are read out of `ci.yml`, so adding one there cannot leave the
gate testing the old set. The lint job (ruff, mypy, the audits) runs once: its
answer does not depend on the interpreter. Each gets a `uv`-managed environment under
`.venvs/py<version>` (gitignored, built on first use, and holding the same
`-e ".[dev]"` install CI performs), so the first run after a matrix change
takes a few minutes to populate and later ones do not. That install always
points at the main checkout, even when the pre-push hook runs the gate in a
throwaway worktree; each run puts its own checkout's `src` first on
`PYTHONPATH`, so it still tests the commit being pushed. A lock stops two
gates building the same environment at once. A version CI tests that
this machine cannot build is reported as a **failure**, never skipped quietly:
a matrix entry that silently drops is exactly the hole that let a 3.14-only
failure through a green 3.13 run (CI run 33145715623). This needs
[`uv`](https://docs.astral.sh/uv/) on `PATH`; it fetches the interpreters
itself.

The project `.venv` is still the environment to point an editor at — the gate
does not use it for the test job.

**A hung test fails the run instead of stalling it.** Any test still running
after 60 seconds prints every thread's stack (`faulthandler_timeout` in
`pyproject.toml`, so CI and a bare `pytest` do it too). Each local test run is
stopped after ten minutes; each CI job has its own `timeout-minutes`.

**The compositor JavaScript is linted with ESLint**, which needs Node.js and
`npm` on `PATH`. The gate runs `npm ci` itself the first time (into the
gitignored `node_modules/`) and whenever `package-lock.json` changes; the
config is `eslint.config.js`, and `docs/05-backend-kwin.md` says why each KWin
global is on its list.

### Documentation-only pushes

`./local_CI.sh --docs` runs the docs job alone: `tools/docs_check.py`, which
verifies every relative link in the docs set resolves and that no retired or
forbidden string has crept outside the documents that record it;
the version and packaging lockstep checks; and ESLint, which may run `npm ci`
first.

The pre-push hook selects it on its own. Two `git config` keys, set per clone,
tell it how:

```sh
git config ants.gate.docsMode --docs
git config ants.gate.docsGlob 'docs/*.md|*.md|LICENSE'
```

Both are required. Without the glob the hook falls back to deciding by file
extension, which would let a lockfile or a workflow ride along as
"documentation". The glob is narrow on purpose: `data/*.metainfo.xml` is **not**
documentation here, because `appstreamcli` validates it in the packaging job.
Anything the glob does not list takes the full gate — a wrong guess must cost
time, never coverage.

Judging whether a doc still matches the shipped code, and whether a swapped
library named in prose is history or a live claim, needs a reader, so neither
is in the gate: the `debt-sweep` and `check-doc-facts` skills do them.

The individual test-job steps, if you want to run them by hand (same order as
CI):

```sh
ruff check .                            # lint
mypy                                    # strict type-check per pyproject.toml
python tools/intent_dispatch_audit.py   # every Intent variant has a real handler
pytest -ra                              # unit tests (conftest defaults QT_QPA_PLATFORM=offscreen)
```

The `tests/test_config_roundtrip.py` fixture exercises the tomlkit comment-preservation contract described in [`docs/02-state-format.md`](02-state-format.md) §Read / write split. A failure there is release-blocking.

## Layout of the tree

| Path | Contents |
|---|---|
| `src/perch/` | Package source. `__main__.py` is the CLI entry; `app.py` is the async `main()` coroutine; `config/` is the config subsystem; `core/` is the backend-agnostic middle of the program. |
| `tests/` | pytest suite; `conftest.py` installs an isolated XDG tree per test. |
| `docs/` | Design docs. Must stay in lockstep with code — see the [no-documentation-debt rule](../CLAUDE.md). |
| `packaging/` | Recipes per channel: AppImage, Flatpak, RPM, AUR, KDE Store, and submission scripts. |
| `data/` | Icons, desktop/metainfo files (progressively populated from M3 onwards). |
| `.claude/` | Claude Code hooks, skills, settings — see [`CLAUDE.md`](../CLAUDE.md). |

## House rules

Summarised from [`CONTRIBUTING.md`](../CONTRIBUTING.md) and [`CLAUDE.md`](../CLAUDE.md):

1. **Docs-first + no-doc-debt.** Every behaviour change updates `docs/` in the same PR.
2. **No debt of any kind** — no `TODO`/`FIXME` without a linked issue, no stubs-that-pretend, no silent workarounds, no suppressed type or lint warnings without an inline reason.
3. **Milestones are discrete.** Exit criteria are defined in [`docs/11-roadmap.md`](11-roadmap.md); a milestone is done only when they all pass in CI.
4. **Python floor is 3.12.** No `requires-python = ">=3.11"` strays, and no `from __future__` import that 3.12 no longer needs — with the deliberate exception of `from __future__ import annotations`, which is still opt-in and is the one Perch modules do use (see [`coding-standards.md`](coding-standards.md)).
5. Forbidden imports (retired libraries and invariants locked in Phase 2 / 2.5 — see [`docs/11-roadmap.md`](11-roadmap.md)): `dbus_next`, `ewmh`, `asyncqt`, `tomli_w`, `PySide6.QtAsyncio`. `asyncio.get_event_loop()` and `asyncio.ensure_future()` from a Qt slot are also forbidden; use `get_running_loop()`, and `qasync.asyncSlot` or `perch.tasks.spawn`, instead.
