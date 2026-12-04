"""Global hotkey registration for the KWin backend.

Two providers, picked by :func:`choose_provider` at start:

* :class:`PortalGlobalShortcutsProvider` — used inside a Flatpak sandbox (or
  when the caller injects a portal factory) through the XDG Desktop Portal's
  GlobalShortcuts interface, so a sandboxed app gets the desktop's own
  rebinding UI.
* :class:`KGlobalAccelProvider` — talks to KDE's KGlobalAccel directly; the
  fallback when the portal is not used or fails. Hotkeys show up in KDE
  System Settings → Shortcuts under the "Perch" component.

:class:`MockHotkeyProvider` is the in-memory third implementation, used by
tests. All three read accelerator text through :mod:`perch.backend.accel`.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from sdbus import (
    DbusInterfaceCommonAsync,
    dbus_method_async,
    dbus_signal_async,
)

from perch import portal
from perch.backend.accel import Accel, HotkeyParseError, parse_accel

log = logging.getLogger("perch.backend.kwin.hotkeys")


#: Name of the component KGlobalAccel uses to group Perch's hotkeys. The
#: string appears in KDE System Settings; keep it human-readable.
KGLOBAL_ACCEL_COMPONENT = "perch"
KGLOBAL_ACCEL_COMPONENT_FRIENDLY = "Perch"
#: Where kglobalacceld exports the component's object: "/component/" plus the
#: component name (measured on Plasma 6.8 via getComponent, 2026-12-04).
KGLOBAL_ACCEL_COMPONENT_PATH = f"/component/{KGLOBAL_ACCEL_COMPONENT}"

#: setShortcutKeys flags (KGlobalAccelD::SetShortcutFlag): make the shortcut
#: active now, and use the keys given rather than ones saved in KDE's config
#: — Perch's config.toml is where the binding lives.
_SET_PRESENT = 0x2
_NO_AUTOLOADING = 0x4

#: ``callback_id → (accelerator text, description)`` — a provider's whole binding set.
Bindings = Mapping[str, tuple[str, str]]


class HotkeyBusyError(RuntimeError):
    """The compositor or portal refused to bind a hotkey.

    The backend turns it into a ``backend_error`` signal and a raised
    ``BackendUnsupported`` (docs/03 §Errors).
    """


class HotkeyProvider(Protocol):
    """Pluggable hotkey transport.

    :meth:`start` wires the signal subscription; calling it again only
    re-points ``on_fired``. :meth:`bind_all` is the entry point for a set of
    keys. On the portal provider each :meth:`register` or :meth:`unregister`
    rebinds the whole set on a new session, so never loop over them there.
    Implementations: :class:`KGlobalAccelProvider`,
    :class:`PortalGlobalShortcutsProvider` and :class:`MockHotkeyProvider`.
    """

    async def start(self, on_fired: Callable[[str], None]) -> None: ...
    async def stop(self) -> None: ...
    async def register(self, callback_id: str, accel: str, *, description: str = "") -> None: ...
    async def unregister(self, callback_id: str) -> None: ...
    async def bind_all(self, bindings: Bindings) -> dict[str, str]:
        """Make ``bindings`` the whole set; return ``{callback_id: reason}`` for failures."""
        ...


async def _bind_each(
    provider: HotkeyProvider, current: Mapping[str, Accel], bindings: Bindings
) -> dict[str, str]:
    """:meth:`HotkeyProvider.bind_all` for a provider that binds keys one at a time."""
    failures: dict[str, str] = {}
    wanted: dict[str, tuple[Accel, str, str]] = {}
    for cb, (accel, description) in bindings.items():
        try:
            wanted[cb] = (parse_accel(accel), accel, description)
        except HotkeyParseError as exc:
            failures[cb] = str(exc)
    # Unbind first, so a key moving from one action to another is free.
    for cb, parsed in list(current.items()):
        if cb not in wanted or wanted[cb][0] != parsed:
            await provider.unregister(cb)
    for cb, (parsed, accel, description) in wanted.items():
        if current.get(cb) == parsed:
            continue
        try:
            await provider.register(cb, accel, description=description)
        except (HotkeyParseError, HotkeyBusyError) as exc:
            failures[cb] = str(exc)
    return failures


# ── Mock provider (tests) ──────────────────────────────────────────────────


@dataclass
class MockHotkeyProvider:
    """In-memory hotkey provider for tests, also chosen by
    ``PERCH_HOTKEY_PROVIDER=mock``. Nothing selects it automatically.
    """

    bindings: dict[str, Accel] = field(default_factory=dict)
    started: bool = False
    on_fired: Callable[[str], None] | None = None
    busy: set[str] = field(default_factory=set)  # accels that should fail to bind

    async def start(self, on_fired: Callable[[str], None]) -> None:
        self.started = True
        self.on_fired = on_fired

    async def stop(self) -> None:
        self.started = False
        self.on_fired = None
        self.bindings.clear()

    async def register(
        self, callback_id: str, accel: str, *, description: str = ""
    ) -> None:
        parsed = parse_accel(accel)
        if parsed in {parse_accel(b) for b in self.busy}:
            raise HotkeyBusyError(f"{accel} is already grabbed")
        self.bindings[callback_id] = parsed

    async def unregister(self, callback_id: str) -> None:
        self.bindings.pop(callback_id, None)

    async def bind_all(self, bindings: Bindings) -> dict[str, str]:
        return await _bind_each(self, dict(self.bindings), bindings)

    def fire(self, callback_id: str) -> None:
        """Test helper: simulate the compositor firing a hotkey."""
        if self.on_fired is not None and callback_id in self.bindings:
            self.on_fired(callback_id)


# ── KGlobalAccel provider ──────────────────────────────────────────────────


class KGlobalAccelProxy(
    DbusInterfaceCommonAsync,
    interface_name="org.kde.KGlobalAccel",
):
    """``/kglobalaccel`` on ``org.kde.kglobalaccel``. Shapes: kf6_org.kde.KGlobalAccel.xml.

    An action must be announced with ``doRegister`` before ``setShortcutKeys``
    binds it; without that the reply is empty. Keys travel as ``a(ai)``: a
    list of key sequences, each a list of Qt-packed key combinations.
    """

    @dbus_method_async(input_signature="as", result_signature="", method_name="doRegister")
    async def do_register(self, action_id: list[str]) -> None: ...

    @dbus_method_async(
        input_signature="asa(ai)u", result_signature="a(ai)", method_name="setShortcutKeys"
    )
    async def set_shortcut_keys(  # type: ignore[empty-body]
        self,
        action_id: list[str],
        keys: list[tuple[list[int]]],
        flags: int,
    ) -> list[tuple[list[int]]]: ...

    @dbus_method_async(
        input_signature="(ai)s", result_signature="b", method_name="globalShortcutAvailable"
    )
    async def global_shortcut_available(  # type: ignore[empty-body]
        self, key: tuple[list[int]], component: str
    ) -> bool: ...

    @dbus_method_async(input_signature="ss", result_signature="b", method_name="unregister")
    async def unregister(  # type: ignore[empty-body]
        self, component: str, action: str
    ) -> bool: ...


class KGlobalAccelComponentProxy(
    DbusInterfaceCommonAsync,
    interface_name="org.kde.kglobalaccel.Component",
):
    """Perch's component object, :data:`KGLOBAL_ACCEL_COMPONENT_PATH`.

    The press signal lives here, not on ``org.kde.KGlobalAccel``.
    """

    @dbus_signal_async(signal_signature="ssx", signal_name="globalShortcutPressed")
    def global_shortcut_pressed(  # type: ignore[empty-body]
        self,
    ) -> tuple[str, str, int]: ...


def _default_kga_proxy() -> KGlobalAccelProxy:
    return KGlobalAccelProxy.new_proxy("org.kde.kglobalaccel", "/kglobalaccel")


def _default_component_proxy() -> KGlobalAccelComponentProxy:
    return KGlobalAccelComponentProxy.new_proxy(
        "org.kde.kglobalaccel", KGLOBAL_ACCEL_COMPONENT_PATH
    )


@dataclass
class KGlobalAccelProvider:
    """KGlobalAccel-backed hotkey provider. The factories are test seams."""

    proxy_factory: Callable[[], KGlobalAccelProxy] = field(default=_default_kga_proxy)
    component_factory: Callable[[], KGlobalAccelComponentProxy] = field(
        default=_default_component_proxy
    )
    _proxy: KGlobalAccelProxy | None = None
    _component: KGlobalAccelComponentProxy | None = None
    _actions: dict[str, Accel] = field(default_factory=dict)
    _signal_task: asyncio.Task[None] | None = None
    _on_fired: Callable[[str], None] | None = None

    async def start(self, on_fired: Callable[[str], None]) -> None:
        self._on_fired = on_fired
        if self._signal_task is not None:
            return
        self._proxy = self.proxy_factory()
        self._component = self.component_factory()
        self._signal_task = asyncio.create_task(
            _supervise_pump("KGlobalAccel", self._pump_signals)
        )

    async def stop(self) -> None:
        await _cancel(self._signal_task, "KGlobalAccel")
        self._signal_task = None
        for callback_id in list(self._actions):
            await self.unregister(callback_id)
        self._proxy = None
        self._component = None
        self._on_fired = None

    async def register(
        self, callback_id: str, accel: str, *, description: str = ""
    ) -> None:
        if self._proxy is None:
            raise RuntimeError("provider not started")
        parsed = parse_accel(accel)
        if self._actions.get(callback_id) == parsed:
            return
        key = parsed.qt_combined()
        try:
            available = await self._proxy.global_shortcut_available(
                ([key],), KGLOBAL_ACCEL_COMPONENT
            )
        except Exception as exc:
            raise HotkeyBusyError(f"KGlobalAccel could not check {accel!r}: {exc}") from exc
        # setShortcutKeys grants a key another application already uses, so
        # a conflict is only visible here.
        if not available:
            raise HotkeyBusyError(f"{accel!r} is already used by another shortcut")
        action_id = [
            KGLOBAL_ACCEL_COMPONENT,
            callback_id,
            KGLOBAL_ACCEL_COMPONENT_FRIENDLY,
            description or callback_id,
        ]
        try:
            await self._proxy.do_register(action_id)
            granted = await self._proxy.set_shortcut_keys(
                action_id, [([key],)], _SET_PRESENT | _NO_AUTOLOADING
            )
        except Exception as exc:
            raise HotkeyBusyError(f"KGlobalAccel refused to bind {accel!r}: {exc}") from exc
        if not any(seq and seq[0] == key for (seq,) in granted):
            await self._unregister_action(callback_id)
            raise HotkeyBusyError(f"KGlobalAccel did not bind {accel!r}")
        self._actions[callback_id] = parsed

    async def unregister(self, callback_id: str) -> None:
        if self._actions.pop(callback_id, None) is not None:
            await self._unregister_action(callback_id)

    async def bind_all(self, bindings: Bindings) -> dict[str, str]:
        return await _bind_each(self, dict(self._actions), bindings)

    async def _unregister_action(self, callback_id: str) -> None:
        if self._proxy is None:
            return
        try:
            removed = await self._proxy.unregister(KGLOBAL_ACCEL_COMPONENT, callback_id)
        except Exception as exc:
            log.warning("KGlobalAccel unregister of %s failed: %s", callback_id, exc)
            return
        if not removed:
            log.warning("KGlobalAccel had no shortcut %s to unregister", callback_id)

    async def _pump_signals(self) -> None:
        """Long-lived task: deliver every ``globalShortcutPressed`` for Perch."""
        assert self._component is not None
        async for signal in self._component.global_shortcut_pressed.catch():
            component, action_id, _timestamp = signal
            if component != KGLOBAL_ACCEL_COMPONENT or action_id not in self._actions:
                continue
            if self._on_fired is not None:
                self._on_fired(action_id)


async def _cancel(task: asyncio.Task[None] | None, name: str) -> None:
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    except Exception as exc:
        log.debug("%s signal pump stop raised: %s", name, exc)


async def _supervise_pump(
    name: str,
    pump: Callable[[], Awaitable[None]],
    *,
    first_delay_s: float = 1.0,
    max_delay_s: float = 30.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Run a signal pump for the provider's lifetime, restarting it.

    A bare pump ends on the first bus error, and every hotkey then stops
    firing with nothing in the log. The delay between restarts doubles up to
    ``max_delay_s``, and drops back to ``first_delay_s`` after a run that lasted at
    least ``max_delay_s``, so one hiccup after hours of health restarts fast.
    Cancellation — the provider's stop() — is the only way out.
    """
    delay = first_delay_s
    while True:
        started = clock()
        try:
            await pump()
            log.warning("%s signal stream ended; restarting", name)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.error("%s signal pump failed (%s); restarting", name, exc)
        if clock() - started >= max_delay_s:
            delay = first_delay_s
        await sleep(delay)
        delay = min(max(delay * 2, first_delay_s), max_delay_s)


# ── Portal GlobalShortcuts provider ────────────────────────────────────────
#
# XDG Desktop Portal interface: ``org.freedesktop.portal.GlobalShortcuts``.
# Reference: https://flatpak.github.io/xdg-desktop-portal/docs/#gdbus-org.freedesktop.portal.GlobalShortcuts
#
# Protocol flow:
#   1. CreateSession(options) → Request path (o). The Response carries the
#      session_handle.
#   2. BindShortcuts(session, shortcuts, parent_window, options) → Request
#      path. A session's shortcuts can be bound only once, so every change
#      closes the session and binds the whole set on a new one. The Response
#      lists the shortcuts actually bound (the user can decline some).
#   3. GlobalShortcuts.Activated(session, shortcut_id, timestamp, options)
#      fires on a press; it is dispatched to on_fired by shortcut_id.


#: Portal service name / object path. The GlobalShortcuts interface lives
#: on the same root portal object as all other portal interfaces.
PORTAL_SERVICE = "org.freedesktop.portal.Desktop"
PORTAL_OBJECT = "/org/freedesktop/portal/desktop"


#: Portal Request response codes (xdg-desktop-portal/docs §Request).
PORTAL_RESPONSE_SUCCESS = 0
PORTAL_RESPONSE_CANCELLED = 1
PORTAL_RESPONSE_OTHER_ERROR = 2


class PortalGlobalShortcutsProxy(
    DbusInterfaceCommonAsync,
    interface_name="org.freedesktop.portal.GlobalShortcuts",
):
    """Proxy for ``/org/freedesktop/portal/desktop`` on ``org.freedesktop.portal.Desktop``."""

    @dbus_method_async(
        input_signature="a{sv}", result_signature="o", method_name="CreateSession"
    )
    async def create_session(  # type: ignore[empty-body]
        self, options: dict[str, tuple[str, Any]]
    ) -> str: ...

    @dbus_method_async(
        input_signature="oa(sa{sv})sa{sv}",
        result_signature="o",
        method_name="BindShortcuts",
    )
    async def bind_shortcuts(  # type: ignore[empty-body]
        self,
        session_handle: str,
        shortcuts: list[tuple[str, dict[str, tuple[str, Any]]]],
        parent_window: str,
        options: dict[str, tuple[str, Any]],
    ) -> str: ...

    @dbus_method_async(
        input_signature="oa{sv}",
        result_signature="o",
        method_name="ListShortcuts",
    )
    async def list_shortcuts(  # type: ignore[empty-body]
        self, session_handle: str, options: dict[str, tuple[str, Any]]
    ) -> str: ...

    @dbus_signal_async(signal_signature="osta{sv}", signal_name="Activated")
    def activated(  # type: ignore[empty-body]
        self,
    ) -> tuple[str, str, int, dict[str, tuple[str, Any]]]: ...


class PortalSessionProxy(
    DbusInterfaceCommonAsync,
    interface_name="org.freedesktop.portal.Session",
):
    """One portal session object; closing it drops its shortcuts."""

    @dbus_method_async(input_signature="", result_signature="", method_name="Close")
    async def close(self) -> None: ...


def _unwrap_variant(value: Any) -> Any:
    """Unwrap a sdbus-python variant tuple ``(sig, value)`` to its value.

    Portal dicts are ``a{sv}`` — every value arrives as ``(signature, v)``.
    This is a narrow helper; callers that know the exact shape decode
    specific fields directly.
    """
    if isinstance(value, tuple) and len(value) == 2 and isinstance(value[0], str):
        return value[1]
    return value


#: Factory type for a portal proxy — tests inject an in-memory fake.
PortalProxyFactory = Callable[[], "PortalGlobalShortcutsProxy"]


def _default_portal_factory() -> PortalGlobalShortcutsProxy:
    return PortalGlobalShortcutsProxy.new_proxy(PORTAL_SERVICE, PORTAL_OBJECT)


async def _default_close_session(session_handle: str) -> None:
    await PortalSessionProxy.new_proxy(PORTAL_SERVICE, session_handle).close()


@dataclass
class PortalGlobalShortcutsProvider:
    """GlobalShortcuts-portal hotkey provider.

    Parameters are all injection seams for tests; production callers let
    them default.
    """

    parent_window: str = ""
    portal_factory: PortalProxyFactory = field(default=_default_portal_factory)
    response_subscriber: portal.Subscriber | None = None
    sender_name: portal.SenderName | None = None
    response_timeout_s: float = 10.0
    session_closer: Callable[[str], Awaitable[None]] = field(default=_default_close_session)

    _portal: PortalGlobalShortcutsProxy | None = None
    _session_handle: str | None = None
    _session_bound: bool = False
    _activated_task: asyncio.Task[None] | None = None
    #: callback_id → (accelerator text, description) of what the portal bound.
    _bindings: dict[str, tuple[str, str]] = field(default_factory=dict)
    _on_fired: Callable[[str], None] | None = None

    async def start(self, on_fired: Callable[[str], None]) -> None:
        self._on_fired = on_fired
        if self._portal is not None:
            return
        proxy = self.portal_factory()
        self._portal = proxy
        try:
            self._session_handle = await self._create_session()
        except BaseException:
            self._portal = None
            raise
        self._activated_task = asyncio.create_task(
            _supervise_pump("portal Activated", self._pump_activated)
        )

    async def stop(self) -> None:
        await _cancel(self._activated_task, "portal Activated")
        self._activated_task = None
        await self._close_session()
        self._portal = None
        self._bindings.clear()
        self._on_fired = None

    async def register(
        self, callback_id: str, accel: str, *, description: str = ""
    ) -> None:
        if self._portal is None:
            raise RuntimeError("provider not started")
        parse_accel(accel).xdg_trigger()  # a bad accelerator raises here
        wanted = dict(self._bindings)
        wanted[callback_id] = (accel, description or callback_id)
        failures = await self.bind_all(wanted)
        if callback_id in failures:
            raise HotkeyBusyError(failures[callback_id])

    async def unregister(self, callback_id: str) -> None:
        # The portal has no per-shortcut unbind: rebind the rest.
        if callback_id not in self._bindings:
            return
        wanted = {k: v for k, v in self._bindings.items() if k != callback_id}
        for cb, reason in (await self.bind_all(wanted)).items():
            log.warning("portal dropped hotkey %s while unbinding another: %s", cb, reason)

    async def bind_all(self, bindings: Bindings) -> dict[str, str]:
        if self._portal is None:
            raise RuntimeError("provider not started")
        if self._session_bound and dict(bindings) == self._bindings:
            return {}
        failures: dict[str, str] = {}
        shortcuts: list[tuple[str, dict[str, tuple[str, Any]]]] = []
        sent: dict[str, tuple[str, str]] = {}
        for cb, (accel, description) in bindings.items():
            try:
                trigger = parse_accel(accel).xdg_trigger()
            except HotkeyParseError as exc:
                failures[cb] = str(exc)
                continue
            desc = description or cb
            sent[cb] = (accel, desc)
            shortcuts.append(
                (cb, {"description": ("s", desc), "preferred_trigger": ("s", trigger)})
            )
        self._bindings = {}
        if self._session_bound or self._session_handle is None:
            await self._close_session()
            if not shortcuts:
                return failures
            try:
                self._session_handle = await self._create_session()
            except Exception as exc:
                return failures | {cb: f"portal session failed: {exc}" for cb in sent}
        if not shortcuts:
            return failures
        portal_proxy, session_handle = self._portal, self._session_handle
        response = await self._call(
            lambda token: portal_proxy.bind_shortcuts(
                session_handle, shortcuts, self.parent_window, {"handle_token": ("s", token)}
            )
        )
        self._session_bound = True
        if response is None:
            return failures | {cb: "the portal did not answer" for cb in sent}
        status, results = response
        if status == PORTAL_RESPONSE_CANCELLED:
            return failures | {cb: "the shortcut request was cancelled" for cb in sent}
        if status != PORTAL_RESPONSE_SUCCESS:
            return failures | {
                cb: f"the portal refused the shortcuts (status={status})" for cb in sent
            }
        listed = results.get("shortcuts")
        # The Response names the shortcuts actually bound; a portal that
        # omits the list is taken to have bound them all.
        bound = set(sent) if listed is None else {str(entry[0]) for entry in listed}
        for cb, value in sent.items():
            if cb in bound:
                self._bindings[cb] = value
            else:
                failures[cb] = "the portal did not bind it"
        return failures

    async def _close_session(self) -> None:
        handle, self._session_handle = self._session_handle, None
        self._session_bound = False
        if handle is None:
            return
        try:
            await self.session_closer(handle)
        except Exception as exc:
            log.warning("portal session close failed: %s", exc)

    async def _create_session(self) -> str:
        assert self._portal is not None
        portal_proxy = self._portal
        session_token = portal.new_token()
        response = await self._call(
            lambda token: portal_proxy.create_session(
                {
                    "handle_token": ("s", token),
                    "session_handle_token": ("s", session_token),
                }
            )
        )
        if response is None:
            raise BackendDisconnectedProvider(
                "portal CreateSession: no response"
            )
        status, results = response
        if status != PORTAL_RESPONSE_SUCCESS:
            raise BackendDisconnectedProvider(
                f"portal CreateSession failed (status={status})"
            )
        handle = _unwrap_variant(results.get("session_handle"))
        if not isinstance(handle, str) or not handle:
            raise BackendDisconnectedProvider(
                f"portal CreateSession returned no session_handle: {results!r}"
            )
        return handle

    async def _call(
        self, invoke: Callable[[str], Awaitable[str]]
    ) -> tuple[int, dict[str, Any]] | None:
        """Run one portal method through the subscribe-first handshake.

        Returns ``(status, results)`` with the results variant-unwrapped,
        or ``None`` on timeout so callers can raise their own error.
        """
        response = await portal.call_with_response(
            invoke,
            timeout_s=self.response_timeout_s,
            subscriber=self.response_subscriber,
            sender=self.sender_name,
        )
        if response is None:
            return None
        status, results = response
        return status, {k: _unwrap_variant(v) for k, v in results.items()}

    async def _pump_activated(self) -> None:
        """Long-lived task: fan ``Activated`` signals into ``on_fired``."""
        assert self._portal is not None
        async for signal in self._portal.activated.catch():
            session_handle, shortcut_id, _timestamp, _opts = signal
            if session_handle != self._session_handle:
                continue
            if self._on_fired is not None and shortcut_id in self._bindings:
                self._on_fired(shortcut_id)


class BackendDisconnectedProvider(RuntimeError):
    """Raised when the portal path can't establish a session.

    Separate from :class:`BackendDisconnected` in ``perch.backend.base``
    because this layer doesn't import backend types.
    """


# ── Provider selection ─────────────────────────────────────────────────────


_ProviderFactory = Callable[[], "HotkeyProvider"]


async def choose_provider(
    on_fired: Callable[[str], None],
    *,
    kglobal_factory: _ProviderFactory | None = None,
    portal_factory: _ProviderFactory | None = None,
) -> HotkeyProvider:
    """Build and start the hotkey provider.

    Selection:

    1. ``PERCH_HOTKEY_PROVIDER`` = ``mock``, ``kglobalaccel`` or ``portal`` forces that
       provider.
    2. Inside a Flatpak sandbox, or when the caller passes ``portal_factory``,
       the portal provider — unless starting it fails in any way.
    3. Otherwise :class:`KGlobalAccelProvider`.

    ``kglobal_factory`` / ``portal_factory`` are test seams.
    """
    env_value = os.environ.get("PERCH_HOTKEY_PROVIDER", "").strip().lower()
    if env_value == "mock":
        mock = MockHotkeyProvider()
        await mock.start(on_fired)
        return mock
    if env_value == "kglobalaccel":
        return await _start_kglobalaccel(on_fired, kglobal_factory)
    if env_value == "portal":
        return await _start_portal(on_fired, portal_factory)

    if Path("/.flatpak-info").is_file() or portal_factory is not None:
        try:
            return await _start_portal(on_fired, portal_factory)
        except Exception as exc:
            # Starting creates a real session, so this one check covers a
            # missing interface, an old portal that fails every call, and a
            # session refused for any other reason.
            log.warning(
                "portal GlobalShortcuts unavailable (%s); falling back to KGlobalAccel",
                exc,
            )
    return await _start_kglobalaccel(on_fired, kglobal_factory)


async def _start_kglobalaccel(
    on_fired: Callable[[str], None],
    kglobal_factory: _ProviderFactory | None,
) -> HotkeyProvider:
    factory = kglobal_factory or KGlobalAccelProvider
    provider = factory()
    await provider.start(on_fired)
    log.info("hotkey provider: KGlobalAccel")
    return provider


async def _start_portal(
    on_fired: Callable[[str], None],
    portal_factory: _ProviderFactory | None,
) -> HotkeyProvider:
    factory = portal_factory or PortalGlobalShortcutsProvider
    provider = factory()
    await provider.start(on_fired)
    log.info("hotkey provider: Portal GlobalShortcuts")
    return provider


def generate_callback_id() -> str:
    """Short opaque id for an internal hotkey registration."""
    return f"perch-{uuid.uuid4().hex[:8]}"


__all__ = [
    "KGLOBAL_ACCEL_COMPONENT",
    "KGLOBAL_ACCEL_COMPONENT_FRIENDLY",
    "KGLOBAL_ACCEL_COMPONENT_PATH",
    "PORTAL_OBJECT",
    "PORTAL_RESPONSE_CANCELLED",
    "PORTAL_RESPONSE_OTHER_ERROR",
    "PORTAL_RESPONSE_SUCCESS",
    "PORTAL_SERVICE",
    "BackendDisconnectedProvider",
    "Bindings",
    "HotkeyBusyError",
    "HotkeyParseError",
    "HotkeyProvider",
    "KGlobalAccelProvider",
    "MockHotkeyProvider",
    "PortalGlobalShortcutsProvider",
    "choose_provider",
    "generate_callback_id",
]
