"""Unit tests for the hotkey parser + MockHotkeyProvider + choose_provider.

The live ``KGlobalAccelProvider`` / ``PortalGlobalShortcutsProvider``
both need a session bus and a running service; they're covered in the
``@pytest.mark.kwin`` integration suite. Here we test the parser, the
mock provider's contract, the ``choose_provider`` selector, and the
portal path's protocol flow against an in-memory fake portal.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from perch.backend.kwin.hotkeys import (
    PORTAL_RESPONSE_CANCELLED,
    PORTAL_RESPONSE_SUCCESS,
    BackendDisconnectedProvider,
    HotkeyBusyError,
    HotkeyParseError,
    KGlobalAccelProvider,
    MockHotkeyProvider,
    PortalGlobalShortcutsProvider,
    choose_provider,
    generate_callback_id,
)
from perch.portal import request_path

# ── MockHotkeyProvider ────────────────────────────────────────────────────


async def test_mock_register_and_fire_round_trip() -> None:
    provider = MockHotkeyProvider()
    fired: list[str] = []
    await provider.start(fired.append)
    await provider.register("cb-1", "Ctrl+Alt+F12")
    provider.fire("cb-1")
    assert fired == ["cb-1"]


async def test_mock_unregistered_fire_is_dropped() -> None:
    provider = MockHotkeyProvider()
    fired: list[str] = []
    await provider.start(fired.append)
    provider.fire("never-registered")
    assert fired == []


async def test_mock_stop_clears_bindings() -> None:
    provider = MockHotkeyProvider()
    await provider.start(lambda _cid: None)
    await provider.register("cb-1", "Ctrl+A")
    await provider.stop()
    assert provider.bindings == {}
    assert provider.started is False


async def test_mock_busy_raises_hotkey_busy_error() -> None:
    provider = MockHotkeyProvider(busy={"Ctrl+Alt+F12"})
    await provider.start(lambda _cid: None)
    with pytest.raises(HotkeyBusyError):
        await provider.register("cb-1", "Ctrl+Alt+F12")


async def test_mock_register_rejects_invalid_accel() -> None:
    provider = MockHotkeyProvider()
    await provider.start(lambda _cid: None)
    with pytest.raises(HotkeyParseError):
        await provider.register("cb-1", "NotAMod+Q")


# ── choose_provider ───────────────────────────────────────────────────────


async def test_choose_provider_respects_mock_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PERCH_HOTKEY_PROVIDER", "mock")
    provider = await choose_provider(lambda _cid: None)
    assert isinstance(provider, MockHotkeyProvider)
    assert provider.started is True


async def test_choose_provider_uses_injected_factory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PERCH_HOTKEY_PROVIDER", raising=False)
    kglob = MockHotkeyProvider()
    # Use MockHotkeyProvider in place of KGlobalAccel so we never hit
    # the bus; the factory just returns it.
    def _factory() -> Any:
        return kglob

    provider = await choose_provider(lambda _cid: None, kglobal_factory=_factory)
    assert provider is kglob
    assert kglob.started is True


# ── KGlobalAccelProvider — no-bus checks ──────────────────────────────────


def test_kglobalaccel_provider_instantiable_without_start() -> None:
    # Construction alone must not hit the bus.
    provider = KGlobalAccelProvider()
    assert provider._proxy is None


async def test_kglobalaccel_provider_register_without_start_raises() -> None:
    provider = KGlobalAccelProvider()
    with pytest.raises(RuntimeError, match="not started"):
        await provider.register("cb-1", "Ctrl+A")


async def test_kglobalaccel_provider_stop_on_never_started_is_noop() -> None:
    provider = KGlobalAccelProvider()
    await provider.stop()  # must not raise


# ── generate_callback_id ─────────────────────────────────────────────────


def test_generate_callback_id_is_prefixed_and_unique() -> None:
    ids = {generate_callback_id() for _ in range(50)}
    assert len(ids) == 50
    assert all(i.startswith("perch-") for i in ids)


# ── Portal: accel translation ─────────────────────────────────────────────



# ── Portal: PortalGlobalShortcutsProvider flow (fake portal) ──────────────


class _FakeAsyncIterator:
    def __init__(self, items: list[tuple[int, dict[str, tuple[str, Any]]]]) -> None:
        self._items = list(items)
        # Park a never-completing future after items run out so the
        # provider's long-lived Activated pump doesn't see StopIteration
        # and crash the background task before the test finishes.
        self._done = asyncio.Event()

    def __aiter__(self) -> _FakeAsyncIterator:
        return self

    async def __anext__(self) -> tuple[int, dict[str, tuple[str, Any]]]:
        if self._items:
            return self._items.pop(0)
        # Block until the test tears the iterator down — catch() on a
        # real signal does the same (never raises StopAsyncIteration).
        await self._done.wait()
        raise StopAsyncIteration


_FAKE_SENDER = ":1.42"


class _FakeWaiter:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[tuple[int, dict[str, Any]]] = asyncio.Queue()
        self.closed = False

    async def wait(self, timeout_s: float) -> tuple[int, dict[str, Any]] | None:
        try:
            return await asyncio.wait_for(self.queue.get(), timeout=timeout_s)
        except TimeoutError:
            return None

    def close(self) -> None:
        self.closed = True


class _FakePortal:
    """Minimal GlobalShortcuts portal fake.

    Records every call the provider makes so tests can assert protocol
    shape. It answers the way a fast real portal can: the Response is
    emitted DURING the method call, at the path derived from the caller's
    handle_token, and reaches only a subscription already in place — a
    caller that subscribes afterwards never sees it.
    """

    def __init__(
        self,
        *,
        session_response: tuple[int, dict[str, tuple[str, Any]]] | None = None,
        bind_response: tuple[int, dict[str, tuple[str, Any]]] | None = None,
    ) -> None:
        self.create_session_calls: list[dict[str, tuple[str, Any]]] = []
        self.bind_calls: list[
            tuple[str, list[Any], str, dict[str, tuple[str, Any]]]
        ] = []
        self.events: list[str] = []
        self._subscriptions: dict[str, _FakeWaiter] = {}
        self._session_response = session_response or (
            PORTAL_RESPONSE_SUCCESS,
            {"session_handle": ("o", "/org/freedesktop/portal/desktop/session/abc")},
        )
        self._bind_response = bind_response or (PORTAL_RESPONSE_SUCCESS, {})
        self._activated = _FakeAsyncIterator([])
        self.closed: list[str] = []

    async def close_session(self, handle: str) -> None:
        self.closed.append(handle)

    async def sender(self) -> str:
        return _FAKE_SENDER

    async def subscribe(self, path: str) -> _FakeWaiter:
        self.events.append(f"subscribe {path}")
        waiter = _FakeWaiter()
        self._subscriptions[path] = waiter
        return waiter

    def _respond(
        self,
        options: dict[str, tuple[str, Any]],
        payload: tuple[int, dict[str, Any]],
    ) -> str:
        path = request_path(_FAKE_SENDER, options["handle_token"][1])
        self.events.append(f"call {path}")
        waiter = self._subscriptions.get(path)
        if waiter is not None and not waiter.closed:
            waiter.queue.put_nowait(payload)
        return path

    async def create_session(
        self, options: dict[str, tuple[str, Any]]
    ) -> str:
        self.create_session_calls.append(options)
        status, results = self._session_response
        n = len(self.create_session_calls)
        if n > 1 and "session_handle" in results:
            # A real portal hands every session its own handle.
            sig, handle = results["session_handle"]
            results = {**results, "session_handle": (sig, f"{handle}{n}")}
        return self._respond(options, (status, results))

    async def bind_shortcuts(
        self,
        session_handle: str,
        shortcuts: list[Any],
        parent_window: str,
        options: dict[str, tuple[str, Any]],
    ) -> str:
        self.bind_calls.append((session_handle, shortcuts, parent_window, options))
        return self._respond(options, self._bind_response)

    @property
    def activated(self) -> _FakeAsyncIterator:
        # Real sdbus returns the signal object; the provider code calls
        # .catch() on it. We short-circuit by making .catch() return the
        # iterator directly — see _FakeAsyncIterator.catch pattern.
        return self._activated

    def provider(self, **kwargs: Any) -> PortalGlobalShortcutsProvider:
        kwargs.setdefault("session_closer", self.close_session)
        return PortalGlobalShortcutsProvider(
            portal_factory=lambda: self,  # type: ignore[arg-type,return-value]
            response_subscriber=self.subscribe,
            sender_name=self.sender,
            response_timeout_s=1.0,
            **kwargs,
        )


# Teach _FakeAsyncIterator to act as its own catch() return so the
# provider code's ``portal.activated.catch()`` chain finds a thing to
# iterate. Attaching via monkey-patching the class keeps the fake in one
# module without needing a separate wrapper layer.
_FakeAsyncIterator.catch = lambda self: self  # type: ignore[attr-defined]


async def test_portal_provider_happy_path_creates_session_and_binds() -> None:
    fake = _FakePortal()
    provider = fake.provider()
    await provider.start(on_fired=lambda _cid: None)
    assert provider._session_handle == "/org/freedesktop/portal/desktop/session/abc"
    assert len(fake.create_session_calls) == 1
    # Session creation options must carry both tokens per the portal spec.
    session_opts = fake.create_session_calls[0]
    assert "handle_token" in session_opts
    assert "session_handle_token" in session_opts

    await provider.register("perch-quit", "Ctrl+Shift+Q", description="Quit")
    assert len(fake.bind_calls) == 1
    session_handle, shortcuts, parent_window, _opts = fake.bind_calls[0]
    assert session_handle == "/org/freedesktop/portal/desktop/session/abc"
    assert parent_window == ""
    assert len(shortcuts) == 1
    shortcut_id, sc_opts = shortcuts[0]
    assert shortcut_id == "perch-quit"
    assert sc_opts["preferred_trigger"] == ("s", "CTRL+SHIFT+q")  # xkb keysym
    assert sc_opts["description"] == ("s", "Quit")

    await provider.stop()


async def test_portal_provider_subscribes_before_each_call() -> None:
    """PERC-0048: a Response can arrive before the method returns, so the
    match must be installed first — at the path predicted from the
    handle_token — or the reply is lost and the call times out."""
    fake = _FakePortal()
    provider = fake.provider()
    await provider.start(on_fired=lambda _cid: None)
    await provider.register("perch-quit", "Ctrl+Q")
    assert len(fake.events) == 4
    for sub, call in (fake.events[0:2], fake.events[2:4]):
        assert sub.startswith("subscribe ")
        assert call == "call " + sub.removeprefix("subscribe ")
    # Both calls carry a handle_token, which is what makes the path known.
    assert "handle_token" in fake.bind_calls[0][3]
    await provider.stop()


async def test_portal_provider_bind_cancelled_raises_busy() -> None:
    fake = _FakePortal(bind_response=(PORTAL_RESPONSE_CANCELLED, {}))
    provider = fake.provider()
    await provider.start(on_fired=lambda _cid: None)
    with pytest.raises(HotkeyBusyError):
        await provider.register("perch-quit", "Ctrl+Q")
    await provider.stop()


async def test_portal_provider_unregister_drops_from_local_map() -> None:
    fake = _FakePortal()
    provider = fake.provider()
    await provider.start(on_fired=lambda _cid: None)
    await provider.register("perch-quit", "Ctrl+Q")
    assert "perch-quit" in provider._bindings
    await provider.unregister("perch-quit")
    assert "perch-quit" not in provider._bindings
    await provider.stop()


async def test_portal_provider_register_before_start_raises() -> None:
    provider = PortalGlobalShortcutsProvider()
    with pytest.raises(RuntimeError, match="not started"):
        await provider.register("cb", "Ctrl+Q")


# ── choose_provider: portal routing ───────────────────────────────────────


async def test_choose_provider_env_portal_forces_portal_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PERCH_HOTKEY_PROVIDER", "portal")
    fake_provider = MockHotkeyProvider()

    def _factory() -> Any:
        return fake_provider

    provider = await choose_provider(
        lambda _cid: None, portal_factory=_factory
    )
    assert provider is fake_provider
    assert fake_provider.started is True


async def test_choose_provider_picks_a_portal_that_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PERCH_HOTKEY_PROVIDER", raising=False)
    portal_like = MockHotkeyProvider()
    kglob_like = MockHotkeyProvider()
    provider = await choose_provider(
        lambda _cid: None,
        kglobal_factory=lambda: kglob_like,
        portal_factory=lambda: portal_like,
    )
    assert provider is portal_like
    assert kglob_like.started is False


async def test_choose_provider_falls_back_when_the_portal_session_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PERC-0048: a session that failed raised out of the backend's start()
    instead of taking the documented KGlobalAccel fallback."""
    monkeypatch.delenv("PERCH_HOTKEY_PROVIDER", raising=False)
    kglob_like = MockHotkeyProvider()

    class _FailingPortal(MockHotkeyProvider):
        async def start(self, on_fired: Any) -> None:
            raise BackendDisconnectedProvider("portal CreateSession: no response")

    provider = await choose_provider(
        lambda _cid: None,
        kglobal_factory=lambda: kglob_like,
        portal_factory=_FailingPortal,
    )
    assert provider is kglob_like
    assert kglob_like.started is True


async def test_choose_provider_env_kglobalaccel_skips_the_portal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PERCH_HOTKEY_PROVIDER", "kglobalaccel")
    kglob_like = MockHotkeyProvider()
    portal_like = MockHotkeyProvider()
    provider = await choose_provider(
        lambda _cid: None,
        kglobal_factory=lambda: kglob_like,
        portal_factory=lambda: portal_like,
    )
    assert provider is kglob_like
    assert portal_like.started is False


async def test_a_signal_pump_that_fails_is_restarted(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """PERC-0060: the pump loops ended silently on any bus error, killing
    every hotkey with no log line and no restart."""
    from perch.backend.kwin.hotkeys import _supervise_pump

    runs: list[int] = []
    parked = asyncio.Event()

    async def pump() -> None:
        runs.append(1)
        if len(runs) < 3:
            raise RuntimeError("bus error")
        await parked.wait()

    task = asyncio.create_task(_supervise_pump("test", pump, first_delay_s=0.0))
    for _ in range(20):
        await asyncio.sleep(0)
    assert len(runs) == 3
    assert "bus error" in caplog.text
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


# ── PERC-0187: the KGlobalAccel proxies use KDE's real interface ──────────
# tests/fixtures/dbus/ holds copies of /usr/share/dbus-1/interfaces/ files:
# KGlobalAccel and its Component from kglobalacceld6 6.8.3 /
# kf6-kglobalaccel 6.32.0, GlobalShortcuts and Session from
# xdg-desktop-portal (openSUSE Tumbleweed, 2026-12-04).

import xml.etree.ElementTree as ET  # noqa: E402
from pathlib import Path  # noqa: E402

from sdbus import DbusInterfaceCommonAsync  # noqa: E402
from sdbus.dbus_proxy_async_method import DbusMethodAsync  # noqa: E402
from sdbus.dbus_proxy_async_signal import DbusSignalAsync  # noqa: E402

_DBUS_XML = Path(__file__).parents[2] / "fixtures" / "dbus"
_XML_FOR_INTERFACE = {
    "org.kde.KGlobalAccel": "kf6_org.kde.KGlobalAccel.xml",
    "org.kde.kglobalaccel.Component": "kf6_org.kde.kglobalaccel.Component.xml",
    "org.freedesktop.portal.GlobalShortcuts": "org.freedesktop.portal.GlobalShortcuts.xml",
    "org.freedesktop.portal.Session": "org.freedesktop.portal.Session.xml",
}


def _xml_members(interface: str) -> dict[tuple[str, str], list[tuple[str, str]]]:
    """(kind, name) → every (in-signature, out-signature) the XML declares."""
    root = ET.parse(_DBUS_XML / _XML_FOR_INTERFACE[interface]).getroot()
    out: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for iface in root.iter("interface"):
        if iface.get("name") != interface:
            continue
        for member in iface:
            if member.tag not in ("method", "signal"):
                continue
            args = [a for a in member if a.tag == "arg"]
            if member.tag == "signal":
                sig_in, sig_out = "", "".join(a.get("type", "") for a in args)
            else:
                sig_in = "".join(
                    a.get("type", "") for a in args if a.get("direction", "in") == "in"
                )
                sig_out = "".join(
                    a.get("type", "") for a in args if a.get("direction") == "out"
                )
            out.setdefault((member.tag, member.get("name", "")), []).append(
                (sig_in, sig_out)
            )
    return out


def _proxy_members(cls: type) -> list[tuple[str, str, str, str, str]]:
    found = []
    for attr in vars(cls).values():
        if isinstance(attr, DbusMethodAsync):
            found.append(
                ("method", attr.method_name, attr.input_signature,
                 attr.result_signature, attr.interface_name)
            )
        elif isinstance(attr, DbusSignalAsync):
            found.append(
                ("signal", attr.signal_name, "", attr.signal_signature,
                 attr.interface_name)
            )
    return found


def test_hotkey_proxies_match_the_shipped_interface_files() -> None:
    """Every D-Bus member the hotkey providers call exists with the shape the
    service declares. setShortcutKeys was declared asaib→ai (KF6: no such
    method), and globalShortcutPressed was looked for on the wrong interface."""
    from perch.backend.kwin import hotkeys as hk

    proxies = [
        c for c in vars(hk).values()
        if isinstance(c, type)
        and issubclass(c, DbusInterfaceCommonAsync)
        and c.__module__ == hk.__name__
    ]
    seen: set[tuple[str, str, str]] = set()
    for cls in proxies:
        for kind, name, sig_in, sig_out, iface in _proxy_members(cls):
            declared = _xml_members(iface)
            assert (kind, name) in declared, f"{iface} has no {kind} {name}"
            assert (sig_in, sig_out) in declared[(kind, name)], (
                f"{iface}.{name}: Perch uses ({sig_in!r}, {sig_out!r}); "
                f"the service declares {declared[(kind, name)]!r}"
            )
            seen.add((kind, name, iface))
    # The calls KGlobalAccel needs, on the interfaces that carry them.
    for needed in (
        ("method", "doRegister", "org.kde.KGlobalAccel"),
        ("method", "setShortcutKeys", "org.kde.KGlobalAccel"),
        ("method", "globalShortcutAvailable", "org.kde.KGlobalAccel"),
        ("method", "unregister", "org.kde.KGlobalAccel"),
        ("signal", "globalShortcutPressed", "org.kde.kglobalaccel.Component"),
        ("method", "Close", "org.freedesktop.portal.Session"),
    ):
        assert needed in seen, f"no proxy declares {needed}"


class _FakeKGlobalAccel:
    """KGlobalAccel as measured live on Plasma 6.8 (2026-12-04): a key set on
    an action that was never doRegister'ed is refused (empty reply), a key
    another component owns is still granted, and only
    globalShortcutAvailable tells the two apart."""

    def __init__(self, taken: set[int] | None = None) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.taken = taken or set()
        self._registered: set[str] = set()
        self.unregister_result = True

    async def do_register(self, action_id: list[str]) -> None:
        self.calls.append(("doRegister", list(action_id)))
        self._registered.add(action_id[1])

    async def global_shortcut_available(
        self, key: tuple[list[int]], component: str
    ) -> bool:
        self.calls.append(("globalShortcutAvailable", key, component))
        return key[0][0] not in self.taken

    async def set_shortcut_keys(
        self, action_id: list[str], keys: list[tuple[list[int]]], flags: int
    ) -> list[tuple[list[int]]]:
        self.calls.append(("setShortcutKeys", list(action_id), keys, flags))
        if action_id[1] not in self._registered:
            return []
        return [([seq[0][0], 0, 0, 0],) for seq in keys]

    async def unregister(self, component: str, action: str) -> bool:
        self.calls.append(("unregister", component, action))
        return self.unregister_result


class _FakeComponent:
    def __init__(self) -> None:
        self.presses: asyncio.Queue[tuple[str, str, int]] = asyncio.Queue()

    @property
    def global_shortcut_pressed(self) -> _FakeComponent:
        return self

    def catch(self) -> _FakeComponent:
        return self

    def __aiter__(self) -> _FakeComponent:
        return self

    async def __anext__(self) -> tuple[str, str, int]:
        return await self.presses.get()


def _kga_provider(
    fake: _FakeKGlobalAccel, component: _FakeComponent | None = None
) -> KGlobalAccelProvider:
    comp = component or _FakeComponent()
    return KGlobalAccelProvider(
        proxy_factory=lambda: fake,  # type: ignore[arg-type,return-value]
        component_factory=lambda: comp,  # type: ignore[arg-type,return-value]
    )


async def test_kglobalaccel_registers_the_action_before_setting_its_key() -> None:
    fake = _FakeKGlobalAccel()
    provider = _kga_provider(fake)
    await provider.start(lambda _cid: None)
    await provider.register("cb-1", "Ctrl+Alt+Q", description="Quit")
    names = [c[0] for c in fake.calls]
    assert names.index("doRegister") < names.index("setShortcutKeys")
    _, action_id, keys, flags = next(c for c in fake.calls if c[0] == "setShortcutKeys")
    assert action_id == ["perch", "cb-1", "Perch", "Quit"]
    assert keys == [([0x0C000051],)]
    assert flags == 0x2 | 0x4  # SetPresent | NoAutoloading
    await provider.stop()


async def test_kglobalaccel_refuses_a_key_another_component_owns() -> None:
    meta_left = 0x10000000 | 0x01000012
    fake = _FakeKGlobalAccel(taken={meta_left})
    provider = _kga_provider(fake)
    await provider.start(lambda _cid: None)
    with pytest.raises(HotkeyBusyError):
        await provider.register("cb-1", "Meta+Left")
    assert not any(c[0] == "setShortcutKeys" for c in fake.calls)
    await provider.stop()


async def test_kglobalaccel_binds_named_keys() -> None:
    fake = _FakeKGlobalAccel()
    provider = _kga_provider(fake)
    await provider.start(lambda _cid: None)
    await provider.register("cb-1", "Meta+Left")
    await provider.register("cb-2", "Ctrl+Esc")
    sets = [c for c in fake.calls if c[0] == "setShortcutKeys"]
    assert [s[2] for s in sets] == [
        [([0x10000000 | 0x01000012],)],
        [([0x04000000 | 0x01000000],)],
    ]
    await provider.stop()


async def test_kglobalaccel_press_on_the_component_fires_the_callback() -> None:
    fake, comp = _FakeKGlobalAccel(), _FakeComponent()
    provider = _kga_provider(fake, comp)
    fired: list[str] = []
    await provider.start(fired.append)
    await provider.register("cb-1", "Ctrl+Alt+Q")
    comp.presses.put_nowait(("other-app", "cb-1", 0))
    comp.presses.put_nowait(("perch", "cb-1", 0))
    for _ in range(20):
        await asyncio.sleep(0)
    assert fired == ["cb-1"]
    await provider.stop()


def test_kglobalaccel_listens_on_perchs_component_path() -> None:
    from perch.backend.kwin.hotkeys import KGLOBAL_ACCEL_COMPONENT_PATH

    assert KGLOBAL_ACCEL_COMPONENT_PATH == "/component/perch"


async def test_kglobalaccel_unregister_uses_component_and_action_names(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = _FakeKGlobalAccel()
    provider = _kga_provider(fake)
    await provider.start(lambda _cid: None)
    await provider.register("cb-1", "Ctrl+Alt+Q")
    fake.unregister_result = False
    with caplog.at_level("WARNING", logger="perch.backend.kwin.hotkeys"):
        await provider.unregister("cb-1")
    assert ("unregister", "perch", "cb-1") in fake.calls
    assert any(r.levelname == "WARNING" for r in caplog.records)
    await provider.stop()


# ── PERC-0188: the portal binds the whole set in one call per session ────


async def test_portal_binds_every_shortcut_in_one_call_on_a_fresh_session() -> None:
    """GlobalShortcuts.xml: an application can only bind a session's
    shortcuts once. A second hotkey needs a new session carrying both."""
    fake = _FakePortal()
    provider = fake.provider()
    await provider.start(on_fired=lambda _cid: None)
    await provider.register("snap-a", "Ctrl+Alt+A")
    await provider.register("snap-b", "Ctrl+Alt+B")
    assert len(fake.create_session_calls) == 2
    last_ids = sorted(sc[0] for sc in fake.bind_calls[-1][1])
    assert last_ids == ["snap-a", "snap-b"]
    sessions = [call[0] for call in fake.bind_calls]
    assert len(set(sessions)) == len(sessions)
    await provider.stop()


async def test_portal_closes_the_replaced_and_the_last_session() -> None:
    fake = _FakePortal()
    provider = fake.provider(session_closer=fake.close_session)
    await provider.start(on_fired=lambda _cid: None)
    await provider.register("snap-a", "Ctrl+Alt+A")
    first = fake.bind_calls[0][0]
    await provider.register("snap-b", "Ctrl+Alt+B")
    assert fake.closed == [first]
    await provider.stop()
    assert len(fake.closed) == 2


@pytest.mark.parametrize(
    ("accel", "trigger"),
    [
        ("Esc", "Escape"),
        ("Ctrl+Alt+T", "CTRL+ALT+t"),
        ("Meta+PgUp", "LOGO+Prior"),
        ("Ctrl+Del", "CTRL+Delete"),
        ("Ctrl+Backspace", "CTRL+BackSpace"),
        ("Ctrl++", "CTRL+plus"),
        ("Super+Left", "LOGO+Left"),
    ],
)
async def test_portal_sends_xkb_keysym_names(accel: str, trigger: str) -> None:
    fake = _FakePortal()
    provider = fake.provider()
    await provider.start(on_fired=lambda _cid: None)
    await provider.register("cb", accel)
    _, shortcuts, _, _ = fake.bind_calls[-1]
    assert shortcuts[0][1]["preferred_trigger"] == ("s", trigger)
    await provider.stop()


async def test_choose_provider_falls_back_on_any_portal_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A portal error other than BackendDisconnectedProvider used to escape
    and fail the whole KWin start."""
    from perch.backend.kwin import hotkeys as hk

    monkeypatch.delenv("PERCH_HOTKEY_PROVIDER", raising=False)

    async def _yes() -> bool:
        return True

    # Older code probed before starting; keep that probe off the real bus.
    monkeypatch.setattr(hk, "_is_portal_available", lambda _f: _yes(), raising=False)
    kglob_like = MockHotkeyProvider()

    class _BrokenPortal(MockHotkeyProvider):
        async def start(self, on_fired: Any) -> None:
            raise RuntimeError("org.freedesktop.DBus.Error.AccessDenied")

    provider = await choose_provider(
        lambda _cid: None,
        kglobal_factory=lambda: kglob_like,
        portal_factory=_BrokenPortal,
    )
    assert provider is kglob_like


# ── PERC-0189: idempotent start, a back-off that resets, Ctrl++ ──────────


async def test_a_second_portal_start_keeps_one_listener() -> None:
    fake = _FakePortal()
    provider = fake.provider()
    await provider.start(lambda _cid: None)
    pump = provider._activated_task
    await provider.start(lambda _cid: None)
    assert provider._activated_task is pump
    assert len(fake.create_session_calls) == 1
    await provider.stop()


async def test_a_second_kglobalaccel_start_keeps_one_listener() -> None:
    fake, comp = _FakeKGlobalAccel(), _FakeComponent()
    provider = _kga_provider(fake, comp)
    fired: list[str] = []
    await provider.start(lambda _cid: None)
    await provider.start(fired.append)
    await provider.register("cb-1", "Ctrl+Alt+Q")
    comp.presses.put_nowait(("perch", "cb-1", 0))
    comp.presses.put_nowait(("perch", "cb-1", 0))
    for _ in range(20):
        await asyncio.sleep(0)
    assert fired == ["cb-1", "cb-1"]  # each press once, to the latest callback
    await provider.stop()


async def test_pump_back_off_resets_after_a_healthy_run() -> None:
    from perch.backend.kwin.hotkeys import _supervise_pump

    now = [0.0]
    delays: list[float] = []
    runs = [0]

    async def fake_sleep(delay: float) -> None:
        delays.append(delay)
        if len(delays) >= 4:
            raise asyncio.CancelledError

    async def pump() -> None:
        runs[0] += 1
        if runs[0] == 3:
            now[0] += 3600.0  # a long healthy run before this failure
        raise RuntimeError("bus error")

    with pytest.raises(asyncio.CancelledError):
        await _supervise_pump(
            "test", pump, first_delay_s=1.0, max_delay_s=30.0,
            clock=lambda: now[0], sleep=fake_sleep,
        )
    assert delays == [1.0, 2.0, 1.0, 2.0]


async def test_the_plus_key_binds_on_kwin() -> None:
    provider = MockHotkeyProvider()
    await provider.start(lambda _cid: None)
    await provider.register("cb-1", "Ctrl++")
    assert "cb-1" in provider.bindings
