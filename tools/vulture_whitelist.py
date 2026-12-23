"""Names vulture reports as unused that are used — its calibration (PERC-0061).

Pass this file alongside the tree:
    vulture src tools scripts tools/vulture_whitelist.py --min-confidence 60
and anything it still reports is new. Every entry below was checked on
2026-09-19 and falls in one of these groups:

* WindowBackend interface members (capabilities, desktop_count, …) that the
  core calls through the base class, so vulture cannot see the call.
* D-Bus methods and signals exported to, or proxied from, the compositor:
  called by name over the bus, never from Python.
* Qt virtual overrides (rowCount, headerData, moveRows, …): Qt calls them.
* MockBackend's `_` driver API and diagnostic counters, used by the tests.
* Strong references held on purpose so Qt or asyncio cannot collect the
  object (`_menu`, `_seed_task`, `_apply_task`).
* Protocol constants kept as a complete set (EWMH / ICCCM values).
* Parameters a D-Bus signature requires and the body does not read.
* Lazy module `__getattr__` hooks.

Deliberately NOT here: config/edit.py's update_layout_entry and
reorder_layout_entries, which docs describe and the code does not call —
PERC-0051 decides which side is wrong — and x11/geometry.py's frame-extent
helpers, which may be the frame compensation X11 placement is missing.
"""
# ruff: noqa: F821, B018
_._add_output  # unused method (src/perch/backend/mock.py)
_._apply_task  # unused attribute (src/perch/ui/dialog.py)
cache_dir  # unused function (src/perch/paths.py)
can_enumerate_windows  # unused variable (src/perch/backend/types.py)
can_observe_geometry  # unused variable (src/perch/backend/types.py)
can_observe_outputs  # unused variable (src/perch/backend/types.py)
can_preplace_windows  # unused variable (src/perch/backend/types.py)
_.capabilities  # unused property (src/perch/backend/base.py)
_._change_output  # unused method (src/perch/backend/mock.py)
_._change_window  # unused method (src/perch/backend/mock.py)
_._clear_fail_state  # unused method (src/perch/backend/mock.py)
_.columnCount  # unused method (src/perch/ui/dialog.py)
_.CommandDone  # unused method (src/perch/backend/kwin/service.py)
_.commands_completed  # unused attribute (src/perch/backend/kwin/service.py)
commands_completed  # unused variable (src/perch/backend/kwin/service.py)
_.commands_dispatched  # unused attribute (src/perch/backend/kwin/service.py)
commands_dispatched  # unused variable (src/perch/backend/kwin/service.py)
_.commands_expired  # unused attribute (src/perch/backend/kwin/service.py)
commands_expired  # unused variable (src/perch/backend/kwin/service.py)
_.desktop_count  # unused method (src/perch/backend/base.py)
_._fail_state  # unused method (src/perch/backend/mock.py)
file_path  # unused variable (src/perch/backend/kwin/scripting.py)
_.fire  # unused method (src/perch/backend/kwin/hotkeys.py)
_._fire_hotkey  # unused method (src/perch/backend/mock.py)
_.foreign_calls  # unused attribute (src/perch/backend/kwin/service.py)
foreign_calls  # unused variable (src/perch/backend/kwin/service.py)
__getattr__  # unused function (src/perch/backend/hyprland/__init__.py)
_.headerData  # unused method (src/perch/ui/dialog.py)
ICCCM_NORMAL_STATE  # unused variable (src/perch/backend/x11/ewmh.py)
ICCCM_WITHDRAWN_STATE  # unused variable (src/perch/backend/x11/ewmh.py)
_.is_any  # unused method (src/perch/core/rules.py)
_._menu  # unused attribute (src/perch/ui/tray.py)
_.moveRows  # unused method (src/perch/ui/rules_model.py)
_._move_window  # unused method (src/perch/backend/mock.py)
notes  # unused variable (src/perch/backend/types.py)
_.outputs_changed  # unused attribute (src/perch/backend/kwin/service.py)
outputs_changed  # unused variable (src/perch/backend/kwin/service.py)
_.OutputsChanged  # unused method (src/perch/backend/kwin/service.py)
_.pending_replies  # unused method (src/perch/backend/kwin/service.py)
_.poll_ceiling_returns  # unused attribute (src/perch/backend/kwin/service.py)
poll_ceiling_returns  # unused variable (src/perch/backend/kwin/service.py)
_.PollCommand  # unused method (src/perch/backend/kwin/service.py)
_.poll_invalidated_returns  # unused attribute (src/perch/backend/kwin/service.py)
poll_invalidated_returns  # unused variable (src/perch/backend/kwin/service.py)
_.poll_requests  # unused attribute (src/perch/backend/kwin/service.py)
poll_requests  # unused variable (src/perch/backend/kwin/service.py)
PRESENCE_ALL  # unused variable (src/perch/backend/x11/ewmh.py)
_._remove_output  # unused method (src/perch/backend/mock.py)
request_json  # unused variable (src/perch/backend/mutter/backend.py)
_.rowCount  # unused method (src/perch/ui/dialog.py)
_.ScriptReady  # unused method (src/perch/backend/kwin/service.py)
_._seed_task  # unused attribute (src/perch/ui/dialog.py)
_._set_active_window  # unused method (src/perch/backend/mock.py)
_.set_capabilities  # unused method (src/perch/backend/mock.py)
_._set_desktop  # unused method (src/perch/backend/mock.py)
shortcuts  # unused variable (src/perch/backend/kwin/hotkeys.py)
SOURCE_APPLICATION  # unused variable (src/perch/backend/x11/ewmh.py)
SOURCE_UNSPECIFIED  # unused variable (src/perch/backend/x11/ewmh.py)
_._spawn_window  # unused method (src/perch/backend/mock.py)
_.started  # unused attribute (src/perch/backend/kwin/hotkeys.py)
started  # unused variable (src/perch/backend/kwin/hotkeys.py)
_.supportedDragActions  # unused method (src/perch/ui/rules_model.py)
_.supportedDropActions  # unused method (src/perch/ui/rules_model.py)
_.window_added  # unused attribute (src/perch/backend/kwin/service.py)
window_added  # unused variable (src/perch/backend/kwin/service.py)
_.WindowAdded  # unused method (src/perch/backend/kwin/service.py)
_.window_geometry_changed  # unused attribute (src/perch/backend/kwin/service.py)
window_geometry_changed  # unused variable (src/perch/backend/kwin/service.py)
_.WindowGeometryChanged  # unused method (src/perch/backend/kwin/service.py)
_.window_properties_changed  # unused attribute (src/perch/backend/kwin/service.py)
window_properties_changed  # unused variable (src/perch/backend/kwin/service.py)
_.WindowPropertiesChanged  # unused method (src/perch/backend/kwin/service.py)
_.window_removed  # unused attribute (src/perch/backend/kwin/service.py)
window_removed  # unused variable (src/perch/backend/kwin/service.py)
_.WindowRemoved  # unused method (src/perch/backend/kwin/service.py)
