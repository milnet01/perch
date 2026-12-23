"""Tests for ``tools/version_lockstep_check.py``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.load_script import load_script


def test_a_stale_second_version_on_a_line_is_found(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = load_script("tools/version_lockstep_check.py", monkeypatch)
    recipe = tmp_path / "bump.json"
    recipe.write_text(
        json.dumps(
            {
                "version_source": "version",
                "version_pattern": "(.+)",
                "files": [{"path": "pkg", "replace": "v{NEW} tag={NEW}"}],
            }
        )
    )
    (tmp_path / "version").write_text("2.0.0\n")
    (tmp_path / "pkg").write_text("v2.0.0 tag=2.0.0\nv2.0.0 tag=1.9.0\n")
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "RECIPE", recipe)

    assert module.main() == 1
    assert "1.9.0 still present" in capsys.readouterr().out
