"""Replicas are spread over nodes counting only the current revision's Pods (#4869).

A soft podAntiAffinity on the app label also counts the Pods a rolling update
is about to remove. Once both replicas share a node (every node outage ends
that way), each later update moves the pair together: measured on a two-worker
kind cluster, three rollouts in a row ended with both Pods on one node.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from _render_baseline import baseline_args
import _helm

_HELM = Path(__file__).resolve().parents[2] / "helm"

pytestmark = pytest.mark.needs_helm


@pytest.mark.parametrize("chart", ["threshold-exporter", "federation-proxy", "federation-gateway"])
def test_spread_counts_only_this_revision(chart: str) -> None:
    res = _helm.render(_HELM / chart, *baseline_args(_HELM / chart), timeout=60)
    assert res.returncode == 0, res.stderr
    (dep,) = [d for d in yaml.safe_load_all(res.stdout) if d and d["kind"] == "Deployment"]
    template = dep["spec"]["template"]
    spec = template["spec"]
    assert "podAntiAffinity" not in (spec.get("affinity") or {}), "it counts the outgoing Pods too"
    (spread,) = spec["topologySpreadConstraints"]
    assert spread["topologyKey"] == "kubernetes.io/hostname"
    assert spread["matchLabelKeys"] == ["pod-template-hash"]
    # A soft preference: a one-node cluster still runs every replica.
    assert spread["whenUnsatisfiable"] == "ScheduleAnyway"
    selected = spread["labelSelector"]["matchLabels"]
    assert selected and selected.items() <= template["metadata"]["labels"].items()
