"""Window matching — the field-by-field AND-predicate used by rules,
layouts, and exclusions.

Spec in ``docs/02-state-format.md`` §Match patterns and
``docs/07-rules-engine.md`` §Matching. Unspecified fields are wildcards;
``app_id`` / ``wm_class`` are globs; ``title`` is a Python ``re.search``
regex, run with a time limit (see :func:`_title_matches`); ``pid`` is
exact; ``type`` is "exact, comma-list" (any-of).
"""

from __future__ import annotations

import functools
import logging
import re
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Any

import regex

from perch.backend.types import WindowInfo, WindowType

log = logging.getLogger(__name__)

#: How long one title search may run. Titles are chosen by whatever app the
#: user runs, and a backtracking pattern would otherwise freeze the thread
#: that drives Qt and asyncio (docs/07-rules-engine.md §Matching).
TITLE_SEARCH_TIMEOUT_S = 0.05


class MatchValidationError(ValueError):
    """Raised when a raw ``match = { ... }`` block is malformed."""


@dataclass(frozen=True, slots=True)
class MatchPattern:
    app_id: str | None = None
    wm_class: str | None = None
    title: regex.Pattern[str] | None = None
    pid: int | None = None
    types: tuple[WindowType, ...] = ()
    catch_all: bool = False

    def is_empty(self) -> bool:
        """True when no field is specified.

        Used by validation: an empty match block is usually a mistake (it
        would match every window) and requires an explicit ``catch_all =
        true`` flag to be accepted. See ``docs/07-rules-engine.md``
        §Validation.
        """
        return (
            self.app_id is None
            and self.wm_class is None
            and self.title is None
            and self.pid is None
            and not self.types
        )

    def is_unscoped(self) -> bool:
        """True when no field narrows the match and ``catch_all`` is not set.

        Every parser of a match block, and the dialog's entry editor, refuse
        such a pattern: it would match every window by omission.
        """
        return self.is_empty() and not self.catch_all


def parse_match(raw: Any, prefix: str) -> MatchPattern:
    """Turn a raw TOML ``match = { ... }`` table into a :class:`MatchPattern`."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise MatchValidationError(f"{prefix} must be a table")

    known = {"app_id", "wm_class", "title", "pid", "type", "catch_all"}
    unknown = set(raw.keys()) - known
    if unknown:
        raise MatchValidationError(
            f"{prefix}: unknown keys {sorted(unknown)!r}"
        )

    app_id = opt_str(raw, "app_id", prefix, error=MatchValidationError)
    wm_class = opt_str(raw, "wm_class", prefix, error=MatchValidationError)
    title = _parse_title(raw.get("title"), prefix)
    pid = _opt_int(raw, "pid", prefix)
    types = _parse_types(raw.get("type"), prefix)
    catch_all = bool(raw.get("catch_all", False))
    if not isinstance(raw.get("catch_all", False), bool):
        raise MatchValidationError(
            f"{prefix}.catch_all must be a boolean "
            f"(got {type(raw['catch_all']).__name__})"
        )

    pattern = MatchPattern(
        app_id=app_id,
        wm_class=wm_class,
        title=title,
        pid=pid,
        types=types,
        catch_all=catch_all,
    )
    if pattern.catch_all and not pattern.is_empty():
        raise MatchValidationError(
            f"{prefix}: catch_all = true already matches every window, so the "
            "other match fields would never be consulted. Drop catch_all, or "
            "drop them."
        )
    return pattern


def match_signature(pattern: MatchPattern) -> tuple[object, ...]:
    """Hashable summary of the pattern's source shape.

    Used when comparing patterns across independent ``parse_match`` calls —
    most notably for layout override replacement, where the user expresses
    equality by writing the same match block twice and expects the
    override to replace the base entry. The compiled title patterns
    themselves compare by identity, so this signature reduces
    ``title`` to its original regex string for that comparison.
    """
    return (
        pattern.app_id,
        pattern.wm_class,
        pattern.title.pattern if pattern.title is not None else None,
        pattern.pid,
        pattern.types,
        pattern.catch_all,
    )


def match_window(pattern: MatchPattern, window: WindowInfo) -> bool:
    """Return True if ``window`` satisfies every specified field in ``pattern``."""
    if pattern.catch_all:
        return True

    if pattern.app_id is not None and not _app_id_matches(pattern.app_id, window):
        return False
    if pattern.wm_class is not None and not fnmatchcase(
        window.wm_class, pattern.wm_class
    ):
        return False
    if pattern.title is not None and not _title_matches(pattern.title, window.title):
        return False
    if pattern.pid is not None and window.pid != pattern.pid:
        return False
    return not (pattern.types and window.type not in pattern.types)


# ── helpers ────────────────────────────────────────────────────────────────
def _app_id_matches(glob: str, window: WindowInfo) -> bool:
    """True if ``glob`` matches the window's app id, or its old one: a rule
    written before Perch learned the new name must keep working."""
    return fnmatchcase(window.app_id, glob) or (
        bool(window.old_app_id) and fnmatchcase(window.old_app_id, glob)
    )


def compile_title(raw: str) -> regex.Pattern[str]:
    """Compile a title pattern into the object :func:`match_window` searches.

    The syntax is Python ``re``'s (docs/07-rules-engine.md §Matching), so
    ``re`` checks it; the search runs in the ``regex`` package, which
    has the timeout, so that module compiles it too. Inline flags such as
    ``(?i)`` travel in the string and both read them; no flag value is
    passed across, because the two modules number their flags differently.
    Shared with the UI's match editor, so a pattern the dialog accepts is
    one the loader accepts.
    """
    try:
        re.compile(raw)
        return regex.compile(raw, regex.VERSION0)
    except (re.error, regex.error) as exc:
        raise MatchValidationError(str(exc)) from exc


#: (pattern, title) pairs whose search ran out of time. A repeat answers no
#: match at once rather than spending the timeout again on every event
#: (PERC-0154). Bounded; the oldest pair is dropped first.
_TIMED_OUT: dict[tuple[str, str], None] = {}
_TIMED_OUT_MAX = 1024


@functools.lru_cache(maxsize=256)
def _warn_timed_out(pattern: str) -> None:
    # Cached, so one bad pattern logs once rather than on every window event.
    log.warning(
        "title regex %r took longer than %.0f ms and was treated as no match; "
        "it probably backtracks — simplify it",
        pattern,
        TITLE_SEARCH_TIMEOUT_S * 1000,
    )


def _title_matches(title_re: regex.Pattern[str], title: str) -> bool:
    """``title_re.search(title)``, abandoned after the timeout as a no-match."""
    key = (title_re.pattern, title)
    if key in _TIMED_OUT:
        return False
    try:
        return title_re.search(title, timeout=TITLE_SEARCH_TIMEOUT_S) is not None
    except TimeoutError:
        _warn_timed_out(title_re.pattern)
        if len(_TIMED_OUT) >= _TIMED_OUT_MAX:
            del _TIMED_OUT[next(iter(_TIMED_OUT))]
        _TIMED_OUT[key] = None
        return False


class EmptyNameError(ValueError):
    """A name field written as ``""``.

    Not a load failure (user decision, 2026-11-30): the parser skips the
    entry holding it, keeps the rest of the file, and records a warning
    naming the entry (docs/07-rules-engine.md §Validation).
    """


def skip_entry(warnings: list[str] | None, message: str) -> None:
    """Log an entry skipped for an :class:`EmptyNameError` and add the
    message to the caller's ``warnings``."""
    log.warning("config: %s", message)
    if warnings is not None:
        warnings.append(message)


def opt_str(
    raw: dict[str, Any],
    key: str,
    prefix: str,
    *,
    error: type[ValueError],
    empty_error: type[ValueError] | None = None,
) -> str | None:
    """Read an optional, non-empty string field out of a raw TOML table.

    Every parser's optional strings go through here: the caller passes its
    own error class, so one implementation serves them all and they cannot
    drift on what counts as valid. An empty string is never accepted — as a
    glob or a preset name it matches nothing the user could have meant, and
    as a name it can never fire. A name field passes ``empty_error=
    EmptyNameError`` so its parser can skip the entry instead of failing.
    """
    if key not in raw:
        return None
    value = raw[key]
    if not isinstance(value, str):
        raise error(
            f"{prefix}.{key} must be a string "
            f"(got {type(value).__name__})"
        )
    if not value:
        raise (empty_error or error)(f"{prefix}.{key} must not be empty")
    return value


def _opt_int(raw: dict[str, Any], key: str, prefix: str) -> int | None:
    if key not in raw:
        return None
    value = raw[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise MatchValidationError(
            f"{prefix}.{key} must be an integer "
            f"(got {type(value).__name__})"
        )
    return int(value)


def _parse_title(raw: Any, prefix: str) -> regex.Pattern[str] | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise MatchValidationError(
            f"{prefix}.title must be a regex string "
            f"(got {type(raw).__name__})"
        )
    if not raw:
        raise MatchValidationError(f"{prefix}.title must not be empty")
    try:
        return compile_title(raw)
    except MatchValidationError as exc:
        raise MatchValidationError(
            f"{prefix}.title is not a valid regex: {exc}"
        ) from exc


_VALID_TYPES: frozenset[str] = frozenset(t.value for t in WindowType)


def _parse_types(raw: Any, prefix: str) -> tuple[WindowType, ...]:
    """``type`` accepts a single string or a comma-joined list of types."""
    if raw is None:
        return ()
    if not isinstance(raw, str):
        raise MatchValidationError(
            f"{prefix}.type must be a string (comma-separated for multiple); "
            f"got {type(raw).__name__}"
        )
    names = [part.strip() for part in raw.split(",") if part.strip()]
    if not names:
        raise MatchValidationError(f"{prefix}.type must not be empty")
    out: list[WindowType] = []
    for name in names:
        if name not in _VALID_TYPES:
            raise MatchValidationError(
                f"{prefix}.type: {name!r} is not a known window type "
                f"(known: {sorted(_VALID_TYPES)})"
            )
        out.append(WindowType(name))
    return tuple(out)


