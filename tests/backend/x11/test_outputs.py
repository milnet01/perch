"""Unit tests for :mod:`perch.backend.x11.outputs`.

The ``list_outputs`` path that actually touches a display is exercised in
``test_live_openbox.py`` under Xvfb (M4.g). The pure math here — refresh
computation and work-area intersection — is what this module tests.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from perch.backend.types import Geometry, OutputInfo
from perch.backend.x11.outputs import apply_workarea, list_outputs, refresh_mhz


def _out(
    name: str,
    geom: Geometry,
    *,
    connected: bool = True,
    primary: bool = False,
) -> OutputInfo:
    return OutputInfo(
        name=name,
        geometry=geom,
        work_area=geom,
        scale=1.0,
        refresh_mhz=60000,
        is_primary=primary,
        is_connected=connected,
    )


# ── list_outputs: which output is primary ──────────────────────────────────


class _RandrDisplay:
    """The RandR replies ``list_outputs`` reads: ``(name, crtc, connection)``."""

    def __init__(self, primary: int, outputs: list[tuple[str, int, int]]) -> None:
        self._outputs = outputs
        res = SimpleNamespace(
            config_timestamp=0, modes=[], outputs=list(range(1, len(outputs) + 1))
        )
        self._root = SimpleNamespace(
            xrandr_get_screen_resources_current=lambda: res,
            xrandr_get_output_primary=lambda: SimpleNamespace(output=primary),
        )

    def screen(self) -> Any:
        return SimpleNamespace(root=self._root)

    def xrandr_get_output_info(self, oid: int, _ts: int) -> Any:
        name, crtc, connection = self._outputs[oid - 1]
        return SimpleNamespace(name=name, crtc=crtc, connection=connection)

    def xrandr_get_crtc_info(self, crtc: int, _ts: int) -> Any:
        return SimpleNamespace(x=1920 * (crtc - 1), y=0, width=1920, height=1080, mode=0)


@pytest.mark.parametrize(
    ("primary", "expected"),
    [
        (4, "HDMI-1"),  # the server's own choice stands
        (0, "DP-2"),  # none chosen: the first screen showing a picture
        (1, "DP-2"),  # chosen, but unplugged
        (2, "DP-2"),  # chosen, but switched off
    ],
)
def test_one_lit_output_is_always_primary(primary: int, expected: str) -> None:
    display: Any = _RandrDisplay(
        primary,
        [("DP-0", 0, 1), ("DP-1", 0, 0), ("DP-2", 1, 0), ("HDMI-1", 2, 0)],
    )
    assert [o.name for o in list_outputs(display) if o.is_primary] == [expected]


# ── refresh_mhz ────────────────────────────────────────────────────────────


def test_refresh_mhz_typical_1920x1080_60hz() -> None:
    # Real numbers from a stock 1920x1080@60 CVT mode.
    got = refresh_mhz(dot_clock=148_500_000, h_total=2200, v_total=1125)
    # 148.5M / (2200*1125) = 60.0 Hz → 60000 mHz
    assert got == 60000


def test_refresh_mhz_144hz_sample() -> None:
    got = refresh_mhz(dot_clock=533_250_000, h_total=2720, v_total=1481)
    # 533.25M * 1000 / (2720 * 1481) = 132374.6 → rounds to 132375 mHz.
    # Whole-Hz truncation (132000) or flooring (132374) would fail.
    assert got == 132375


def test_refresh_mhz_zero_dotclock_returns_zero() -> None:
    # Happens for a CRTC that's off or advertising a "None" mode.
    assert refresh_mhz(dot_clock=0, h_total=2200, v_total=1125) == 0


def test_refresh_mhz_zero_total_returns_zero() -> None:
    assert refresh_mhz(dot_clock=148_500_000, h_total=0, v_total=1125) == 0


# ── apply_workarea ────────────────────────────────────────────────────────


def test_apply_workarea_intersects_each_output_with_root_workarea() -> None:
    outputs = [
        _out("DP-1", Geometry(0, 0, 2560, 1440), primary=True),
        _out("HDMI-1", Geometry(2560, 0, 1920, 1080)),
    ]
    # A panel at the top of the virtual root reserves 40 px of y.
    workarea = Geometry(0, 40, 4480, 1400)
    got = apply_workarea(outputs, workarea)

    assert got[0].work_area == Geometry(0, 40, 2560, 1400)
    # HDMI-1 is 1080 tall; intersected with y=40..1440 and its own
    # y=0..1080 leaves y=40..1080 = 1040 height.
    assert got[1].work_area == Geometry(2560, 40, 1920, 1040)


def test_apply_workarea_leaves_geometry_field_untouched() -> None:
    outputs = [_out("DP-1", Geometry(0, 0, 2560, 1440))]
    got = apply_workarea(outputs, Geometry(0, 40, 2560, 1400))
    assert got[0].geometry == Geometry(0, 0, 2560, 1440)


def test_apply_workarea_skips_disconnected_outputs() -> None:
    # A stale work area that intersecting would change, so a dropped skip
    # shows up as a different value.
    stale = Geometry(7, 7, 7, 7)
    outputs = [
        # A real size, so the zero-width skip does not also cover it.
        replace(
            _out("DP-2", Geometry(0, 0, 1920, 1080), connected=False),
            work_area=stale,
        ),
        _out("DP-1", Geometry(0, 0, 2560, 1440), primary=True),
    ]
    got = apply_workarea(outputs, Geometry(0, 40, 2560, 1400))
    assert got[0].work_area == stale
    assert got[0].is_connected is False
    assert got[1].work_area.h == 1400


# ── PERC-0047: a workarea that misses an output entirely ───────────────────
# _NET_WORKAREA is a single root-level rect. Plenty of WMs report only the
# primary monitor's area, so a second output can sit wholly outside it. The
# intersection is then empty, and a zero-size work_area makes every snap on
# that output produce a zero-size window. The output's own geometry is the
# honest fallback: no struts are known there, so none are subtracted.


def test_apply_workarea_falls_back_to_geometry_when_disjoint() -> None:
    left = OutputInfo(
        name="DP-1",
        geometry=Geometry(0, 0, 1920, 1080),
        work_area=Geometry(0, 0, 1920, 1080),
        scale=1.0,
        refresh_mhz=60000,
        is_primary=True,
        is_connected=True,
    )
    right = OutputInfo(
        name="DP-2",
        geometry=Geometry(1920, 0, 1920, 1080),
        work_area=Geometry(1920, 0, 1920, 1080),
        scale=1.0,
        refresh_mhz=60000,
        is_primary=False,
        is_connected=True,
    )
    # The WM reports a workarea covering the primary output alone.
    got = apply_workarea([left, right], Geometry(0, 28, 1920, 1052))

    by_name = {o.name: o for o in got}
    assert by_name["DP-1"].work_area == Geometry(0, 28, 1920, 1052)
    # DP-2 does not overlap the reported workarea at all.
    assert by_name["DP-2"].work_area == right.geometry
    assert by_name["DP-2"].work_area.w > 0
    assert by_name["DP-2"].work_area.h > 0
