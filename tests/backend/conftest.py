"""Backend-compliance fixtures.

The compliance tests parameterise over every backend class Perch ships.
The three stubs run against fake transports, so they join on every host.
The rest are filtered at collection time by
:meth:`WindowBackend.is_available`, so a backend whose transport this host
lacks is left out rather than failing ``start()``.

The full matrix:

* ``mock`` — always available; the compliance anchor.
* ``kwin`` — never. Its probe is true on any Plasma Wayland desktop, and
  ``start()`` then loads a script into the user's own compositor on the
  user's own session bus. ``tests/backend/kwin/test_live_kwin.py`` runs
  the live contract against a private ``kwin_wayland --virtual`` instead.
* ``x11`` — only when ``$DISPLAY`` is the private Xvfb pytest-xvfb started
  for this run, never the developer's own display.
* ``sway`` / ``hyprland`` / ``mutter`` — always, each against the fake
  in ``tests/backend/fakes/`` that the ``fake_transport`` fixture installs
  before the backend starts. Their host probes are never consulted: on a
  real Sway, Hyprland or GNOME desktop they would reach the user's session.

The compliance tests that need a *seeded* mock (pre-arranged windows /
outputs / desktops) inspect ``backend`` via ``isinstance(backend,
MockBackend)`` and skip themselves against real backends — those tests
are testing the mock's driver API, not the contract.
"""

from __future__ import annotations

import os
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import cast

import pytest

from perch.backend import (
    BackendUnavailable,
    Geometry,
    OutputInfo,
    WindowBackend,
)
from perch.backend.mock import MockBackend
from tests.backend.fakes import hyprland as fake_hyprland
from tests.backend.fakes import mutter as fake_mutter
from tests.backend.fakes import sway as fake_sway


def _all_backends() -> dict[str, type[WindowBackend]]:
    """Materialise the full backend matrix, lazily importing each class.

    We import lazily so that the test-collection phase doesn't require
    every backend's runtime deps to be installed — e.g. a dev box
    without ``i3ipc`` should still be able to run ``pytest`` against the
    mock.
    """
    classes: dict[str, type[WindowBackend]] = {"mock": cast(type[WindowBackend], MockBackend)}

    def _try_import(name: str, module_path: str, class_name: str) -> None:
        try:
            from importlib import import_module

            module = import_module(module_path)
            classes[name] = cast(type[WindowBackend], getattr(module, class_name))
        except Exception:  # pragma: no cover — missing optional dep
            # Missing transport deps shouldn't stop the suite from running;
            # the backend simply won't be parameterised.
            return

    _try_import("kwin",     "perch.backend.kwin",     "KWinBackend")
    _try_import("x11",      "perch.backend.x11",      "X11Backend")
    _try_import("sway",     "perch.backend.sway",     "SwayBackend")
    _try_import("hyprland", "perch.backend.hyprland", "HyprlandBackend")
    _try_import("mutter",   "perch.backend.mutter",   "MutterBackend")
    return classes


#: Every backend class Perch ships whose module imports here.
BACKEND_CLASSES: dict[str, type[WindowBackend]] = _all_backends()

#: Backends whose probe reads the user's live desktop session and whose
#: ``start()`` changes it. They never join the host-probed matrix.
_NEVER_ON_HOST = frozenset({"kwin"})

#: Backends that join only on pytest-xvfb's private display: their probe is
#: true on any desktop, which would point them at the developer's own.
_PRIVATE_DISPLAY_ONLY = frozenset({"x11"})


#: Stub backends that always run, each against its fake transport.
FAKED_TRANSPORTS: dict[
    str, Callable[[pytest.MonkeyPatch, Path], AbstractAsyncContextManager[None]]
] = {
    "sway": fake_sway.serve,
    "hyprland": fake_hyprland.serve,
    "mutter": fake_mutter.serve,
}


def on_private_display() -> bool:
    """True when ``$DISPLAY`` is the Xvfb pytest-xvfb started for this run."""
    instance = getattr(sys.modules.get("pytest_xvfb"), "xvfb_instance", None)
    display = getattr(instance, "display", None)
    return display is not None and os.environ.get("DISPLAY") == f":{display}"


def host_backends(
    classes: dict[str, type[WindowBackend]],
) -> dict[str, type[WindowBackend]]:
    """The backends the compliance suite exercises on this host.

    Mock is always in; a real backend joins only if its probe reports
    ``True``, it is not in ``_NEVER_ON_HOST`` or ``FAKED_TRANSPORTS``, and,
    if it is in ``_PRIVATE_DISPLAY_ONLY``, pytest-xvfb's display is the
    current one.
    """
    private = on_private_display()
    return {
        name: cls
        for name, cls in classes.items()
        if name not in _NEVER_ON_HOST
        and name not in FAKED_TRANSPORTS
        and (private or name not in _PRIVATE_DISPLAY_ONLY)
        and cls.is_available()
    }


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    """Parametrise ``backend_name`` over :func:`host_backends` and the fakes.

    Chosen here, at collection, not when this file is imported: pytest
    imports it before pytest-xvfb has started its display, while
    ``$DISPLAY`` still names the developer's own.
    """
    if "backend_name" in metafunc.fixturenames:
        names = list(host_backends(BACKEND_CLASSES))
        names += [name for name in FAKED_TRANSPORTS if name in BACKEND_CLASSES]
        metafunc.parametrize("backend_name", names)


#: Compliance items a known, filed backend bug fails. Strict: the fix makes
#: the item pass, which fails the run until its entry here is removed.
KNOWN_FAILURES: dict[str, str] = {
    "test_list_outputs_returns_frozen_dataclasses[sway]": (
        "PERC-0236: list_outputs calls .get() on i3ipc's OutputMode"
    ),
}


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        reason = KNOWN_FAILURES.get(item.name)
        if reason is not None:
            item.add_marker(pytest.mark.xfail(strict=True, reason=reason))


@pytest.fixture(autouse=True)
def _require_qapp(qapp: object) -> None:
    """Ensure a ``QApplication`` exists so ``QObject`` construction works."""


@pytest.fixture
async def fake_transport(
    backend_name: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> AsyncIterator[None]:
    """Point a stub backend at its fake; a no-op for the other backends."""
    serve = FAKED_TRANSPORTS.get(backend_name)
    if serve is None:
        yield
        return
    async with serve(monkeypatch, tmp_path):
        yield


@pytest.fixture
def backend_cls(backend_name: str, fake_transport: None) -> type[WindowBackend]:
    return BACKEND_CLASSES[backend_name]


@pytest.fixture
async def backend(backend_cls: type[WindowBackend]) -> AsyncIterator[WindowBackend]:
    b = backend_cls()
    try:
        await b.start()
    except BackendUnavailable as exc:
        # The ``is_available`` probe was optimistic; the real transport
        # turned out to be missing after all. Skip rather than fail.
        pytest.skip(f"backend {backend_cls.__name__} unavailable: {exc}")
    _seed(b)
    try:
        yield b
    finally:
        await b.stop()


def _seed(backend: WindowBackend) -> None:
    """Seed two outputs and four desktops. Mock-only.

    Real backends have whatever outputs + windows their compositor
    presents; the compliance tests that would otherwise depend on seeded
    state skip themselves via ``isinstance(backend, MockBackend)``
    checks.
    """
    if isinstance(backend, MockBackend):
        backend._add_output(
            OutputInfo(
                name="DP-1",
                geometry=Geometry(0, 0, 2560, 1440),
                work_area=Geometry(0, 0, 2560, 1400),
                scale=1.0,
                refresh_mhz=144000,
                is_primary=True,
                is_connected=True,
            )
        )
        backend._add_output(
            OutputInfo(
                name="HDMI-1",
                geometry=Geometry(2560, 360, 1920, 1080),
                work_area=Geometry(2560, 360, 1920, 1040),
                scale=1.0,
                refresh_mhz=60000,
                is_primary=False,
                is_connected=True,
            )
        )
        backend._set_desktop(0, count=4)
