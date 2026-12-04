"""Snap hotkeys: register each snap's saved hotkey and run the snap on a press.

Every ``[snaps."<name>"]`` entry with a ``hotkey`` becomes one backend binding
under the callback id ``snap-<name>``. :meth:`SnapHotkeys.sync` runs at startup and
after every settings save; a press of a bound key calls ``on_snap(name)``.
Spec: ``docs/08-ui.md`` §Hotkeys.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping

from perch.backend.base import BackendError, WindowBackend

from .snaps import SnapPreset

log = logging.getLogger(__name__)

_PREFIX = "snap-"


def callback_id(snap_name: str) -> str:
    """The backend callback id for one snap's hotkey."""
    return _PREFIX + snap_name


class SnapHotkeys:
    """Keeps the backend's hotkeys equal to the snaps' saved hotkeys."""

    def __init__(
        self,
        backend: WindowBackend,
        on_snap: Callable[[str], None],
        describe: Callable[[str], str] = lambda name: name,
    ) -> None:
        self._backend = backend
        self._on_snap = on_snap
        self._describe = describe
        self._names: dict[str, str] = {}  # callback id → snap name
        # Two saves in quick succession must not interleave their syncs.
        self._lock = asyncio.Lock()
        backend.hotkey_fired.connect(self._on_fired)

    async def sync(
        self,
        snaps: Mapping[str, SnapPreset],
        builtin_hotkeys: Mapping[str, str] | None = None,
    ) -> dict[str, str]:
        """Bind exactly the snaps that have a hotkey: user snaps from
        ``snaps``, and built-in presets from ``builtin_hotkeys`` (name → key).

        Returns ``{callback_id: reason}`` for each one not bound. A backend
        that cannot register hotkeys is not asked; its users bind keys in
        the compositor's own settings.
        """
        keys = dict(builtin_hotkeys or {})
        keys.update({n: p.hotkey for n, p in snaps.items() if p.hotkey})
        names = {callback_id(n): n for n in keys}
        bindings = {cb: (keys[name], self._describe(name)) for cb, name in names.items()}
        async with self._lock:
            self._names = names
            if not self._backend.capabilities.can_register_hotkeys:
                if bindings:
                    log.info(
                        "hotkeys: %s cannot register global hotkeys; %d saved "
                        "binding(s) left unregistered",
                        type(self._backend).__name__,
                        len(bindings),
                    )
                return dict.fromkeys(bindings, "this desktop does not let Perch register hotkeys")
            try:
                failures = await self._backend.set_hotkeys(bindings)
            except BackendError as exc:
                log.warning("hotkeys: could not register snap hotkeys: %s", exc)
                return dict.fromkeys(bindings, str(exc))
        for cb, reason in failures.items():
            log.warning("hotkeys: snap %r not bound: %s", names[cb], reason)
        return failures

    def _on_fired(self, cb: str) -> None:
        name = self._names.get(cb)
        if name is not None:
            self._on_snap(name)
