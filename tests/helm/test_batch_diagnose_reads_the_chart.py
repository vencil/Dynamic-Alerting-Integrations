"""test_batch_diagnose_reads_the_chart.py — batch-diagnose reads the volume the chart renders

`batch_diagnose` finds threshold-exporter's conf.d by reading the ConfigMaps
the exporter Deployment mounts as volume `CONFIG_VOLUME` (#4477, ADR-042
item 8), not by a fixed name or by the shards' label. That volume's name and
shape are the chart's (`threshold-exporter.configSource`), so this renders
the chart with one shard and with several (one projected volume either way;
the reader still takes the single-ConfigMap volume of a Deployment an older
chart rendered) and runs the tool's own reader on the rendered Deployment: a rename
of the volume or of `-config-decode-dir`, or a new shape, fails here instead
of in an operator's run.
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
@pytest.mark.parametrize("sets, want, decodes", [
    (("thresholdConfig.configMaps={threshold-config-aaa}",), ["threshold-config-aaa"], True),
    (("thresholdConfig.configMaps={threshold-config-aaa}", "thresholdConfig.pathEncoded=false"),
     ["threshold-config-aaa"], False),
    (("thresholdConfig.configMaps={threshold-config-aaa,threshold-config-bbb}",),
     ["threshold-config-aaa", "threshold-config-bbb"], True),
], ids=["one-shard", "one-shard-flat", "shards"])
def test_the_reader_names_what_the_chart_mounts(sets, want, decodes) -> None:
    """The ConfigMaps, and whether the exporter decodes them: a marker on a
    mount the exporter does not decode is refused by the exporter, so the
    tool must see the same `-config-decode-dir` the chart passes."""
    doc = _deployment(*sets)
    assert bd.mounted_config_maps(doc) == want
    assert bd.decodes_mount(doc) is decodes
