"""Tests for :mod:`perch.core.state_store`.

Covers load/fallback-to-bak, atomic write semantics, schema versioning,
and the synchronous mutation API. Async debounce behaviour is exercised
via the reducer integration tests.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from perch.backend.types import Geometry
from perch.core.state_store import (
    CURRENT_STATE_SCHEMA_VERSION,
    PersistedState,
    StateLoadError,
    StateStore,
)

#: A last_seen inside the retention window, so load() keeps the record.
_RECENT = datetime.now(UTC).replace(microsecond=0).isoformat()


@pytest.fixture
def state_path(tmp_path: Path) -> Path:
    return tmp_path / "state" / "state.json"


# ── Load ────────────────────────────────────────────────────────────────────
def test_load_missing_file_yields_empty_state(state_path: Path) -> None:
    store = StateStore(state_path)
    store.load()
    assert store.state.windows == {}
    assert store.state.active_profile is None


def test_load_valid_state(state_path: Path) -> None:
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "active_profile": "Docked",
                "active_layout": None,
                "windows": {
                    "app:firefox": {
                        "identity": "app:firefox",
                        "geometry": {"x": 10, "y": 20, "w": 800, "h": 600},
                        "monitor": "DP-1",
                        "desktop": 1,
                        "last_seen": _RECENT,
                    }
                },
            }
        )
    )
    store = StateStore(state_path)
    store.load()
    assert store.state.active_profile == "Docked"
    record = store.state.windows["app:firefox"]
    assert record.geometry == Geometry(10, 20, 800, 600)


def test_load_falls_back_to_bak(state_path: Path) -> None:
    state_path.parent.mkdir(parents=True)
    state_path.write_text("{not json")
    bak = state_path.with_name(state_path.name + ".bak")
    bak.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "windows": {
                    "app:konsole": {
                        "identity": "app:konsole",
                        "geometry": {"x": 0, "y": 0, "w": 400, "h": 300},
                        "monitor": "DP-1",
                        "desktop": 0,
                        "last_seen": _RECENT,
                    }
                },
            }
        )
    )
    store = StateStore(state_path)
    store.load()
    assert "app:konsole" in store.state.windows


def test_load_future_version_rejected(state_path: Path) -> None:
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps(
            {
                "schema_version": CURRENT_STATE_SCHEMA_VERSION + 1,
                "windows": {
                    "app:konsole": {
                        "identity": "app:konsole",
                        "geometry": {"x": 0, "y": 0, "w": 400, "h": 300},
                        "monitor": "DP-1",
                        "desktop": 0,
                        "last_seen": _RECENT,
                    }
                },
            }
        )
    )
    # Surfaces as a warning + empty state — we never load a future-version
    # file, so its record is absent although it is well formed.
    store = StateStore(state_path)
    store.load()
    assert store.state.windows == {}


def test_persisted_state_from_json_raises_on_non_dict() -> None:
    with pytest.raises(StateLoadError, match="top-level must be an object"):
        PersistedState.from_json([])


# ── Mutations ───────────────────────────────────────────────────────────────
def test_record_window_marks_dirty(state_path: Path) -> None:
    store = StateStore(state_path)
    store.load()
    assert not store.is_dirty()
    store.record_window(
        "app:firefox", Geometry(0, 0, 800, 600), "DP-1", 0
    )
    assert store.is_dirty()
    assert store.state.windows["app:firefox"].geometry == Geometry(0, 0, 800, 600)


def test_rename_moves_the_record(state_path: Path) -> None:
    """PERC-0246: same position and date, under the new name only."""
    store = StateStore(state_path)
    store.record_window("app:konsole", Geometry(1, 2, 300, 400), "DP-1", 0)
    old = store.get_last_seen("app:konsole")
    assert old is not None
    seen = old.last_seen
    store._dirty = False

    store.rename_window("app:konsole", "app:org.kde.konsole")

    assert list(store.state.windows) == ["app:org.kde.konsole"]
    new = store.state.windows["app:org.kde.konsole"]
    assert new.identity == "app:org.kde.konsole"
    assert (new.geometry, new.last_seen) == (Geometry(1, 2, 300, 400), seen)
    assert store.is_dirty()


def test_rename_keeps_an_existing_record(state_path: Path) -> None:
    store = StateStore(state_path)
    store.record_window("app:old", Geometry(1, 1, 100, 100), "DP-1", 0)
    store.record_window("app:new", Geometry(2, 2, 200, 200), "DP-1", 0)

    store.rename_window("app:old", "app:new")

    assert store.state.windows["app:new"].geometry == Geometry(2, 2, 200, 200)
    assert store.state.windows["app:old"].geometry == Geometry(1, 1, 100, 100)



async def test_forget_window_removes_and_marks_dirty(
    state_path: Path,
) -> None:
    store = StateStore(state_path)
    store.load()
    store.record_window("app:x", Geometry(0, 0, 1, 1), "DP-1", 0)
    await store.flush()
    assert not store.is_dirty()
    store.forget_window("app:x")
    assert "app:x" not in store.state.windows
    assert store.is_dirty()  # removal re-dirties the store


async def test_set_active_deduplicates(state_path: Path) -> None:
    store = StateStore(state_path)
    store.load()
    store.set_active(profile="A", layout=None)
    assert store.is_dirty()
    await store.flush()
    assert not store.is_dirty()
    store.set_active(profile="A", layout=None)  # same values — no-op
    assert not store.is_dirty()


# ── Atomic flush ────────────────────────────────────────────────────────────
async def test_flush_writes_atomically(
    state_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    replaced: list[tuple[str, str]] = []
    real_replace = os.replace

    def _recording_replace(src: str | Path, dst: str | Path) -> None:
        replaced.append((Path(src).name, Path(dst).name))
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", _recording_replace)
    store = StateStore(state_path)
    store.load()
    store.record_window(
        "app:firefox", Geometry(0, 0, 800, 600), "DP-1", 0
    )
    await store.flush()

    # Written to a sibling and renamed into place, never written in place.
    assert replaced == [(state_path.name + ".tmp", state_path.name)]
    assert not state_path.with_name(state_path.name + ".tmp").exists()
    raw = json.loads(state_path.read_text())
    assert raw["windows"]["app:firefox"]["geometry"]["w"] == 800


async def test_flush_noop_when_clean(state_path: Path) -> None:
    store = StateStore(state_path)
    store.load()
    await store.flush()
    # A no-op flush must not create a file.
    assert not state_path.exists()


async def test_flush_rotates_old_to_bak(state_path: Path) -> None:
    store = StateStore(state_path)
    store.load()
    store.record_window(
        "app:a", Geometry(0, 0, 100, 100), "DP-1", 0
    )
    await store.flush()

    store.record_window(
        "app:a", Geometry(10, 20, 100, 100), "DP-1", 0
    )
    await store.flush()

    assert state_path.exists()
    bak = state_path.with_name(state_path.name + ".bak")
    # The backup is the previous document, not a copy of the new one.
    assert json.loads(bak.read_text())["windows"]["app:a"]["geometry"]["x"] == 0
    assert json.loads(state_path.read_text())["windows"]["app:a"]["geometry"]["x"] == 10


# ── Regression: a newer-schema file must survive, not just be refused ───────
@pytest.mark.asyncio
async def test_future_version_file_is_not_overwritten(state_path: Path) -> None:
    """A state file from a newer Perch survives a downgrade launch.

    ``test_load_future_version_rejected`` above proves we do not *load* it.
    That left the destructive half unchecked: load() fell through to an empty
    store with writes still enabled, so the first geometry event rotated the
    newer file into .bak and wrote an empty v1 document over it — and the
    flush after that overwrote .bak too. docs/02-state-format.md §Versioning
    and migration says such a file is refused, and refusing has to mean
    leaving it intact.
    """
    state_path.parent.mkdir(parents=True)
    original = json.dumps(
        {"schema_version": CURRENT_STATE_SCHEMA_VERSION + 1, "windows": {}}
    )
    state_path.write_text(original)

    store = StateStore(state_path)
    store.load()
    store.record_window("app:firefox", Geometry(0, 0, 800, 600), "DP-1", 0)
    await store.flush()

    assert state_path.read_text() == original
    assert not state_path.with_name(state_path.name + ".bak").exists()


def test_malformed_record_falls_back_to_bak(state_path: Path) -> None:
    """A structurally broken record reaches the .bak fallback.

    from_json raised KeyError/TypeError, which load() did not catch, so the
    documented fallback never ran and the exception escaped startup.
    """
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps({"schema_version": 1, "windows": {"app:x": {"identity": "app:x"}}})
    )
    state_path.with_name(state_path.name + ".bak").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "windows": {
                    "app:konsole": {
                        "identity": "app:konsole",
                        "geometry": {"x": 0, "y": 0, "w": 400, "h": 300},
                        "monitor": "DP-1",
                        "desktop": 0,
                        "last_seen": _RECENT,
                    }
                },
            }
        )
    )
    store = StateStore(state_path)
    store.load()
    assert "app:konsole" in store.state.windows


# ── Migration registry (docs/02 §Versioning and migration) ────────────────
def test_state_older_than_this_build_needs_a_registered_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unmigratable document leaves the store empty AND read-only.

    Falling through to ``.bak`` would only meet the same missing step, and
    rotating a file this build cannot read would destroy it.
    """
    monkeypatch.setattr(
        "perch.core.state_store.CURRENT_STATE_SCHEMA_VERSION", 2
    )
    path = tmp_path / "state.json"
    original = json.dumps({"schema_version": 1, "windows": {}})
    path.write_text(original, encoding="utf-8")

    store = StateStore(path)
    store.load()

    assert store.state.windows == {}
    store.record_window(
        "app:firefox", Geometry(0, 0, 10, 10), "DP-1", 0
    )
    import asyncio

    asyncio.run(store.flush())
    assert path.read_text(encoding="utf-8") == original


def test_a_registered_migration_is_applied_and_stamps_the_new_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from perch.core import state_store as mod

    monkeypatch.setattr(mod, "CURRENT_STATE_SCHEMA_VERSION", 2)
    monkeypatch.setattr(
        mod, "STATE_MIGRATIONS", {1: lambda raw: {**raw, "windows": {}}}
    )
    path = tmp_path / "state.json"
    path.write_text(
        json.dumps({"schema_version": 1, "windows": {"junk": 1}}),
        encoding="utf-8",
    )

    store = StateStore(path)
    store.load()

    assert store.state.schema_version == 2
    assert store.state.windows == {}


# ── Retention (PERC-0067, docs/02 §Retention) ─────────────────────────────
def _write_windows(path: Path, last_seen: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "windows": {
                    ident: {
                        "identity": ident,
                        "geometry": {"x": 0, "y": 0, "w": 400, "h": 300},
                        "monitor": "DP-1",
                        "desktop": 0,
                        "last_seen": seen,
                    }
                    for ident, seen in last_seen.items()
                },
            }
        )
    )


def test_load_forgets_apps_not_seen_for_90_days(state_path: Path) -> None:
    now = datetime(2026, 9, 19, 12, 0, tzinfo=UTC)
    _write_windows(
        state_path,
        {
            "app:old": (now - timedelta(days=91)).isoformat(),
            "app:edge": (now - timedelta(days=89)).isoformat(),
            "app:garbled": "not a date",
        },
    )
    store = StateStore(state_path)
    store.load(now=now)
    assert set(store.state.windows) == {"app:edge", "app:garbled"}
    assert store.is_dirty()


def test_load_with_nothing_expired_stays_clean(state_path: Path) -> None:
    now = datetime(2026, 9, 19, tzinfo=UTC)
    _write_windows(state_path, {"app:fresh": now.isoformat()})
    store = StateStore(state_path)
    store.load(now=now)
    assert set(store.state.windows) == {"app:fresh"}
    assert not store.is_dirty()


# ── PERC-0153: the temp file and the state folder ──────────────────────────
async def test_flush_does_not_follow_a_link_planted_at_the_temp_name(
    state_path: Path, tmp_path: Path
) -> None:
    """docs/security-standards.md §Config and state handling: the temp name
    is predictable, so a symlink planted there must not redirect the write."""
    victim = tmp_path / "victim.txt"
    victim.write_text("untouched")
    state_path.parent.mkdir(parents=True)
    state_path.with_name(state_path.name + ".tmp").symlink_to(victim)
    store = StateStore(state_path)
    store.load()
    store.record_window("app:a", Geometry(0, 0, 100, 100), "DP-1", 0)

    with pytest.raises(OSError):
        await store.flush()

    assert victim.read_text() == "untouched"


async def test_flush_creates_the_state_folder_owner_only(state_path: Path) -> None:
    store = StateStore(state_path)
    store.load()
    store.record_window("app:a", Geometry(0, 0, 100, 100), "DP-1", 0)
    await store.flush()

    assert state_path.parent.stat().st_mode & 0o777 == 0o700
    assert state_path.stat().st_mode & 0o777 == 0o600


# ── PERC-0132: one write at a time ─────────────────────────────────────────
async def test_two_flushes_never_write_at_once(
    state_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Quitting while the debounced write is on disk ran a second write over
    the same state.json.tmp, which could leave no state.json and a bad .bak."""
    import asyncio
    import threading
    import time

    active = 0
    peak = 0
    entered = threading.Event()
    guard = threading.Lock()
    real_fsync = os.fsync

    def _slow_fsync(fd: int) -> None:
        nonlocal active, peak
        with guard:
            active += 1
            peak = max(peak, active)
        entered.set()
        time.sleep(0.1)
        try:
            real_fsync(fd)
        finally:
            with guard:
                active -= 1

    monkeypatch.setattr(os, "fsync", _slow_fsync)
    store = StateStore(state_path, debounce_seconds=0.0)
    store.load()
    store.record_window("app:a", Geometry(0, 0, 100, 100), "DP-1", 0)
    store.mark_dirty()
    await asyncio.to_thread(entered.wait, 2.0)
    # A change lands while the first write is in its thread.
    store.record_window("app:a", Geometry(5, 5, 100, 100), "DP-1", 0)

    await store.flush()

    assert peak == 1
    raw = json.loads(state_path.read_text())
    assert raw["windows"]["app:a"]["geometry"]["x"] == 5


async def test_close_cancels_the_pending_write_and_writes_now(
    state_path: Path,
) -> None:
    store = StateStore(state_path, debounce_seconds=60.0)
    store.load()
    store.record_window("app:a", Geometry(0, 0, 100, 100), "DP-1", 0)
    store.mark_dirty()
    task = store._flush_task

    await store.close()

    assert task is not None and task.done()
    assert "app:a" in json.loads(state_path.read_text())["windows"]


async def test_a_change_after_close_schedules_no_write(state_path: Path) -> None:
    store = StateStore(state_path, debounce_seconds=0.0)
    store.load()
    await store.close()
    store.record_window("app:a", Geometry(0, 0, 100, 100), "DP-1", 0)
    store.mark_dirty()
    assert store._flush_task is None


# ── PERC-0133: a damaged file falls back to the backup in every case ───────
def _good_doc(x: int = 7) -> dict[str, object]:
    return {
        "schema_version": 1,
        "windows": {
            "app:a": {
                "identity": "app:a",
                "geometry": {"x": x, "y": 0, "w": 400, "h": 300},
                "monitor": "DP-1",
                "desktop": 0,
                "last_seen": _RECENT,
            }
        },
    }


def _bak(path: Path) -> Path:
    return path.with_name(path.name + ".bak")


def _record(**changes: object) -> dict[str, object]:
    doc = _good_doc()
    record = doc["windows"]["app:a"]  # type: ignore[index]
    record.update(changes)
    return doc


@pytest.mark.parametrize(
    "primary",
    [
        pytest.param(b"\xff\xfe not utf-8", id="not-utf8"),
        pytest.param(json.dumps(_record(last_seen=5)).encode(), id="last-seen-int"),
        pytest.param(
            json.dumps(_record(geometry={"x": "7", "y": 0, "w": 1, "h": 1})).encode(),
            id="geometry-str",
        ),
        pytest.param(
            json.dumps(_record(geometry={"x": True, "y": 0, "w": 1, "h": 1})).encode(),
            id="geometry-bool",
        ),
        pytest.param(json.dumps(_record(monitor=3)).encode(), id="monitor-int"),
        pytest.param(json.dumps(_record(desktop="0")).encode(), id="desktop-str"),
        pytest.param(json.dumps(_record(identity=None)).encode(), id="identity-null"),
        pytest.param(
            json.dumps({**_good_doc(), "active_layout": 3}).encode(), id="layout-int"
        ),
        pytest.param(
            json.dumps({**_good_doc(), "schema_version": 0}).encode(), id="version-0"
        ),
        pytest.param(
            json.dumps({**_good_doc(), "schema_version": -1}).encode(), id="version-neg"
        ),
    ],
)
def test_a_damaged_primary_falls_back_to_the_backup(
    state_path: Path, primary: bytes
) -> None:
    state_path.parent.mkdir(parents=True)
    state_path.write_bytes(primary)
    _bak(state_path).write_text(json.dumps(_good_doc(x=42)))
    store = StateStore(state_path)

    store.load()

    assert store.state.windows["app:a"].geometry.x == 42
    assert not store._read_only


async def test_a_flush_after_falling_back_keeps_the_good_backup(
    state_path: Path,
) -> None:
    state_path.parent.mkdir(parents=True)
    state_path.write_text("{ not json")
    _bak(state_path).write_text(json.dumps(_good_doc(x=42)))
    store = StateStore(state_path)
    store.load()
    store.record_window("app:b", Geometry(1, 1, 10, 10), "DP-1", 0)

    await store.flush()

    assert json.loads(_bak(state_path).read_text())["windows"]["app:a"]["geometry"]["x"] == 42
    assert "app:b" in json.loads(state_path.read_text())["windows"]
    # Once a good primary is on disk, the next write rotates as usual.
    store.record_window("app:c", Geometry(1, 1, 10, 10), "DP-1", 0)
    await store.flush()
    assert "app:b" in json.loads(_bak(state_path).read_text())["windows"]


# ── PERC-0134: forgetting old windows schedules a write ────────────────────
async def test_eviction_at_load_schedules_a_write(state_path: Path) -> None:
    now = datetime.now(UTC)
    _write_windows(state_path, {"app:old": (now - timedelta(days=91)).isoformat()})
    store = StateStore(state_path, debounce_seconds=0.0)
    store.load(now=now)
    # Wait for the write itself: is_dirty() clears before the write lands.
    assert store._flush_task is not None
    await store._flush_task

    assert json.loads(state_path.read_text())["windows"] == {}
