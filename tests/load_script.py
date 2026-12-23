"""Import a standalone script (``tools/``, ``scripts/``) as a module."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def load_script(relative: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Load a fresh copy, so a test may patch its module constants."""
    path = REPO_ROOT / relative
    name = f"_script_{path.stem.replace('-', '_')}"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses look their module up here while the class is being built.
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module
