"""The WindowBackend base class enforces its contract (PERC-0233)."""

from __future__ import annotations

import pytest

from perch.backend import select
from perch.backend.base import WindowBackend


@pytest.fixture(autouse=True)
def _qapp(qapp: object) -> None:
    """WindowBackend is a QObject."""


def test_a_backend_missing_abstract_methods_cannot_be_created() -> None:
    class Incomplete(WindowBackend):
        pass

    with pytest.raises(TypeError, match="abstract"):
        Incomplete()  # type: ignore[abstract]


@pytest.mark.parametrize("value", [" x11 ", "X11", "x11\n"])
def test_perch_backend_is_trimmed_and_case_folded(
    value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PERCH_BACKEND", value)
    assert select().__name__ == "X11Backend"
