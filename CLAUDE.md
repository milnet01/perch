# CLAUDE.md

## Project

**Perch** — a persistent, compositor-aware window geometry manager for Linux desktops. Sits in the system tray, remembers where each window belongs, and restores geometry (position, size, monitor, virtual desktop) when a window reopens. Also offers snap presets, named layouts, a rules engine, and per-monitor profiles.

Home: https://github.com/milnet01/perch — license: **GPL-3.0-or-later**. Released; `CHANGELOG.md` has release notes.

## Roadmap lives in the store, not the file (hard rule)

`ROADMAP.md` (`PERC-NNNN` items) is a **generated render** of the roadmap store. Never hand-edit it: the next `roadmap_log` write re-renders the whole file and reverts your edit. Change items with `roadmap_log`; query with `roadmap_query`.

Two things that look like bugs but are not. The renderer owns the punctuation of every `**Layman:**` line, so a hand-edited full stop there is reverted. And a byte-identical `ROADMAP.md` right after a migration is correct: the next write re-renders it. To publish the store without changing anything, use `roadmap_log` op `render`; `roadmap_query` with `check_sync:true` says whether the file matches.

`docs/11-roadmap.md` (milestone history, ground rules, research logs) is an ordinary hand-edited document. Many citations from `src/`, `tests/`, `pyproject.toml` and `audit_config.yaml` point into it — do not rename or restructure it casually.

## Docs and code stay in sync (hard rule)

**Reading `docs/` at any commit on `main` tells the reader what the code does at that commit.** Drifting from that is treated as breaking the build.

- Any behavior change lands in the relevant `docs/` file before or with the code. If a request implies behavior no doc covers, propose the doc change first; on a design call, write the doc and let the user review before coding.
- When implementation shows a doc is wrong, fix the doc at once — no "TODO: update doc".
- When a feature ships, turn future tense about it into present tense. Grep for `planned`, `will`, `to be`, `not yet` before declaring work done.
- When a feature is removed, remove every doc reference to it.
- Stale docs noticed in passing get fixed, not walked past.

## Dependency currency (hard rule)

Every dependency — runtime library, dev tool, CI action, Python runtime, base image — runs the **latest stable version**. A cap below latest needs either a **confirmed breakage** (inline reason *and* a Broken-version-register row, same change) or a tested **upper-bound ceiling** (usually `<next-major`) lifted when that version ships. Standard, register and sweep command: [`docs/dependency-policy.md`](docs/dependency-policy.md); packaged-runtime constraints: [`docs/10-packaging.md`](docs/10-packaging.md).

## Never push without a green `local_CI.sh` (hard rule)

`./local_CI.sh` runs every job in `.github/workflows/ci.yml`, the test job once per interpreter in CI's matrix (`uv`-managed environments under `.venvs/`; an interpreter it cannot build fails the gate). Get `safe to push` before every push. If you edit `ci.yml`, edit `local_CI.sh` in the same commit. Dev setup: [`docs/contributing-dev-setup.md`](docs/contributing-dev-setup.md).

## Tech stack

- **Python 3.12+**, **PySide6** (Qt ≥ 6.8) for tray and Qt Widgets dialogs, **`qasync`** so one event loop drives Qt and asyncio.
- **D-Bus:** `sdbus-python` (async). **X11:** `python-xlib` with a small in-tree EWMH wrapper. Why these over the alternatives: `docs/11-roadmap.md` findings log.
- **Packaging:** Hatchling; a Flatpak built into a `.flatpak` file for GitHub releases (not on Flathub); RPM spec for openSUSE OBS (also builds the Fedora RPM); PKGBUILD for AUR.

## Backend-plugin architecture

The core (tray, UI, state, rules engine, hotkeys) is backend-agnostic and talks to the `WindowBackend` interface in `docs/03-backend-interface.md`.

| Backend | Transport | Status |
|---|---|---|
| X11 (any EWMH WM) | `python-xlib` + in-tree EWMH helper | v1 |
| KWin / Plasma Wayland | KWin D-Bus + bundled KWin JS script | v1 |
| Mutter / GNOME Wayland | bundled GNOME Shell extension, installed on a click | new; live-tested headless on GNOME 51 only |
| Sway / wlroots | `swaymsg` | stub, community |
| Hyprland | `hyprctl` | stub, community |

Compositor-specific behavior that fits `WindowBackend` goes in a backend. If it doesn't fit, the interface needs to change — discuss in a doc PR first.

## Project tooling

- **Hooks** (`.claude/settings.json`): `docs-drift-check.sh` (Stop) reminds when unpushed work touches `src/perch/` or `data/` without `docs/` or `CLAUDE.md`; it never blocks. `python-post-edit.sh` runs `ruff check` on each edited `.py` file.
- **Doc drift** — the global `debt-sweep` and `check-doc-facts` skills, after non-trivial doc changes and before `cut-release`. Perch's retired library and KWin API names are the `dead_names` map in `.claude/workflow.json`.
- **Perch drift analyser** — detectors for retired KWin API symbols, swapped libraries, `asyncio.get_event_loop()` and Python 3.11 strays; `check-code` does not cover it. Run `python3 /mnt/Games/Scripts/Linux/Vestige/tools/audit/audit.py --config audit_config.yaml` (it lives in a neighbouring project by accident). Reports go to `.audit/` (gitignored).
- `cut-release` is wired to `.claude/bump.json`.
- Privileged commands: global rule 17d.
