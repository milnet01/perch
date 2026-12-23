"""Turns whole-window reports into :class:`WindowBackend` signals, in order.

The KWin script and the GNOME Shell extension both report a window as a full
snapshot, and an output change as "something changed". :class:`EventFeed`
compares each snapshot with the last one and emits what differs, in the order
``docs/03-backend-interface.md`` §Event ordering guarantees asks for.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import deque
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import replace

from perch.tasks import spawn

from .base import BackendError, WindowBackend
from .types import OutputInfo, OutputName, WindowId, WindowInfo

#: How many closed window ids are remembered, so late reports for them are
#: dropped (``window_closed`` is terminal, docs/03 §Event ordering).
CLOSED_IDS_KEPT = 256


class EventFeed:
    """The windows and outputs a backend last reported, and their signals.

    ``list_outputs`` is the backend's own query; it must pass what it finds
    to :meth:`outputs_listed`.
    """

    def __init__(
        self,
        backend: WindowBackend,
        list_outputs: Callable[[], Awaitable[list[OutputInfo]]],
        log: logging.Logger,
    ) -> None:
        self._backend = backend
        self._list_outputs = list_outputs
        self._log = log
        #: Each open window as last reported, so a report can be compared
        #: with it.
        self.windows: dict[WindowId, WindowInfo] = {}
        # Windows closed lately, newest last: reports about them are dropped.
        self._closed: deque[WindowId] = deque(maxlen=CLOSED_IDS_KEPT)
        # Outputs as last announced through the output signals. The diff runs
        # against this, never against a query's result, which any caller
        # refreshes. None until the first query seeds it: before then nobody
        # holds a list to keep current.
        self._announced: dict[OutputName, OutputInfo] | None = None
        # One reconcile at a time; a change during one runs it once more.
        self._reconcile_task: asyncio.Task[None] | None = None
        self._reconcile_again = False
        # Window signals held back until a reconcile announces the output
        # they name (docs/03 §Event ordering), in arrival order.
        self._held: list[Callable[[], None]] = []
        #: Running reconciles, held so asyncio does not drop them mid-flight.
        self.tasks: set[asyncio.Task[None]] = set()

    # ── What a query found ─────────────────────────────────────────────────

    def windows_listed(self, infos: Iterable[WindowInfo]) -> None:
        """Take a full window list: anything missing from it has closed.

        A window already known keeps its last report: overwriting it here
        would hide a change whose event is still on its way.
        """
        self.windows = {info.id: self.windows.get(info.id, info) for info in infos}

    def windows_relisted(self, infos: Iterable[WindowInfo]) -> None:
        """Take a full list after a time without events, and emit what
        changed meanwhile. An unchanged window emits nothing."""
        fresh = {info.id: info for info in infos}
        for wid in [wid for wid in self.windows if wid not in fresh]:
            self.window_closed(wid)
        for wid, info in fresh.items():
            if wid in self.windows:
                self.window_reported(info)
            else:
                self.window_opened(info)

    def outputs_listed(self, outputs: Iterable[OutputInfo]) -> None:
        """Seed the announced outputs from the first query; later ones only
        change them through a reconcile."""
        if self._announced is None:
            self._announced = {o.name: o for o in outputs}

    # ── What the compositor reported ───────────────────────────────────────

    def window_opened(self, info: WindowInfo) -> None:
        with contextlib.suppress(ValueError):
            self._closed.remove(info.id)  # an id the compositor reused
        self.windows[info.id] = info

        def emit() -> None:
            self._backend.window_opened.emit(info)
            self._emit_geometry(info)

        self._emit_window_event(info.monitor, emit)

    def window_closed(self, wid: WindowId) -> None:
        self.windows.pop(wid, None)
        self._closed.append(wid)
        self._emit_window_event(None, lambda: self._backend.window_closed.emit(wid))

    def window_reported(self, info: WindowInfo) -> None:
        """Emit what changed since the last report of this window.

        Geometry, monitor and desktop go out as geometry_changed, the only
        event Perch records a placement from (docs/03); every other field as
        window_changed, first, as on X11.
        """
        if info.id in self._closed:
            return
        previous = self.windows.get(info.id)
        self.windows[info.id] = info
        placed = (
            previous is None
            or previous.geometry != info.geometry
            or previous.monitor != info.monitor
            or previous.desktop != info.desktop
        )
        changed = previous is None or info != replace(
            previous, geometry=info.geometry, monitor=info.monitor, desktop=info.desktop
        )

        def emit() -> None:
            if changed:
                self._backend.window_changed.emit(info)
            if placed:
                self._emit_geometry(info)

        if changed or placed:
            self._emit_window_event(info.monitor, emit)

    def outputs_changed(self) -> None:
        """Re-query the outputs in a task and announce the differences."""
        if self._reconcile_task is not None and not self._reconcile_task.done():
            self._reconcile_again = True
            return
        self._reconcile_task = spawn(
            self._reconcile_outputs(), self.tasks, log=self._log, what="output reconcile"
        )

    def announce_outputs(self, fresh: Iterable[OutputInfo]) -> None:
        """Emit each difference between ``fresh`` and what was last announced."""
        previous = self._announced or {}
        now = {o.name: o for o in fresh}
        self._announced = now
        for name, info in now.items():
            if name not in previous:
                self._backend.output_added.emit(info)
            elif previous[name] != info:
                self._backend.output_changed.emit(info)
        for name in previous.keys() - now.keys():
            self._backend.output_removed.emit(name)

    # ── Teardown ───────────────────────────────────────────────────────────

    def forget_windows(self) -> None:
        self.windows.clear()

    async def stop(self) -> None:
        """Cancel a running reconcile and forget everything."""
        tasks = list(self.tasks)
        self._reconcile_task = None
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self.tasks.clear()
        self.windows.clear()
        self._held.clear()
        self._announced = None

    # ── Internals ──────────────────────────────────────────────────────────

    def _emit_geometry(self, info: WindowInfo) -> None:
        self._backend.geometry_changed.emit(
            info.id, info.geometry, info.monitor, info.desktop
        )

    def _emit_window_event(self, monitor: OutputName | None, emit: Callable[[], None]) -> None:
        """Emit now, or hold until the output the event names is announced.

        docs/03 §Event ordering: output events come before window events
        naming the output. Once one event is held, later ones queue behind
        it, so order is kept.
        """
        unknown = (
            bool(monitor)
            and self._announced is not None
            and monitor not in self._announced
        )
        if not unknown and not self._held:
            emit()
            return
        self._held.append(emit)
        if unknown:
            self.outputs_changed()

    async def _reconcile_outputs(self) -> None:
        """Re-query outputs and announce each difference, once."""
        try:
            while True:
                self._reconcile_again = False
                try:
                    fresh = await self._list_outputs()
                except BackendError as exc:
                    self._log.warning("outputs reconciliation failed: %s", exc)
                    return
                self.announce_outputs(fresh)
                if not self._reconcile_again:
                    return
        finally:
            held, self._held = self._held, []
            for emit in held:
                emit()


__all__ = ["CLOSED_IDS_KEPT", "EventFeed"]
