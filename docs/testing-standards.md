# Testing standard

How Perch's test suite is structured, how it runs headless in CI, and the rules
every new test follows. Config values (dependency pins, marker text, xvfb dims)
are authoritative in [`pyproject.toml`](../pyproject.toml) `[tool.pytest.ini_options]`
and the dev extras — this doc references them rather than restating numbers that
drift.

## Stack

- **pytest** as the runner; `testpaths = ["tests"]`.
- **pytest-qt** — supplies the `qapp` / `qtbot` fixtures; `qt_api = "pyside6"`
  pins the Qt binding so tests never import a different wrapper.
- **pytest-asyncio** with `asyncio_mode = "auto"` — every `async def test_*`
  runs on the loop with no per-test `@pytest.mark.asyncio` decorator. Backend
  methods are all awaitables (see [03-backend-interface.md](03-backend-interface.md)),
  so most backend/core tests are `async`.
- **pytest-xvfb** — when the `Xvfb` binary is present, it wraps the whole test
  session in a virtual framebuffer (`xvfb_width`/`xvfb_height` in the ini block)
  and sets `$DISPLAY`. Qt runs under offscreen QPA and ignores it (see below),
  so a stray real-window test can't paint onto the host desktop. The X11
  backend's compliance run does connect to it, once per test. The ini block
  passes `-noreset`: without it Xvfb resets each time its last client leaves,
  writes keymap warnings to a stderr pipe pytest-xvfb never reads, and blocks
  once that pipe is full, which hangs the next connection (PERC-0089).
  `tests/backend/test_session_display.py` fails if the server resets. The live
  `x11` tests spawn their own Xvfb rather than relying on it.

The dev toolchain installs via `pip install -e ".[dev]"` (the `dev` extra in
`pyproject.toml`). See [contributing-dev-setup.md](contributing-dev-setup.md).

## Headless Qt (offscreen QPA)

`tests/conftest.py` calls `os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")`
at collection time, before any `QApplication` is constructed. This keeps UI
tests from compositing a real top-level window onto the host desktop. It uses
`setdefault`, so an explicit `QT_QPA_PLATFORM` in the environment still wins —
which is exactly why CI and `local_CI.sh` both export
`QT_QPA_PLATFORM=offscreen` themselves, belt-and-braces.

## Per-test XDG isolation

The `xdg_env` fixture in `tests/conftest.py` points `$XDG_CONFIG_HOME`,
`$XDG_STATE_HOME`, and `$XDG_CACHE_HOME` at a fresh `tmp_path` tree and deletes
`PERCH_DEBUG` from the environment. A test that touches
config, state, or logs **must** take `xdg_env` so the real user's
`~/.config/perch` is never read or written. A test that reads or writes
anything else under the user's home — the autostart file, installed icons,
KWin scripts — points the matching XDG variable at `tmp_path` as well, and a
test that triggers Perch's exit path patches `logging.shutdown`, which would
otherwise close the pytest process's own log handlers.

## Layout

```
tests/
  conftest.py            offscreen QPA + xdg_env fixture
  fixtures/              shared test data (e.g. commented_config.toml)
  test_*.py              CLI, config loader/roundtrip/schema/atomic-write, logging, paths, autostart
  core/                  backend-agnostic engine: rules, snaps, layouts, profiles, reducer, resolver…
  ui/                    Qt dialog/tray/pane tests (need qtbot + offscreen QPA)
  backend/
    conftest.py          chooses the backends the compliance suite runs against
    fakes/               fake Sway, Hyprland and Mutter transports for that suite
    test_compliance.py   the backend compliance suite (see below)
    test_mock.py         MockBackend driver
    test_select.py       backend picker (select())
    kwin/ x11/ sway/ hyprland/ mutter/   per-backend unit + live-integration tests
```

## Backend compliance suite

`tests/backend/test_compliance.py` is the contract test every `WindowBackend`
must pass. `tests/backend/conftest.py` builds `BACKEND_CLASSES` by lazily
importing each backend and chooses the matrix at collection:

- `mock` always joins.
- `sway`, `hyprland` and `mutter` always join, each against a fake transport
  from `tests/backend/fakes/`, installed before the backend starts. Their
  host probes are never used, so they run the same on every host. The Sway
  fake replaces the `i3ipc` package, which the dev environment does not
  install. The Hyprland fake serves the request and event sockets and puts a
  fake `hyprctl` on `PATH`. The Mutter fake replaces the extension's D-Bus
  proxy. Each fake shows one output and one window.
- `x11` joins only on the private display pytest-xvfb starts, never the
  developer's own. Xvfb runs no window manager, so its window-shape check
  skips and says why.
- `kwin` never joins: its probe is true on any Plasma Wayland desktop, and
  `start()` would load Perch's script into the developer's own KWin. The live
  KWin contract runs against a private `kwin_wayland --virtual` under the
  `kwin` marker instead.

An item a filed backend bug fails is listed in `KNOWN_FAILURES` in the same
file, with its roadmap id, as a strict expected failure: the fix makes it
pass, which fails the run until the entry is removed.

No test outside the live markers may reach the developer's session bus: the
suite must pass with `DBUS_SESSION_BUS_ADDRESS` pointed at nothing. The
`backend` fixture parametrises across that set, so one suite exercises the whole
matrix. Tests that need a synthetically seeded window (`_spawn_window`) guard
with `isinstance(backend, MockBackend)` and skip against live backends — those
assert the mock's driver, not the contract. Adding a backend means making it
pass this suite unchanged; see [03-backend-interface.md](03-backend-interface.md)
§Mock backend and §Capability negotiation.

## Live integration tests (`x11` / `kwin` / `sway` / `hyprland` / `gnome` markers)

These markers gate tests that spawn a **real** compositor:

- `@pytest.mark.x11` — launches `Xvfb` + `openbox` (fixture in
  `tests/backend/x11/conftest.py`); self-skips when those binaries are absent.
- `@pytest.mark.kwin` — spawns a private D-Bus + `kwin_wayland --virtual`
  session (`tests/backend/kwin/conftest.py`). KWin and the backend share a
  temporary `XDG_DATA_HOME`, so Perch's script is never installed into the
  developer's own KWin scripts folder. Each test runs its scenario in a fresh
  Python process, because a second backend start in one process does not
  come up; outcomes are polled against a deadline, not read after a sleep.
- `@pytest.mark.sway`, `@pytest.mark.hyprland`, `@pytest.mark.gnome` — each
  starts its compositor headless on a private runtime directory, home and
  session bus (`tests/backend/live_wayland.py`): Sway on the wlroots headless
  backend, GNOME Shell with `--headless --virtual-monitor` and Perch's
  extension installed into the private home beside a test-only one
  (`tests/backend/gnome_test_extension/`) that runs JavaScript inside the
  Shell for a test, and Hyprland, which has no
  headless mode, nested inside a headless GNOME Shell. Each self-skips when its
  binaries are absent. One `gnome` test runs the checkout's code inside the
  sandbox of the installed Perch Flatpak, and skips without one.

They are **opt-in**: run with `pytest -m x11` (or another marker). They are
excluded by default in `local_CI.sh` (`pytest -m "not x11 and not kwin and not
sway and not hyprland and not gnome"`) because a dev box may have the
compositors installed and would run them live and flaky. **CI does not exclude
them** — it runs `pytest -ra` with no marker filter; it installs `xvfb` but no
compositor, so the live fixtures self-skip and the effect is the same. Live tests therefore give
coverage only on a machine with the compositor present, never a false green.

## Regression tests: reproduce-before-fix

Per [../CLAUDE.md](../CLAUDE.md), a reported bug is fixed **failing-test-first**:
write a test that reproduces the symptom, confirm it fails, then fix and watch it
pass — the test stays as a regression lock. Scaffold these with the
`write-test` skill (test-writer subagent), which creates a
`tests/features/<name>/spec.md` (the behaviour contract) plus its test file —
that directory is created on first use and is not populated yet. Skip the
ceremony only for mechanical one-liners where reproduction is pure overhead.

## The matrix and the push gate

CI (`.github/workflows/ci.yml`) runs the test job once per interpreter in its
matrix, and the lint job (ruff, mypy, the audits) once; `requires-python` floors
at 3.12. `local_CI.sh` does the same, reading the versions out of `ci.yml` and
building a `uv`-managed environment per version under `.venvs/`, so a
version-specific failure cannot slip a green local run. **Hard rule: get
`safe to push` from `./local_CI.sh` before every push** (see [../CLAUDE.md](../CLAUDE.md)
and [contributing-dev-setup.md](contributing-dev-setup.md)). `local_CI.sh` and
`ci.yml` must stay in lockstep — edit both in the same commit.

## What not to do

- **No network in unit tests.** Nothing under `tests/` should open a network
  socket or make an HTTP request — Perch itself makes no network calls, and the
  suite runs fully offline. This is a convention, not a flag-enforced gate: keep
  it green by construction. Compositor transports are exercised via
  `MockBackend` or the gated live markers, never a real remote.
- **No reliance on a real display outside the live markers.** Default
  tests run under offscreen QPA — a real X server or compositor is neither
  assumed nor required. If a test needs
  one, it carries the appropriate marker and its skip guard — it never assumes
  `$DISPLAY`.
- **No touching the real user environment.** Take `xdg_env` for anything that
  reads or writes config/state/cache.
- **No `@pytest.mark.asyncio`** — `asyncio_mode = "auto"` handles it.

## See also

- [03-backend-interface.md](03-backend-interface.md)
- [contributing-dev-setup.md](contributing-dev-setup.md)
- [../CLAUDE.md](../CLAUDE.md)
