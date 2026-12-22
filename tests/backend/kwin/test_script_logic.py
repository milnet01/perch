"""The bundled KWin script's own logic, run in Node against a fake KWin.

``js/harness.mjs`` fakes the parts of KWin's scripting API that
``main.js`` uses (QTimer on a manual clock, ``workspace``, windows,
``callDBus``), so timing and ordering can be tested without a compositor.
What the fake cannot show — that real KWin behaves as faked — is the live
suite's job (``test_live_kwin.py``). Skipped where ``node`` is missing.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

_HARNESS = Path(__file__).parent / "js" / "harness.mjs"

_SCENARIOS = [
    "targets_perchs_unique_name",
    "closed_while_waiting_for_app_id_is_not_added",
    "late_app_id_is_reported_when_it_arrives",
    "no_geometry_before_window_added",
    "no_geometry_after_window_removed",
    "empty_batch_is_ok",
    "a_failed_batch_step_fails_the_batch",
    "repolls_when_a_poll_reply_never_comes",
    "a_drag_reuses_one_timer",
    "property_bursts_are_debounced",
    "desktop_switch_sends_no_outputs_changed",
    "a_window_with_a_fixed_height_is_not_resizable",
    "a_placement_keeps_to_the_size_limits",
    "a_placement_sees_past_kwins_own_minimum",
    "an_app_is_named_by_its_app_id",
]


@pytest.mark.parametrize("scenario", _SCENARIOS)
def test_script_scenario(scenario: str) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed; main.js logic tests unavailable")
    result = subprocess.run(
        [node, str(_HARNESS), scenario],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0 and result.stdout.strip() == "ok", (
        f"{scenario}:\n{result.stdout}{result.stderr}"
    )
