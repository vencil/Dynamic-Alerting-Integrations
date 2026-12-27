#!/usr/bin/env python3
"""Guard: the try-local demo feeds every metric its Grafana dashboard reads.

The dashboard is the production one, mounted as is, so it gains panels without
anyone touching try-local. A panel whose metric the demo does not push shows
"No data", which "Evidence channel" paints red on a healthy board.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DASHBOARD = REPO_ROOT / "k8s/03-monitoring/federation-revocation-dashboard.json"
SEED = REPO_ROOT / "try-local/seed/push-federation-metrics.sh"


def _metrics_read() -> set[str]:
    """From every `expr` at any depth: a collapsed row nests its panels."""
    exprs: list[str] = []

    def collect(obj: dict) -> dict:
        if isinstance(obj.get("expr"), str):
            exprs.append(obj["expr"])
        return obj

    json.loads(DASHBOARD.read_text(encoding="utf-8"), object_hook=collect)
    return {m for e in exprs for m in re.findall(r"\bfederation_\w+", e)}


def _metrics_pushed() -> set[str]:
    """Sample lines only (`name value`), not the HELP / TYPE comments."""
    return set(re.findall(r"^(federation_\w+) \S+$", SEED.read_text(encoding="utf-8"), re.M))


def test_the_demo_pushes_every_metric_the_dashboard_reads():
    read = _metrics_read()
    assert read, f"no federation_* metric found in {DASHBOARD}"
    missing = sorted(read - _metrics_pushed())
    assert not missing, f"add these to {SEED.relative_to(REPO_ROOT)}: {missing}"
