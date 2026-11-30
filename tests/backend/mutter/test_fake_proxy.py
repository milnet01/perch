"""The fake Mutter proxy offers exactly the real proxy's D-Bus methods."""

from __future__ import annotations

from perch.backend.mutter.backend import _MutterProxy
from tests.backend.fakes.mutter import FakeMutterProxy, proxy_methods


def test_fake_proxy_matches_the_real_one() -> None:
    """Otherwise the compliance run could pass against a method the
    extension does not export."""
    assert proxy_methods(FakeMutterProxy) - {"new_proxy"} == proxy_methods(_MutterProxy)
