"""Background tasks kept alive until they finish.

``asyncio`` holds only a weak reference to a task, so one nobody else
keeps can be collected mid-run and silently stop (ruff RUF006). And an
exception nobody retrieves is reported on the root logger, which Perch's
logging never touches, so it misses ``perch.log``. :func:`spawn` fixes
both for every module that fires off work from a synchronous slot.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from typing import Any


def spawn[T](
    coro: Coroutine[Any, Any, T],
    held: set[asyncio.Task[T]],
    *,
    log: logging.Logger,
    what: str,
) -> asyncio.Task[T]:
    """Schedule ``coro``, keep it in ``held`` until done, log what it raises.

    ``what`` names the work in the log line ("intent task", "portal call").
    """
    task = asyncio.create_task(coro)
    held.add(task)

    def done(finished: asyncio.Task[T]) -> None:
        held.discard(finished)
        if finished.cancelled():
            return
        exc = finished.exception()
        if exc is not None:
            log.error("%s failed: %s", what, exc, exc_info=exc)

    task.add_done_callback(done)
    return task
