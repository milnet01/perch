"""Fake compositor transports for the stub backends' compliance runs.

Each module exposes ``serve(monkeypatch, tmp_path)``, an async context manager that
points one stub backend at a fake standing in for its compositor, so the
compliance suite runs against Sway, Hyprland and Mutter on any host. None of
them reaches the developer's desktop or session bus.

Every fake presents one output and one managed window, shaped like the real
compositor's replies. Commands succeed without changing that state: the
compliance tests that send commands run on the mock alone.
"""
