"""The timing table in docs/integration/notification-routing.md states the same
bounds and suggested values the route generator applies."""
from __future__ import annotations

import os
import re
import sys

import pytest

_REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path.insert(0, os.path.join(_REPO, "scripts", "tools"))
from _lib_constants import GUARDRAILS, PLATFORM_DEFAULTS  # noqa: E402


@pytest.mark.parametrize("page", ["notification-routing.md", "notification-routing.en.md"])
def test_the_timing_table_matches_the_generator(page):
    with open(os.path.join(_REPO, "docs", "integration", page), encoding="utf-8") as f:
        text = f.read()
    rows = dict(re.findall(r"^\| `(group_wait|group_interval|repeat_interval)` \|[^|]*\| ([^|]*\|[^|]*) \|$",
                           text, re.M))
    want = {k: f"{PLATFORM_DEFAULTS[k]} | {bounds}" for k, (_lo, _hi, bounds) in GUARDRAILS.items()}
    assert rows == want
