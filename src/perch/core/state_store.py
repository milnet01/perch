"""``state.json`` persistence — last-seen geometries, active profile/layout.

Spec: ``docs/02-state-format.md`` §``state.json`` and §Atomic writes.
``StateStore`` owns the on-disk representation plus the in-memory model
that the reducer mutates. Writes are atomic (tmp → fsync → rename → fsync
dir — same recipe as ``config.toml``) and debounced: a run of cheap
geometry updates produces one disk flush, not dozens.

The debounce also fulfils the docs/02 §Write cadence promise: never more
often than every 5 s, always on clean shutdown.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from perch.backend.types import DesktopIndex, Geometry, OutputName
from perch.config.writer import atomic_write
from perch.paths import ensure_dir

CURRENT_STATE_SCHEMA_VERSION = 1

#: A remembered window not seen for this many days is forgotten at load
#: (docs/02-state-format.md §Retention).
RETENTION_DAYS = 90

log = logging.getLogger(__name__)


class StateLoadError(ValueError):
    """Raised when a state document cannot be parsed into a :class:`PersistedState`.

    :meth:`StateStore.load` catches this per candidate file and falls through
    to ``state.json.bak``; it is not itself the both-files-failed signal.
    """


StateMigration = Callable[[dict[str, Any]], dict[str, Any]]

# ``docs/02-state-format.md`` §Versioning and migration applies to both
# files: a state document older than this build is migrated in memory and
# written back at the current version on the next flush. Wired and empty at
# schema version 1; a future step lands here as ``{1: _v1_to_v2}``.
STATE_MIGRATIONS: dict[int, StateMigration] = {}


class StateMigrationError(StateLoadError):
    """Raised when a state document cannot be brought to the current version.

    Handled like :class:`StateSchemaTooNew` rather than like a parse
    failure: falling through to ``.bak`` would only meet the same missing
    step, and rotating a file this build cannot read would destroy it.
    """


def migrate_state(
    raw: dict[str, Any], from_version: int, to_version: int
) -> dict[str, Any]:
    """Apply the registered state migrations in order."""
    current = raw
    for v in range(from_version, to_version):
        step = STATE_MIGRATIONS.get(v)
        if step is None:
            raise StateMigrationError(
                f"no state migration registered for v{v} -> v{v + 1}"
            )
        current = step(current)
    return current


class StateSchemaTooNew(StateLoadError):
    """Raised when ``schema_version`` is higher than this build understands.

    Distinct from a parse failure because the response differs:
    ``docs/02-state-format.md`` §Versioning and migration says Perch *refuses*
    such a file, and refusing has to mean leaving it intact. A plain parse
    failure falls back to ``.bak``; this one latches the store read-only so
    the next flush cannot rotate a file we could not read.
    """


@dataclass
class WindowRecord:
    """One remembered window, keyed by its identity string."""

    identity: str
    geometry: Geometry
    monitor: OutputName
    desktop: DesktopIndex
    last_seen: str  # ISO-8601 UTC — kept as a string so JSON round-trips stay byte-exact

    def to_json(self) -> dict[str, Any]:
        return {
            "identity": self.identity,
            "geometry": asdict(self.geometry),
            "monitor": self.monitor,
            "desktop": self.desktop,
            "last_seen": self.last_seen,
        }

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> WindowRecord:
        # A missing field, a non-dict record or a field of the wrong type is
        # a malformed document, not a programming error: it has to reach
        # load()'s .bak fallback as a StateLoadError. Geometry does not check
        # its own fields, so a string here would fail later, mid-placement.
        try:
            g = raw["geometry"]
            record = cls(
                identity=_typed(raw["identity"], str, "identity"),
                geometry=Geometry(
                    x=_typed(g["x"], int, "geometry.x"),
                    y=_typed(g["y"], int, "geometry.y"),
                    w=_typed(g["w"], int, "geometry.w"),
                    h=_typed(g["h"], int, "geometry.h"),
                ),
                monitor=_typed(raw["monitor"], str, "monitor"),
                desktop=_typed(raw["desktop"], int, "desktop"),
                last_seen=_typed(raw["last_seen"], str, "last_seen"),
            )
        except (KeyError, TypeError, IndexError) as exc:
            raise StateLoadError(f"malformed window record: {exc}") from exc
        return record


@dataclass
class PersistedState:
    """The on-disk document, in memory."""

    schema_version: int = CURRENT_STATE_SCHEMA_VERSION
    active_profile: str | None = None
    active_layout: str | None = None
    windows: dict[str, WindowRecord] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "active_profile": self.active_profile,
            "active_layout": self.active_layout,
            "windows": {k: v.to_json() for k, v in self.windows.items()},
        }

    @classmethod
    def from_json(cls, raw: Any) -> PersistedState:
        if not isinstance(raw, dict):
            raise StateLoadError("state.json top-level must be an object")
        version = raw.get("schema_version", 1)
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            # Below 1 is damage, not an old file: no migration starts there,
            # and the migration arm would latch the store read-only.
            raise StateLoadError(
                f"state.json schema_version must be an integer of at least 1 "
                f"(got {version!r})"
            )
        if version > CURRENT_STATE_SCHEMA_VERSION:
            raise StateSchemaTooNew(
                f"state.json schema_version {version} is newer than this "
                f"Perch understands ({CURRENT_STATE_SCHEMA_VERSION})"
            )
        if version < CURRENT_STATE_SCHEMA_VERSION:
            raw = migrate_state(raw, version, CURRENT_STATE_SCHEMA_VERSION)
            version = CURRENT_STATE_SCHEMA_VERSION
        windows_raw = raw.get("windows", {})
        if not isinstance(windows_raw, dict):
            raise StateLoadError("state.json 'windows' must be an object")
        windows = {k: WindowRecord.from_json(v) for k, v in windows_raw.items()}
        return cls(
            schema_version=version,
            active_profile=_optional_str(raw, "active_profile"),
            active_layout=_optional_str(raw, "active_layout"),
            windows=windows,
        )


def _typed(value: Any, kind: type, name: str) -> Any:
    """``value`` if it is a ``kind``, else a :class:`StateLoadError`.

    ``bool`` is refused where an ``int`` is wanted: JSON ``true`` would
    otherwise pass as 1.
    """
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise StateLoadError(f"malformed window record: {name} is {value!r}")
    return value


def _optional_str(raw: dict[str, Any], key: str) -> str | None:
    value = raw.get(key)
    if value is not None and not isinstance(value, str):
        raise StateLoadError(f"state.json {key!r} must be a string (got {value!r})")
    return value


class StateStore:
    """Load, mutate, and atomically persist ``state.json``.

    Usage::

        store = StateStore(state_path, debounce_seconds=5.0)
        store.load()
        store.record_window(identity, geometry, monitor, desktop)
        await store.close()    # write now and stop scheduling (shutdown)

    The reducer normally calls :meth:`mark_dirty` after a mutation; the
    store schedules a single debounced flush task that writes at most
    every ``debounce_seconds`` seconds.
    """

    DEFAULT_DEBOUNCE_SECONDS = 5.0

    def __init__(
        self,
        path: Path,
        *,
        debounce_seconds: float = DEFAULT_DEBOUNCE_SECONDS,
    ) -> None:
        self.path = path
        self.backup_path = path.with_name(path.name + ".bak")
        self.debounce_seconds = debounce_seconds
        self.state: PersistedState = PersistedState()
        self._dirty: bool = False
        self._flush_task: asyncio.Task[None] | None = None
        # One write at a time: every write goes through state.json.tmp.
        self._write_lock = asyncio.Lock()
        # Set by close(); a change after it schedules nothing.
        self._closed: bool = False
        # Latched by load() when the on-disk file is from a newer Perch or
        # cannot be migrated to this one. While set, flush() is a no-op so
        # that file is preserved.
        self._read_only: bool = False
        # False while state.json is a file that did not load: rotating it
        # would put it over the good .bak the store was loaded from.
        self._rotate: bool = True

    # ── Load ───────────────────────────────────────────────────────────────
    def load(self, *, now: datetime | None = None) -> None:
        """Read ``state.json``, falling back to ``.bak`` on parse failure.

        Then forget every window not seen within :data:`RETENTION_DAYS` of
        ``now`` (default: the current time) — docs/02 §Retention.

        A missing file is normal on first run — the store stays empty and
        the next flush creates ``state.json``.

        A file whose ``schema_version`` is newer than this build, or that no
        registered migration brings up to it, latches the store read-only:
        the state is empty, but nothing is written back, so a user who rolls
        Perch back and forward again still has their remembered geometry.
        """
        for candidate, label in (
            (self.path, "state.json"),
            (self.backup_path, "state.json.bak"),
        ):
            if not candidate.exists():
                continue
            if candidate is self.backup_path:
                self._rotate = False
            try:
                raw = json.loads(candidate.read_text(encoding="utf-8"))
                self.state = PersistedState.from_json(raw)
                log.info("loaded %s (%d windows)", label, len(self.state.windows))
                self._evict_stale(now or datetime.now(UTC))
                return
            except (StateSchemaTooNew, StateMigrationError) as exc:
                # Must precede the StateLoadError arm below — both are
                # subclasses. Returning here rather than trying .bak is
                # deliberate: any write we then made would rotate away a file
                # this build could not read.
                self._read_only = True
                log.error(
                    "%s: %s — running with empty state and writing nothing, "
                    "so the file this build cannot read is left intact",
                    label,
                    exc,
                )
                return
            except (OSError, ValueError, TypeError) as exc:
                # ValueError covers bad JSON, bad UTF-8 and StateLoadError.
                log.warning("%s failed to load: %s", label, exc)
                if candidate is self.path:
                    self._rotate = False
        log.info("state.json missing; starting with empty state")
        self.state = PersistedState()

    def _evict_stale(self, now: datetime) -> None:
        cutoff = now - timedelta(days=RETENTION_DAYS)
        stale = []
        for identity, record in self.state.windows.items():
            try:
                seen = datetime.fromisoformat(record.last_seen)
            except ValueError:
                continue  # kept: better remembered than guessed at
            if seen.tzinfo is None:
                seen = seen.replace(tzinfo=UTC)
            if seen < cutoff:
                stale.append(identity)
        for identity in stale:
            del self.state.windows[identity]
        if stale:
            log.info(
                "forgot %d window(s) not seen for %d days", len(stale), RETENTION_DAYS
            )
            self.mark_dirty()

    # ── Mutations ──────────────────────────────────────────────────────────
    def record_window(
        self,
        identity: str,
        geometry: Geometry,
        monitor: OutputName,
        desktop: DesktopIndex,
    ) -> None:
        self.state.windows[identity] = WindowRecord(
            identity=identity,
            geometry=geometry,
            monitor=monitor,
            desktop=desktop,
            last_seen=_utc_now_iso(),
        )
        self._dirty = True

    def rename_window(self, old: str, new: str) -> None:
        """Move the record under ``old`` to ``new``, unless ``new`` has one.

        Moved, not copied: a copy would bring the position back after the
        user forgot the window.
        """
        windows = self.state.windows
        if old not in windows or new in windows:
            return
        record = windows.pop(old)
        record.identity = new
        windows[new] = record
        self.mark_dirty()

    def forget_window(self, identity: str) -> None:
        if identity in self.state.windows:
            del self.state.windows[identity]
            self._dirty = True

    def get_last_seen(self, identity: str) -> WindowRecord | None:
        return self.state.windows.get(identity)

    def set_active(
        self, *, profile: str | None, layout: str | None
    ) -> None:
        if (
            self.state.active_profile == profile
            and self.state.active_layout == layout
        ):
            return
        self.state.active_profile = profile
        self.state.active_layout = layout
        self.mark_dirty()

    # ── Flush ──────────────────────────────────────────────────────────────
    def is_dirty(self) -> bool:
        """Whether the in-memory state has pending changes not yet on disk."""
        return self._dirty

    def mark_dirty(self) -> None:
        """Schedule a debounced flush. Safe to call many times; flushes once."""
        self._dirty = True
        if self._closed:
            return
        if self._flush_task is not None and not self._flush_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # No running loop — tests and synchronous callers invoke
            # :meth:`flush` directly. Nothing to schedule.
            return
        self._flush_task = loop.create_task(self._debounced_flush())

    async def _debounced_flush(self) -> None:
        await asyncio.sleep(self.debounce_seconds)
        # Shielded: cancelling this task (close() at shutdown) must not
        # abandon a write already running in its thread. close() then waits
        # for it on the write lock.
        await asyncio.shield(self._flush_and_rearm())

    async def _flush_and_rearm(self) -> None:
        try:
            await self.flush()
        except Exception:
            log.exception("state.json debounced flush failed")
        finally:
            # Clear the handle before re-arming: mark_dirty() returns early
            # while a task is live, so a mutation that landed *during* the
            # write would otherwise sit unscheduled until the next one.
            self._flush_task = None
            if self._dirty:
                self.mark_dirty()

    async def close(self) -> None:
        """Write pending changes now and schedule no more (clean shutdown).

        A debounced write still sleeping is cancelled; one already writing
        is waited for, so two writes never share ``state.json.tmp``.
        """
        self._closed = True
        task = self._flush_task
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await self.flush()

    async def flush(self) -> None:
        """Atomically write ``state.json`` if dirty.

        Implements the docs/02 §Atomic writes recipe: tmp → fsync →
        rename-old-to-.bak → rename-tmp-to-primary → fsync dir. Writes are
        serialised: a second flush waits for the one in progress.
        """
        async with self._write_lock:
            if self._read_only:
                log.debug("state.json flush suppressed: store is read-only")
                return
            if not self._dirty:
                return
            payload = json.dumps(
                self.state.to_json(), indent=2, sort_keys=True
            )
            # Cleared with the snapshot, not after the await: a record_window()
            # landing mid-write must leave the store dirty, not have its flag
            # cleared by the write that did not include it.
            self._dirty = False
            try:
                await asyncio.to_thread(self._write_atomically, payload)
            except Exception:
                self._dirty = True
                raise

    def _write_atomically(self, payload: str) -> None:
        # Owner-only folder and an O_NOFOLLOW temp file, as for config.toml
        # (docs/security-standards.md §Config and state handling).
        ensure_dir(self.path.parent)
        atomic_write(self.path, payload, rotate=self._rotate)
        self._rotate = True


def _utc_now_iso() -> str:
    """Return the current UTC time as an ISO-8601 string, second precision."""
    return datetime.now(UTC).replace(microsecond=0).isoformat()
