"""Tests for ``tools/intent_dispatch_audit.py``."""

from __future__ import annotations

import ast
import textwrap
from pathlib import Path
from typing import Any

import pytest

from tests.load_script import load_script


@pytest.fixture
def audit(monkeypatch: pytest.MonkeyPatch) -> Any:
    return load_script("tools/intent_dispatch_audit.py", monkeypatch)


def _body(source: str) -> list[ast.stmt]:
    func = ast.parse("async def f():\n" + textwrap.indent(source, "    ")).body[0]
    assert isinstance(func, ast.AsyncFunctionDef)
    return func.body


@pytest.mark.parametrize(
    "source",
    [
        "pass",
        "return",
        "return None",
        "_log.info('stub')",
        "async with lock:\n    log.info('stub')",
        "try:\n    pass\nexcept* OSError:\n    log.info('stub')",
        "for x in items:\n    continue",
    ],
)
def test_an_empty_handler_is_a_stub(audit: Any, source: str) -> None:
    assert audit._audit_case_body(_body(source)) is not None


@pytest.mark.parametrize(
    "source",
    [
        "return do_it()",
        "async with client.session():\n    pass",
        "async with lock:\n    await do_it()",
        "close_event.set()",
    ],
)
def test_a_working_handler_is_not_a_stub(audit: Any, source: str) -> None:
    assert audit._audit_case_body(_body(source)) is None


def test_or_and_as_patterns_count_in_an_async_dispatcher(
    audit: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    intents = tmp_path / "intents.py"
    intents.write_text("Intent = A | B | C\n")
    app = tmp_path / "app.py"
    app.write_text(
        "async def _handle_intent(intent):\n"
        "    match intent:\n"
        "        case A() | B():\n"
        "            do_it()\n"
        "        case C() as c:\n"
        "            do_it(c)\n"
    )
    monkeypatch.setattr(audit, "INTENTS_FILE", intents)
    monkeypatch.setattr(audit, "DISPATCHER_FILE", app)

    assert audit.run() == 0, capsys.readouterr().out
