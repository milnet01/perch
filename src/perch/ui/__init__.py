"""User-interface layer.

Everything in this package is built on ``PySide6.QtWidgets`` and talks to the
core only via :mod:`perch.ui.intents` — a typed intent ADT the core reducer
consumes. From :mod:`perch.backend` it imports only the shared data types
and the :class:`~perch.backend.base.WindowBackend` interface, never a
concrete backend. See
``docs/01-architecture.md`` §Layers and ``docs/08-ui.md``.
"""

from __future__ import annotations
