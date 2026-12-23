"""Tests for ``tools/docs_check.py``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.load_script import load_script


@pytest.fixture
def docs_check(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    module = load_script("tools/docs_check.py", monkeypatch)
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "SCANNED", [tmp_path / "a.md"])
    monkeypatch.setattr(module, "DRIFT_ONLY", [])
    return module


def test_a_listed_file_that_is_missing_is_a_finding(
    docs_check: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    assert docs_check.main() == 1
    assert "a.md" in capsys.readouterr().out


def test_anchors_match_the_ones_github_makes(docs_check: Any, tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text(
        "# The `set_window` call\n"
        "## snake_case names\n"
        "## An _emphasised_ word\n"
        "## [Linked](x.md) title\n"
        "## Twice\n"
        "## Twice\n"
        "````\n"
        "```\n"
        "# Fenced\n"
        "````\n"
    )

    assert docs_check.anchors(tmp_path / "a.md") == {
        "the-set_window-call",
        "snake_case-names",
        "an-emphasised-word",
        "linked-title",
        "twice",
        "twice-1",
    }


def test_a_link_anchor_is_compared_as_written(docs_check: Any, tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text(
        "# Good one\n[ok](#good-one)\n[bad](#Good-One)\n[bad](#good_-one)\n"
    )
    findings: list[str] = []

    docs_check.check_links(findings)

    assert [f.split(":")[1] for f in findings] == ["3", "4"]


@pytest.mark.parametrize(
    ("line", "stale"),
    [
        ('requires-python = ">=3.10"', True),
        ("python >= 3.9", True),
        ('requires-python = ">=3.11"', True),
        ('requires-python = ">=3.12"', False),
        ("python >= 3.100", False),
    ],
)
def test_any_floor_below_3_12_is_drift(docs_check: Any, line: str, stale: bool) -> None:
    rule = next(r for r in docs_check.DRIFT_RULES if "floor" in r.name)

    assert bool(rule.pattern.search(line)) is stale
