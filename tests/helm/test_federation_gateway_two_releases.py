"""A metrics and a logs gateway fit in one namespace (#5276).

WHY: both read the one revocation list tenant-api writes, a ConfigMap mounted
from their own namespace. Object names used to be fixed, so the second release
only fitted in another namespace, where revoked tokens kept working.

WHAT IS CHECKED on the rendered charts:
* the two releases create no object of the same kind and name, neither selects
  the other's pods, and both mount the same revocation ConfigMap;
* the label other charts find the gateway by does not follow the name;
* the vector chart accepts audit rows from both Deployments;
* without the value, every object keeps its old name;
* a name vector would not accept, or one long enough to be cut in pod names,
  fails the render.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import _helm
import pytest
import yaml

_REPO = Path(__file__).resolve().parents[2]
_CHART = "helm/federation-gateway"
sys.path.insert(0, str(_REPO / "scripts" / "tools"))
import _lib_metric_sources as ms  # noqa: E402

_NAME_LABEL = "app.kubernetes.io/name"
_LOGS = [
    "--set", "fullnameOverride=federation-gateway-logs",
    "--set", "mode=victorialogs",
    "--set", "jwt.audience=tenant-federation-logs",
    "--set", "upstream.host=victorialogs.monitoring.svc.cluster.local",
    "--set", "upstream.port=9428",
]
_ALL_ON = ["--set", "serviceMonitor.enabled=true"]

pytestmark = pytest.mark.needs_helm


def _render(release: str, *args: str) -> list[dict]:
    out = _helm.render(_CHART, "-n", "monitoring", *_ALL_ON, *args,
                       release=release, cwd=_REPO, check=True).stdout
    return [d for d in yaml.safe_load_all(out) if d]


def _ids(docs: list[dict]) -> set[tuple[str, str]]:
    return {(d["kind"], d["metadata"]["name"]) for d in docs}


def _one(docs: list[dict], kind: str) -> dict:
    found = [d for d in docs if d["kind"] == kind]
    assert len(found) == 1, f"{kind}: {len(found)}"
    return found[0]


def _volume_configmaps(docs: list[dict]) -> dict[str, str]:
    volumes = _one(docs, "Deployment")["spec"]["template"]["spec"]["volumes"]
    return {v["name"]: v["configMap"]["name"] for v in volumes if "configMap" in v}


def test_two_releases_share_a_namespace_and_the_revocation_list() -> None:
    metrics, logs = _render("fed-metrics"), _render("fed-logs", *_LOGS)
    assert not _ids(metrics) & _ids(logs)

    for own, other in ((metrics, logs), (logs, metrics)):
        pod = _one(own, "Deployment")["spec"]["template"]["metadata"]["labels"]
        for doc in other:
            selector = doc.get("spec", {}).get("selector") or doc.get("spec", {}).get("podSelector")
            if not selector:
                continue
            wanted = selector.get("matchLabels", selector)
            assert not wanted.items() <= pod.items(), f"{doc['kind']} selects the other gateway"

    revoked = {_volume_configmaps(d)["revoked"] for d in (metrics, logs)}
    assert len(revoked) == 1, revoked


def test_every_mounted_configmap_is_the_releases_own() -> None:
    docs = _render("fed-logs", *_LOGS)
    mounted = _volume_configmaps(docs)
    mounted.pop("revoked")  # written by tenant-api
    assert mounted
    assert {("ConfigMap", n) for n in mounted.values()} <= _ids(docs)


def test_the_name_label_does_not_follow_the_object_name() -> None:
    docs = _render("fed-logs", *_LOGS)
    pod = _one(docs, "Deployment")["spec"]["template"]["metadata"]
    for meta in [d["metadata"] for d in docs] + [pod]:
        assert meta["labels"][_NAME_LABEL] == "federation-gateway", meta.get("name")


def test_vector_accepts_the_audit_rows_of_both() -> None:
    values = yaml.safe_load((_REPO / "helm/vector/values.yaml").read_text(encoding="utf-8"))
    prefix = values["audit"]["gatewayPodOwnerPrefix"]
    for docs in (_render("fed-metrics"), _render("fed-logs", *_LOGS)):
        replicaset = _one(docs, "Deployment")["metadata"]["name"] + "-7d9f8c6b5"
        assert replicaset.startswith(prefix), (replicaset, prefix)


def test_the_platform_alert_job_pattern_covers_every_service_name() -> None:
    """FederationAuditPipelineSilent reads the gateways' `up` by this pattern."""
    pattern = ms.CHART_JOB_PATTERNS[_CHART]
    rules = (_REPO / "rule-packs/rule-pack-platform.yaml").read_text(encoding="utf-8")
    assert f'up{{job=~"{pattern}"}}' in rules
    longest = ["--set", "fullnameOverride=federation-gateway-" + "a" * 27]
    for args in ([], _LOGS, longest):
        service = _one(_render("fed", *args), "Service")["metadata"]["name"]
        assert re.fullmatch(pattern, service), service


def test_the_default_names_are_the_old_ones() -> None:
    docs = _render("anything")
    names = {n for _, n in _ids(docs)}
    assert names == {"federation-gateway"} | {
        f"federation-gateway-{s}" for s in ("audit-metrics", "envoy", "jwks", "logrotate", "netpol")}


@pytest.mark.parametrize("name", [
    "logs-gateway",
    "federation-gateway-",
    "federation-gateway--logs",
    "federation-gateway-Logs",
    "federation-gateway-" + "a" * 28,
])
def test_an_unusable_name_fails_the_render(name: str) -> None:
    out = _helm.render(_CHART, "--set", f"fullnameOverride={name}", cwd=_REPO)
    assert out.returncode != 0
    assert "fullnameOverride must be" in out.stderr, out.stderr


def test_the_longest_name_renders() -> None:
    name = "federation-gateway-" + "a" * 27
    docs = _render("fed", "--set", f"fullnameOverride={name}")
    assert _one(docs, "Deployment")["metadata"]["name"] == name
