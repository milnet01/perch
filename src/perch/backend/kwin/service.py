"""The Python side of the ``io.github.milnet01.Perch.KWin1`` D-Bus service.

Export-side counterpart to ``src/perch/backend/kwin/script/contents/code/main.js``.
Methods here are invoked *by the JS script* via ``callDBus``; Python holds the
``PollCommand`` reply until a command is queued (or up to a ~5 s heartbeat
ceiling) and correlates ``CommandDone`` payloads back to the awaiter that
enqueued the matching ``seq``.

Poll-invalidation semantics mirror the M2.5 spike (see
``experiments/kwin_ipc_spike/host.py``) — required so that when the script is
unloaded / reloaded, orphan ``PollCommand`` handlers from the old script
instance don't consume the first command queued for the new one.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Protocol

from sdbus import DbusInterfaceCommonAsync, dbus_method_async, get_current_message

from perch.backend.base import BackendDisconnected

from . import INTERFACE_NAME, OBJECT_PATH, SERVICE_NAME
from .protocol import encode_command, encode_nop

log = logging.getLogger("perch.backend.kwin.service")

#: Maximum time a ``PollCommand`` handler blocks waiting for a command.
#: KWin keeps D-Bus callback objects alive only while they're in flight; if
#: we hold one open forever the reply could be GC'd on some configurations.
#: Matches the value from the M2.5 spike.
POLL_CEILING_SECONDS = 5.0

#: How many command round-trip samples :class:`ServiceCounters` keeps. The
#: counters live as long as the process, so an unbounded list grew forever.
LATENCY_SAMPLES = 1000


class EventSink(Protocol):
    """Delivery target for decoded inbound events.

    The :class:`KWinBackend` implements this and emits Qt signals from each
    call. Keeping the interface narrow means :class:`PerchKWin1` stays
    testable without a Qt application.
    """

    def on_window_added(self, payload: dict[str, Any]) -> None: ...
    def on_window_removed(self, payload: dict[str, Any]) -> None: ...
    def on_window_geometry_changed(self, payload: dict[str, Any]) -> None: ...
    def on_window_properties_changed(self, payload: dict[str, Any]) -> None: ...
    def on_outputs_changed(self) -> None: ...
    def on_script_ready(self, payload: dict[str, Any]) -> None: ...


@dataclass(slots=True)
class ServiceCounters:
    """Visible counters for diagnostics / tests."""

    window_added: int = 0
    window_removed: int = 0
    window_geometry_changed: int = 0
    window_properties_changed: int = 0
    outputs_changed: int = 0
    poll_requests: int = 0
    poll_ceiling_returns: int = 0
    poll_invalidated_returns: int = 0
    commands_dispatched: int = 0
    commands_completed: int = 0
    commands_expired: int = 0
    foreign_calls: int = 0
    latencies_ns: deque[int] = field(
        default_factory=lambda: deque(maxlen=LATENCY_SAMPLES)
    )


class PerchKWin1(
    DbusInterfaceCommonAsync,
    interface_name=INTERFACE_NAME,
):
    """Exports ``io.github.milnet01.Perch.KWin1`` on ``/KWin``.

    Every method except ``PollCommand`` takes a single ``s`` argument
    (JSON-encoded dict, per the KWin bug 486024 workaround).
    ``PollCommand`` takes none and is the only method that returns data;
    the rest are fire-and-forget.
    """

    def __init__(self, sink: EventSink) -> None:
        super().__init__()
        self._sink = sink
        # (seq, encoded command). The seq lets PollCommand skip a command
        # whose caller has already given up on it.
        self._queue: asyncio.Queue[tuple[int, str]] = asyncio.Queue()
        # A command taken off the queue by a poll that was invalidated at the
        # same moment; the next poll hands it out first.
        self._requeued: deque[tuple[int, str]] = deque()
        self._completions: dict[int, tuple[asyncio.Future[dict[str, Any]], int]] = {}
        self._next_seq: int = 0
        self._invalidated: asyncio.Event = asyncio.Event()
        self.script_ready: asyncio.Event = asyncio.Event()
        #: Unique bus name of ``org.kde.KWin``'s owner, set and kept current
        #: by the backend. The script runs inside KWin, so its calls arrive
        #: from that connection (probed 2026-12-04). ``None`` while KWin
        #: is unknown or gone; then every bus caller is refused.
        self.kwin_owner: str | None = None
        #: Event-loop time of the latest ``PollCommand``, and how many are
        #: being held now: the backend's watchdog reads both.
        self.last_poll_at: float = 0.0
        self.polls_in_flight: int = 0
        self.counters: ServiceCounters = ServiceCounters()

    # ── Lifecycle helpers (called by the backend) ──────────────────────────

    def invalidate_polls(self) -> None:
        """Wake every in-flight ``PollCommand`` with a ``{"nop": true}`` reply.

        Called before :meth:`KWinScripting.unload_script` so that orphan
        awaiters from the old JS instance don't consume the next command
        queued for the new one. Atomically swaps in a fresh
        :class:`asyncio.Event`: handlers landing *after* the swap see a
        clean slate; handlers already blocked on the old event wake up and
        return the nop reply.
        """
        old = self._invalidated
        self._invalidated = asyncio.Event()
        old.set()

    def expect_new_script(self) -> None:
        """Wait for a fresh ``ScriptReady`` before reporting the script ready."""
        self.script_ready = asyncio.Event()

    def reset_completion_state(self, reason: str = "the KWin script is gone") -> None:
        """Fail every pending command with :class:`BackendDisconnected`.

        Used when the backend stops and when KWin or its script is lost.
        Dropping the futures would leave each caller waiting forever, and
        cancelling them raised ``CancelledError``, which the core does not
        catch. Queued commands are dropped too: the script they were for is
        gone. Distinct from :meth:`invalidate_polls`, which wakes the
        script-side long-poll.
        """
        for fut, _ in self._completions.values():
            if not fut.done():
                fut.set_exception(BackendDisconnected(reason))
        self._completions.clear()
        self._requeued.clear()
        while not self._queue.empty():
            self._queue.get_nowait()

    async def execute(self, cmd: dict[str, Any], timeout: float = 5.0) -> dict[str, Any]:
        """Queue a command, await its reply, return the parsed ``result`` dict.

        ``cmd`` must have an ``op`` (single op) or ``batch`` (list of ops)
        key but must *not* supply ``seq`` — the sequence number is stamped
        here. Raises :class:`TimeoutError` if no ``CommandDone`` for the
        matching ``seq`` arrives within ``timeout`` seconds, and
        :class:`BackendDisconnected` if the script is lost first.
        """
        loop = asyncio.get_running_loop()
        self._next_seq += 1
        seq = self._next_seq
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._completions[seq] = (fut, time.monotonic_ns())
        self.counters.commands_dispatched += 1
        await self._queue.put((seq, encode_command(seq, cmd)))
        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            # A no-op when CommandDone already popped it; on timeout or
            # cancellation it drops the entry, and with it the queued
            # command, which PollCommand then skips.
            self._completions.pop(seq, None)

    def pending_replies(self) -> int:
        """Number of commands dispatched with no ``CommandDone`` yet."""
        return len(self._completions)

    async def export(self) -> None:
        """Expose the service on the session bus at :data:`OBJECT_PATH`.

        Thin wrapper so the backend can do ``await self.service.export()``
        without importing ``export_to_dbus`` directly.
        """
        self.export_to_dbus(OBJECT_PATH)

    # ── D-Bus methods invoked by the JS script ─────────────────────────────

    def _from_script(self) -> bool:
        """False when this call came from anyone but KWin.

        The service sits on the session bus, so any process at the same UID
        can call it, and these methods feed the reducer and the state store.
        The script runs inside KWin, so its calls arrive from KWin's own
        connection: the current owner of ``org.kde.KWin``. Trusting that,
        rather than the first caller, leaves no window before the script
        starts or after a KWin restart.

        ``docs/security-standards.md`` puts a same-UID attacker out of
        scope, so this is cheap insurance rather than a boundary. A call
        made with no D-Bus message in flight — the tests drive these
        methods directly — is allowed through, because there is no sender
        to compare and refusing would only break the caller that is
        already inside the process.
        """
        sender = _current_sender()
        if sender is None or (self.kwin_owner is not None and sender == self.kwin_owner):
            return True
        self.counters.foreign_calls += 1
        log.warning("dropping call from %r: KWin is %r", sender, self.kwin_owner)
        return False

    def _deliver(
        self, counter: str, payload: str, handler: Callable[[dict[str, Any]], None]
    ) -> None:
        """Count one inbound event and hand its decoded payload to the sink."""
        if not self._from_script():
            return
        setattr(self.counters, counter, getattr(self.counters, counter) + 1)
        data = _safe_json(payload)
        if data is not None:
            handler(data)

    @dbus_method_async(input_signature="s", result_signature="")
    async def WindowAdded(self, payload: str) -> None:
        self._deliver("window_added", payload, self._sink.on_window_added)

    @dbus_method_async(input_signature="s", result_signature="")
    async def WindowRemoved(self, payload: str) -> None:
        self._deliver("window_removed", payload, self._sink.on_window_removed)

    @dbus_method_async(input_signature="s", result_signature="")
    async def WindowGeometryChanged(self, payload: str) -> None:
        self._deliver(
            "window_geometry_changed", payload, self._sink.on_window_geometry_changed
        )

    @dbus_method_async(input_signature="s", result_signature="")
    async def WindowPropertiesChanged(self, payload: str) -> None:
        self._deliver(
            "window_properties_changed", payload, self._sink.on_window_properties_changed
        )

    @dbus_method_async(input_signature="s", result_signature="")
    async def OutputsChanged(self, _payload: str) -> None:
        if not self._from_script():
            return
        self.counters.outputs_changed += 1
        self._sink.on_outputs_changed()

    @dbus_method_async(input_signature="s", result_signature="")
    async def ScriptReady(self, payload: str) -> None:
        if not self._from_script():
            return
        data = _safe_json(payload) or {}
        self.script_ready.set()
        self._sink.on_script_ready(data)

    @dbus_method_async(input_signature="", result_signature="s")
    async def PollCommand(self) -> str:
        if not self._from_script():
            return encode_nop(reason="unknown_caller")
        self.counters.poll_requests += 1
        invalidated = self._invalidated  # snapshot: survives swap from invalidate_polls()
        loop = asyncio.get_running_loop()
        self.last_poll_at = loop.time()
        self.polls_in_flight += 1
        try:
            return await self._hold_poll(invalidated, loop.time() + POLL_CEILING_SECONDS)
        finally:
            self.polls_in_flight -= 1
            self.last_poll_at = loop.time()

    async def _hold_poll(self, invalidated: asyncio.Event, deadline: float) -> str:
        loop = asyncio.get_running_loop()
        while (remaining := deadline - loop.time()) > 0:
            got = await self._next_or_invalidated(invalidated, remaining)
            if got is _Wake.INVALIDATED:
                self.counters.poll_invalidated_returns += 1
                return encode_nop(reason="invalidated")
            if got is None:
                break
            seq, encoded = got
            if seq in self._completions:
                return encoded
            # Its caller timed out or was cancelled; applying it now would
            # move a window the user has stopped waiting on.
            self.counters.commands_expired += 1
        self.counters.poll_ceiling_returns += 1
        return encode_nop()

    async def _next_or_invalidated(
        self, invalidated: asyncio.Event, timeout: float
    ) -> tuple[int, str] | _Wake | None:
        """The next queued command, ``_Wake.INVALIDATED``, or ``None`` on timeout.

        Invalidation wins: a command that arrived in the same instant is put
        back for the next poll rather than handed to a script that is gone.
        """
        if invalidated.is_set():
            return _Wake.INVALIDATED
        if self._requeued:
            return self._requeued.popleft()
        get_task = asyncio.create_task(self._queue.get())
        inv_task = asyncio.create_task(invalidated.wait())
        try:
            done, _ = await asyncio.wait(
                {get_task, inv_task},
                timeout=timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for t in (get_task, inv_task):
                if not t.done():
                    t.cancel()
        got = get_task.result() if get_task in done and not get_task.cancelled() else None
        if inv_task in done:
            if got is not None:
                self._requeued.appendleft(got)
            return _Wake.INVALIDATED
        return got

    @dbus_method_async(input_signature="s", result_signature="")
    async def CommandDone(self, payload: str) -> None:
        if not self._from_script():
            return
        self.counters.commands_completed += 1
        data = _safe_json(payload)
        if data is None:
            # Not the payload itself: a result can carry window titles.
            log.warning("CommandDone: malformed payload (%d characters)", len(payload))
            return
        seq = data.get("seq")
        entry = self._completions.pop(seq, None) if isinstance(seq, int) else None
        if entry is None:
            log.debug("CommandDone: no pending completion for seq=%r", seq)
            return
        fut, start_ns = entry
        self.counters.latencies_ns.append(time.monotonic_ns() - start_ns)
        if not fut.done():
            result = data.get("result")
            if not isinstance(result, dict):
                result = {"ok": False, "error": "malformed_result", "raw": result}
            fut.set_result(result)


# ── Helpers ────────────────────────────────────────────────────────────────

class _Wake(Enum):
    """Sentinel from :meth:`PerchKWin1._next_or_invalidated`."""

    INVALIDATED = auto()


def _current_sender() -> str | None:
    """The unique bus name of the caller, or ``None`` outside a dispatch."""
    try:
        message = get_current_message()
    except LookupError:
        return None
    return getattr(message, "sender", None)


def _safe_json(payload: str) -> dict[str, Any] | None:
    """Parse a JSON object, returning ``None`` (not raising) on malformed input."""
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    return data


__all__ = [
    "LATENCY_SAMPLES",
    "POLL_CEILING_SECONDS",
    "SERVICE_NAME",
    "EventSink",
    "PerchKWin1",
    "ServiceCounters",
]
