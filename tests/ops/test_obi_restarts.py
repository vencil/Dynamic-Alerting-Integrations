"""tests/obi-e2e/restarts.py can see a pod OBI does not measure."""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "obi-e2e"))
import restarts  # noqa: E402


@pytest.mark.parametrize("before, after, missing, step", [
    (0, 3, [], 60),       # a new pod, counted
    (9, 12, [], 60),      # a restarted container, counted on
    (9, 2, [], 60),       # the same, counted from 0 again
    (0, 0, ["pod"], 60),  # never appeared
    (9, 9, ["pod"], 60),  # only the old process's requests
    (9, 0, ["pod"], 60),  # the old series expired, no new one
    (0, 3, ["pod"], restarts.LIMIT + 1),  # counted, but too late
])
def test_a_pod_without_new_counts_is_missing(monkeypatch, before, after, missing, step):
    class Node:
        def pods(self):
            return {"pod": "10.0.0.1"}

        def request(self, addresses):
            pass

        def counted(self):
            return Counter({"pod": after})

    clock = iter(range(0, 100 * step, step))
    monkeypatch.setattr(restarts.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(restarts.time, "sleep", lambda _: None)
    assert restarts.measured(Node(), Counter({"pod": before}))[1] == missing
