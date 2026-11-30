"""Schema-migration registry.

Each migration upgrades a document from schema version ``N`` to ``N + 1``.
The registry is wired and empty while the schema is at its first version.
Future migrations land as ``v1_to_v2.py`` etc. and are registered below.

A step receives a mutable mapping, changes it **in place** using only
mapping operations, and returns it. The same step then serves both readers:
the loader's plain ``dict`` from :mod:`tomllib`, and the dialog's
:mod:`tomlkit` document, where editing in place keeps the user's comments.

Nothing is written at load time. The dialog edits the migrated document, so
the upgraded form reaches disk with the user's next saved change and not
before (keeps dotfile repos stable across upgrades; see
``docs/02-state-format.md`` §Versioning and migration).
"""

from __future__ import annotations

from collections.abc import Callable, MutableMapping
from typing import Any

Document = MutableMapping[str, Any]
Migration = Callable[[Document], Document]

MIGRATIONS: dict[int, Migration] = {}


class MigrationError(Exception):
    """Raised when a document cannot be migrated to the current version.

    Its own class rather than ``KeyError`` so the loader can turn it into
    the ``ConfigError`` that ``docs/02-state-format.md`` §Schema reference
    promises — a pinpoint log line and a non-zero exit, not a traceback.
    Defined here rather than imported from the loader, which imports this
    module.
    """


def migrate(document: Document, from_version: int, to_version: int) -> Document:
    """Apply the registered migrations in order, returning the upgraded doc.

    A step that raises anything is reported as a :class:`MigrationError`
    naming the step: a malformed old document is a config failure, not a
    crash.
    """
    current = document
    for v in range(from_version, to_version):
        step = MIGRATIONS.get(v)
        if step is None:
            raise MigrationError(
                f"no migration registered for schema v{v} -> v{v + 1}"
            )
        try:
            current = step(current)
        except Exception as exc:
            raise MigrationError(
                f"migration v{v} -> v{v + 1} failed: {exc!r}"
            ) from exc
    return current
