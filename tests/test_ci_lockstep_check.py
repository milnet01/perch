"""Tests for ``tools/ci_lockstep_check.py``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.load_script import load_script


@pytest.fixture
def lockstep(monkeypatch: pytest.MonkeyPatch) -> Any:
    return load_script("tools/ci_lockstep_check.py", monkeypatch)


def test_a_commented_out_check_is_not_a_check(
    lockstep: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = tmp_path / "local_CI.sh"
    gate.write_text(
        'run() {  # run "<label>" <command...>\n'
        '#  run "mypy ($ver)" mypy\n'
        'true  # run "eslint" npx eslint\n'
        'run "a # in a label" true\n'
        '  run "ruff ($ver)" ruff check .\n'
    )
    monkeypatch.setattr(lockstep, "GATE", gate)

    assert lockstep.local_labels(["3.12"]) == ["a # in a label", "ruff (3.12)"]


def test_an_unknown_action_is_reported(
    lockstep: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = tmp_path / "ci.yml"
    workflow.write_text(
        "jobs:\n"
        "  lint:\n"
        "    steps:\n"
        "      - uses: actions/checkout@abc\n"
        "      - uses: some/lint-action@v1\n"
        "  shared:\n"
        "    uses: org/repo/.github/workflows/check.yml@main\n"
    )
    monkeypatch.setattr(lockstep, "WORKFLOW", workflow)

    _, findings = lockstep.ci_check_steps()

    assert len(findings) == 2
    assert "some/lint-action" in findings[0]
    assert "check.yml" in findings[1]
