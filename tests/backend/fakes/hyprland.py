"""Fake Hyprland: its request and event sockets, plus a fake ``hyprctl``.

``HyprlandBackend`` queries through ``hyprctl -j`` and reads events from
``.socket2.sock``. This fake serves both sockets under a temporary
``$XDG_RUNTIME_DIR/hypr/<signature>/`` and puts a ``hyprctl`` first on
``$PATH`` that talks to the request socket the way the real one does, so the
backend's own subprocess, JSON decoding and event-socket code all run.
Replies are shaped like Hyprland 0.45's ``hyprctl -j`` output; a client's
``monitor`` is the monitor's numeric id, as Hyprland reports it.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

SIGNATURE = "fake_0451_1700000000"

_WORKSPACE = {
    "id": 1,
    "name": "1",
    "monitor": "DP-1",
    "monitorID": 0,
    "windows": 1,
    "hasfullscreen": False,
    "lastwindow": "0x5a1c3e2f9b10",
    "lastwindowtitle": "Mozilla Firefox",
}

#: ``hyprctl -j <query>`` replies.
REPLIES: dict[str, Any] = {
    "version": {"branch": "main", "version": "0.45.2", "tag": "v0.45.2", "flags": []},
    "monitors": [
        {
            "id": 0,
            "name": "DP-1",
            "description": "Dell Inc. DELL U2720Q",
            "make": "Dell Inc.",
            "model": "DELL U2720Q",
            "width": 2560,
            "height": 1440,
            "refreshRate": 59.951,
            "x": 0,
            "y": 0,
            "activeWorkspace": {"id": 1, "name": "1"},
            "specialWorkspace": {"id": 0, "name": ""},
            "reserved": [0, 40, 0, 0],
            "scale": 1.0,
            "transform": 0,
            "focused": True,
            "dpmsStatus": True,
            "vrr": False,
            "disabled": False,
        }
    ],
    "clients": [
        {
            "address": "0x5a1c3e2f9b10",
            "mapped": True,
            "hidden": False,
            "at": [10, 50],
            "size": [1200, 800],
            "workspace": {"id": 1, "name": "1"},
            "floating": True,
            "monitor": 0,
            "class": "firefox",
            "title": "Mozilla Firefox",
            "initialClass": "firefox",
            "initialTitle": "Mozilla Firefox",
            "pid": 4242,
            "xwayland": False,
            "pinned": False,
            "fullscreen": 0,
            "fullscreenClient": 0,
            "grouped": [],
            "tags": [],
            "focusHistoryID": 0,
        }
    ],
    "workspaces": [_WORKSPACE],
    "activeworkspace": _WORKSPACE,
}

#: The window-targeted dispatchers of Hyprland before 0.57 (wiki 0.54.0,
#: Configuring/Dispatchers) that Perch sends.
_DISPATCHERS = frozenset(
    {"movetoworkspacesilent", "movewindowpixel", "resizewindowpixel",
     "fullscreenstate", "focuswindow", "closewindow"}
)

#: Every request the fake received, in order: "j/clients",
#: "dispatch movewindowpixel exact 1 2,address:0x…", one entry per command
#: of a batch.
REQUESTS: list[str] = []


def _answer(request: str) -> str:
    if request.startswith("[[BATCH]]"):
        # hyprctl --batch: commands split on ";", replies blank-line separated.
        parts = [p.strip() for p in request.removeprefix("[[BATCH]]").split(";") if p.strip()]
        return "\n\n\n".join(_answer(f"/{p}") for p in parts)
    REQUESTS.append(request.lstrip("/"))
    flags, _, command = request.partition("/")
    name, _, args = command.partition(" ")
    if name == "dispatch":
        return "ok" if args.split(" ", 1)[0] in _DISPATCHERS else "Invalid dispatcher"
    if name not in REPLIES:
        return "unknown request"
    if "j" in flags:
        return json.dumps(REPLIES[name])
    return str(REPLIES[name])


async def _on_request(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    request = (await reader.read()).decode()
    writer.write(_answer(request).encode())
    await writer.drain()
    writer.close()
    await writer.wait_closed()


@asynccontextmanager
async def serve(monkeypatch: pytest.MonkeyPatch, workdir: Path) -> AsyncIterator[None]:
    # A short root: a unix socket path must fit in 108 bytes, and pytest's
    # tmp_path for a long test name does not.
    runtime = Path(tempfile.mkdtemp(prefix="perch-hypr-"))
    events: list[asyncio.StreamWriter] = []

    async def _on_event_client(
        _reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        events.append(writer)

    REQUESTS.clear()
    try:
        base = runtime / "hypr" / SIGNATURE
        base.mkdir(parents=True)
        requests = await asyncio.start_unix_server(_on_request, path=str(base / ".socket.sock"))
        event_server = await asyncio.start_unix_server(
            _on_event_client, path=str(base / ".socket2.sock")
        )

        bindir = workdir / "bin"
        bindir.mkdir()
        hyprctl = bindir / "hyprctl"
        source = Path(__file__).with_name("hyprctl.py").read_text()
        hyprctl.write_text(f"#!{sys.executable} -I\n{source}")
        hyprctl.chmod(0o755)

        monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
        monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", SIGNATURE)
        monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
        try:
            yield
        finally:
            for writer in events:
                writer.close()
            for server in (requests, event_server):
                server.close()
                await server.wait_closed()
    finally:
        shutil.rmtree(runtime, ignore_errors=True)
