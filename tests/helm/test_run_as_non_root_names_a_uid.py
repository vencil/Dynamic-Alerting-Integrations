"""A container that must not run as root says which uid it runs as.

kubelet checks `runAsNonRoot` against a NUMBER. When the pod sets no
`runAsUser` and the image's Dockerfile says `USER nonroot`, it cannot tell
whether that name is root and the container stays in
CreateContainerConfigError. `helm install` succeeds and every render looks
right, so only a pod on a real node shows it: helm/federation-reconciler
shipped that way.

Every chart is rendered with each of its `ci/*.yaml` values files (the shapes
that turn everything on), or with its defaults when it has none.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

import _helm

_REPO = Path(__file__).resolve().parents[2]
_HELM = _REPO / "helm"


def _shapes() -> list[tuple[str, str | None]]:
    out: list[tuple[str, str | None]] = []
    for chart in sorted(p.parent for p in _HELM.glob("*/Chart.yaml")):
        files = sorted(chart.glob("ci/*.yaml"))
        out += [(chart.name, f.name) for f in files] or [(chart.name, None)]
    return out


#: Charts that install configuration objects only.
NO_WORKLOAD = {"rule-packs"}


def _pod_specs(rendered: str):
    """(object, pod spec) of every workload in the render."""
    for doc in yaml.safe_load_all(rendered):
        if not isinstance(doc, dict):
            continue
        spec = doc.get("spec") or {}
        if doc.get("kind") == "CronJob":
            spec = spec["jobTemplate"]["spec"]
        pod = spec if doc.get("kind") == "Pod" else (spec.get("template") or {}).get("spec")
        if pod and "containers" in pod:
            yield f"{doc['kind']}/{doc['metadata']['name']}", pod


def _unnumbered(pod: dict) -> list[str]:
    """Containers held to runAsNonRoot with no non-zero numeric uid."""
    base = pod.get("securityContext") or {}
    bad = []
    for c in (pod.get("initContainers") or []) + pod["containers"]:
        ctx = {**base, **(c.get("securityContext") or {})}
        uid = ctx.get("runAsUser")
        if ctx.get("runAsNonRoot") and not (isinstance(uid, int) and uid > 0):
            bad.append(c["name"])
    return bad


def test_every_chart_is_covered() -> None:
    names = {name for name, _ in _shapes()}
    assert {"federation-reconciler", "tenant-api", "federation-gateway"} <= names


@pytest.mark.needs_helm
@pytest.mark.parametrize("chart, values", _shapes())
def test_run_as_non_root_comes_with_a_numeric_uid(chart: str, values: str | None) -> None:
    path = _HELM / chart
    res = _helm.render(path, *(["-f", str(path / "ci" / values)] if values else []))
    assert res.returncode == 0, res.stderr
    pods = list(_pod_specs(res.stdout))
    assert bool(pods) != (chart in NO_WORKLOAD), f"{chart} renders {len(pods)} workloads"
    bad = {obj: names for obj, pod in pods if (names := _unnumbered(pod))}
    assert not bad, (
        f"{chart} ({values or 'defaults'}): runAsNonRoot without a numeric "
        f"runAsUser: {bad}. Set runAsUser to the image's uid.")
