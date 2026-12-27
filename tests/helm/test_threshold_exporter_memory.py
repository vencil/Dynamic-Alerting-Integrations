"""threshold-exporter chart: GOMEMLIMIT follows resources.limits.memory.

A limit raised without the ceiling slows a large tree down, and a missing
ceiling lets a pod grow into an OOM kill, so the chart derives one from the
other. Pins the share, the ways to override it, and that a limit the chart
cannot read leaves the variable out instead of failing the install.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from _render_baseline import baseline_args
import _helm

_CHART = Path(__file__).resolve().parents[2] / "helm/threshold-exporter"

pytestmark = pytest.mark.needs_helm


def _gomemlimit(*args: str) -> list[str]:
    res = _helm.render(_CHART, *baseline_args(_CHART), *args, timeout=60)
    assert res.returncode == 0, res.stderr
    (dep,) = [d for d in yaml.safe_load_all(res.stdout) if d and d["kind"] == "Deployment"]
    env = dep["spec"]["template"]["spec"]["containers"][0].get("env") or []
    return [e["value"] for e in env if e["name"] == "GOMEMLIMIT"]


@pytest.mark.parametrize("args,want", [
    ((), ["192MiB"]),
    (("--set", "resources.limits.memory=2Gi"), ["1536MiB"]),
    (("--set", "resources.limits.memory=1G"), ["715MiB"]),
    (("--set", "resources.limits.memory=268435456"), ["192MiB"]),
    (("--set", "exporter.goMemLimit=100MiB"), ["100MiB"]),
    (("--set", "exporter.goMemLimit=off"), ["off"]),
    (("--set", "extraEnv[0].name=GOMEMLIMIT", "--set", "extraEnv[0].value=90MiB"), ["90MiB"]),
    (("--set", "exporter.goMemLimit=100MiB", "--set", "extraEnv[0].name=GOMEMLIMIT",
      "--set", "extraEnv[0].value=90MiB"), ["90MiB"]),
    (("--set", "resources.limits.memory=1.5Gi"), []),
    (("--set", "resources.limits=null"), []),
], ids=["default", "raised", "decimal", "bytes", "given", "off", "extra-env",
        "given-and-extra-env", "fractional", "no-limit"])
def test_gomemlimit_follows_the_memory_limit(args, want):
    assert _gomemlimit(*args) == want
