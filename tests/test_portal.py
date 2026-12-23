"""Tests for the shared portal Request/Response handshake (PERC-0048)."""

from __future__ import annotations

from typing import Any

import pytest

from perch.portal import call_with_response, request_path


def test_request_path_follows_the_portal_rule() -> None:
    assert (
        request_path(":1.42", "abc")
        == "/org/freedesktop/portal/desktop/request/1_42/abc"
    )


class _Waiter:
    def __init__(self, log: list[str], path: str) -> None:
        self.log = log
        self.path = path
        self.payload: tuple[int, dict[str, Any]] | None = None

    async def wait(self, timeout_s: float) -> tuple[int, dict[str, Any]] | None:
        del timeout_s
        return self.payload

    def close(self) -> None:
        self.log.append(f"close {self.path}")


async def test_a_portal_ignoring_handle_token_moves_the_subscription() -> None:
    log: list[str] = []
    waiters: dict[str, _Waiter] = {}

    async def subscribe(path: str) -> _Waiter:
        log.append(f"subscribe {path}")
        waiters[path] = _Waiter(log, path)
        waiters[path].payload = (0, {"ok": True}) if path == "/legacy" else None
        return waiters[path]

    async def sender() -> str:
        return ":1.7"

    async def invoke(token: str) -> str:
        log.append(f"call {token}")
        return "/legacy"

    result = await call_with_response(
        invoke, timeout_s=0.1, subscriber=subscribe, sender=sender
    )
    assert result == (0, {"ok": True})
    assert log[0].startswith("subscribe /org/freedesktop/portal/desktop/request/1_7/")
    assert log[1].startswith("call ")
    assert log[2].startswith("close /org/")
    assert log[3:] == ["subscribe /legacy", "close /legacy"]


class _Bus:
    """A connection whose every reply is addressed to ``name``."""

    def __init__(self, name: str) -> None:
        self.destination = name
        self.matched: list[str] = []

    def new_method_call_message(self, *_args: str) -> None: ...

    async def call_async(self, _message: object) -> _Bus:
        return self

    async def match_signal_async(
        self, _service: str, path: str, _interface: str, _member: str, callback: Any
    ) -> _Slot:
        self.matched.append(path)
        callback(self)
        return _Slot()

    def get_contents(self) -> tuple[int, dict[str, Any]]:
        return 0, {"from": self.destination}


class _Slot:
    def close(self) -> None: ...


async def test_the_handshake_stays_on_one_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    """A backend starting mid-handshake replaces sdbus's default bus; the
    portal still answers the connection that called (PERC-0255)."""
    import sdbus

    first, second = _Bus(":1.1"), _Bus(":1.2")
    buses = iter([first])
    monkeypatch.setattr(sdbus, "get_default_bus", lambda: next(buses, second))

    async def invoke(token: str) -> str:
        return request_path(":1.1", token)

    assert await call_with_response(invoke, timeout_s=1) == (0, {"from": ":1.1"})
    assert len(first.matched) == 1 and second.matched == []
