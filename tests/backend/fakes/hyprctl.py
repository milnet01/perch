"""Fake ``hyprctl``: a thin client for Hyprland's request socket.

Copied into a temporary ``bin/`` as the ``hyprctl`` executable. Like the
real tool, it writes ``[flags]/command args`` to
``$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/.socket.sock`` and
prints the reply. Standard library only: it runs as its own process.
"""

from __future__ import annotations

import os
import socket
import sys


def main(argv: list[str]) -> int:
    flags = ""
    batch = False
    args = list(argv)
    while args and args[0].startswith("-"):
        flag = args.pop(0)
        if flag == "-j":
            flags += "j"
        elif flag == "--batch":
            batch = True
    if not args:
        print("usage: hyprctl [-j] <command> [args]", file=sys.stderr)
        return 1
    path = os.path.join(
        os.environ["XDG_RUNTIME_DIR"],
        "hypr",
        os.environ["HYPRLAND_INSTANCE_SIGNATURE"],
        ".socket.sock",
    )
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.connect(path)
        request = f"[[BATCH]]{' '.join(args)}" if batch else f"{flags}/{' '.join(args)}"
        sock.sendall(request.encode())
        sock.shutdown(socket.SHUT_WR)
        chunks = []
        while chunk := sock.recv(65536):
            chunks.append(chunk)
    sys.stdout.write(b"".join(chunks).decode())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
