"""test_batch_diagnose_reads_the_chart.py — batch-diagnose reads the volume the chart renders

`batch_diagnose` finds threshold-exporter's conf.d by reading the ConfigMaps
the exporter Deployment mounts as volume `CONFIG_VOLUME` (#4477, ADR-042
item 8), not by a fixed name or by the shards' label. That volume's name and
shape are the chart's (`threshold-exporter.configSource`), so this renders
the chart in both of its shapes — the single ConfigMap and the projected
shards — and runs the tool's own reader on the rendered Deployment: a rename
of the volume, or a new shape, fails here instead of in an operator's run.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from _helm_gate import helm_required

import batch_diagnose as bd

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CHART = _REPO_ROOT / "helm" / "threshold-exporter"
_HAS_HELM = shutil.which("helm") is not None
_needs_helm = pytest.mark.skipif(not _HAS_HELM, reason="helm CLI not on PATH")
_REQUIRE_HELM = helm_required()


def test_helm_present_when_required() -> None:
    """Fail-closed guard against silent disarmament."""
    if _REQUIRE_HELM:
        assert _HAS_HELM, (
            f"{_REQUIRE_HELM}: but no `helm` on PATH — every render assertion "
            "in this file would have skipped silently")


def _deployment(*sets: str) -> dict:
    args = ["helm", "template", "t", str(_CHART), "--show-only", "templates/deployment.yaml"]
    for s in sets:
        args += ["--set", s]
    out = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                         timeout=60, check=True).stdout
    return yaml.safe_load(out)


@_needs_helm
@pytest.mark.parametrize("sets, want", [
    ((), ["threshold-config"]),
    (("thresholdConfig.pathEncoded=false",), ["threshold-config"]),
    (("thresholdConfig.existingConfigMap=my-conf",), ["my-conf"]),
    (("thresholdConfig.configMaps={threshold-config-aaa,threshold-config-bbb}",),
     ["threshold-config-aaa", "threshold-config-bbb"]),
], ids=["single", "single-flat", "existing", "shards"])
def test_the_reader_names_what_the_chart_mounts(sets, want) -> None:
    assert bd.mounted_config_maps(_deployment(*sets)) == want
