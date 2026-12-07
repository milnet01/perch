"""Fake Sway: a stand-in ``i3ipc`` package serving canned Sway IPC replies.

``i3ipc`` is an optional extra that the dev environment does not install,
so there is no real client to put in front of a fake i3-IPC socket. This
fake replaces the package instead. Its classes copy the behaviour of
i3ipc 2.2.1 that ``SwayBackend`` relies on: ``Con.leaves()`` keeps only
``type == "con"`` nodes, absent reply fields read as ``None``, and
``current_mode`` is an ``OutputMode`` object, not a dict. The replies are
shaped like Sway's own ``GET_TREE`` / ``GET_OUTPUTS`` / ``GET_WORKSPACES``
JSON.
"""

from __future__ import annotations

import sys
import types
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, ClassVar

import pytest

_RECT = {"x": 0, "y": 0, "width": 2560, "height": 1440}

#: ``swaymsg -t get_tree`` for one output, one workspace and one tiled window.
TREE: dict[str, Any] = {
    "id": 1,
    "type": "root",
    "name": "root",
    "rect": _RECT,
    "nodes": [
        {
            "id": 2,
            "type": "output",
            "name": "__i3",
            "rect": _RECT,
            "nodes": [
                {
                    "id": 3,
                    "type": "workspace",
                    "name": "__i3_scratch",
                    "num": -1,
                    "rect": _RECT,
                    "nodes": [],
                    "floating_nodes": [],
                }
            ],
        },
        {
            "id": 4,
            "type": "output",
            "name": "DP-1",
            "rect": _RECT,
            "nodes": [
                {
                    "id": 5,
                    "type": "workspace",
                    "name": "1",
                    "num": 1,
                    "rect": _RECT,
                    "nodes": [
                        {
                            "id": 7,
                            "type": "con",
                            "name": "Mozilla Firefox",
                            "app_id": "firefox",
                            "pid": 4242,
                            "fullscreen_mode": 0,
                            "shell": "xdg_shell",
                            "rect": {"x": 0, "y": 0, "width": 2560, "height": 1440},
                            "nodes": [],
                            "floating_nodes": [],
                        }
                    ],
                    "floating_nodes": [],
                }
            ],
        },
    ],
}

_MODE = {"width": 2560, "height": 1440, "refresh": 59951}

#: ``swaymsg -t get_outputs``.
OUTPUTS: list[dict[str, Any]] = [
    {
        "name": "DP-1",
        "make": "Dell",
        "model": "U2720Q",
        "serial": "0000",
        "active": True,
        "dpms": True,
        "primary": False,
        "scale": 1.0,
        "transform": "normal",
        "current_workspace": "1",
        "modes": [_MODE],
        "current_mode": _MODE,
        "rect": _RECT,
    }
]

#: ``swaymsg -t get_workspaces``.
WORKSPACES: list[dict[str, Any]] = [
    {"num": 1, "name": "1", "focused": True, "visible": True, "output": "DP-1", "rect": _RECT}
]


# ── i3ipc 2.2.1 look-alikes ───────────────────────────────────────────────


class Rect:
    def __init__(self, data: dict[str, int]) -> None:
        self.x = data["x"]
        self.y = data["y"]
        self.width = data["width"]
        self.height = data["height"]


class OutputMode:
    """Like i3ipc's: subscriptable for old callers, but not a dict."""

    def __init__(self, data: dict[str, int]) -> None:
        self.width = data["width"]
        self.height = data["height"]
        self.refresh = data["refresh"]

    def __getitem__(self, item: str) -> int:
        if not hasattr(self, item):
            raise KeyError(item)
        value: int = getattr(self, item)
        return value


class _Reply:
    _members: ClassVar[tuple[tuple[str, Callable[[Any], Any]], ...]] = ()

    def __init__(self, data: dict[str, Any]) -> None:
        self.ipc_data = data
        for name, convert in self._members:
            value = data.get(name)
            setattr(self, name, None if value is None else convert(value))


class OutputReply(_Reply):
    _members = (
        ("name", str),
        ("active", bool),
        ("primary", bool),
        ("current_workspace", str),
        ("rect", Rect),
        ("scale", float),
        ("focused", bool),
        ("current_mode", OutputMode),
    )


class WorkspaceReply(_Reply):
    _members = (
        ("num", int),
        ("name", str),
        ("visible", bool),
        ("focused", bool),
        ("output", str),
        ("rect", Rect),
    )


class CommandReply(_Reply):
    _members = (("success", bool), ("error", str))


class Con:
    _PROPS = (
        "fullscreen_mode", "id", "name", "num", "scratchpad_state", "type", "pid", "app_id",
    )

    def __init__(self, data: dict[str, Any], parent: Con | None) -> None:
        self.parent = parent
        for prop in self._PROPS:
            setattr(self, prop, data.get(prop))
        self.nodes = [Con(n, self) for n in data.get("nodes", [])]
        self.floating_nodes = [Con(n, self) for n in data.get("floating_nodes", [])]
        props = data.get("window_properties", {})
        self.window_class: str | None = props.get("class")
        self.rect = Rect(data["rect"])
        self.deco_rect = Rect(data.get("deco_rect", {"x": 0, "y": 0, "width": 0, "height": 0}))

    def __iter__(self) -> Iterator[Con]:
        queue = deque(self.nodes)
        queue.extend(self.floating_nodes)
        while queue:
            con = queue.popleft()
            yield con
            queue.extend(con.nodes)
            queue.extend(con.floating_nodes)

    def descendants(self) -> list[Con]:
        return list(self)

    def leaves(self) -> list[Con]:
        return [
            c
            for c in self
            if not c.nodes
            and getattr(c, "type", None) == "con"
            and getattr(c.parent, "type", None) != "dockarea"
        ]


class Connection:
    """``i3ipc.aio.Connection`` over the canned replies above."""

    def __init__(self, socket_path: str | None = None, auto_reconnect: bool = False) -> None:
        self.socket_path = socket_path
        self.commands: list[str] = []

    async def connect(self) -> Connection:
        if self.socket_path is None or not Path(self.socket_path).exists():
            raise FileNotFoundError(self.socket_path)
        return self

    async def get_tree(self) -> Con:
        return Con(TREE, None)

    async def get_outputs(self) -> list[OutputReply]:
        return [OutputReply(o) for o in OUTPUTS]

    async def get_workspaces(self) -> list[WorkspaceReply]:
        return [WorkspaceReply(w) for w in WORKSPACES]

    async def command(self, cmd: str) -> list[CommandReply]:
        self.commands.append(cmd)
        # Sway answers once per command; ";" and "," both separate them.
        return [CommandReply({"success": True}) for _ in cmd.replace(";", ",").split(",")]

    def main_quit(self) -> None:
        """Ends ``main()``; like i3ipc's, it does not close the socket."""


@asynccontextmanager
async def serve(monkeypatch: pytest.MonkeyPatch, workdir: Path) -> AsyncIterator[None]:
    """Install the fake ``i3ipc`` and point ``$SWAYSOCK`` at a placeholder."""
    sock = workdir / "sway-ipc.sock"
    sock.touch()
    monkeypatch.setenv("SWAYSOCK", str(sock))

    package = types.ModuleType("i3ipc")
    aio = types.ModuleType("i3ipc.aio")
    aio.Connection = Connection  # type: ignore[attr-defined]
    package.aio = aio  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "i3ipc", package)
    monkeypatch.setitem(sys.modules, "i3ipc.aio", aio)
    yield
