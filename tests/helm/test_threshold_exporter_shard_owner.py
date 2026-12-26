"""test_threshold_exporter_shard_owner.py — ADR-207: shards are owned by ReplicaSets

The chart mounts `thresholdConfig.configMaps` (ADR-207); an init container (`shard-owner`) adds
the pod's ReplicaSet to the ownerReferences of every listed shard; the
garbage collector then removes a shard once no retained ReplicaSet owns it.

Held here:
  - render: the init container, its ServiceAccount and Role exist only with
    `shardOwner.enabled` (the default); the Role patches and deletes only the
    listed shards (delete: OwnerReferencesPermissionEnforcement) and reads
    ReplicaSets, nothing else; only the init container holds
    an API token; it runs the exporter's image with -own-shards.
The API calls themselves: components/threshold-exporter/app/shard_owner_test.go.

The garbage collector itself (owners accumulate, the last owner's deletion
collects) is Kubernetes behaviour and is not re-run here; the measurement
against kube-controller-manager is in the commit that added this file.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml
import _helm

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CHART = _REPO_ROOT / "helm" / "threshold-exporter"
_NAMES = ["threshold-config-3f9a1c2b7d", "threshold-config-8e04d6a1f2"]

_needs_helm = pytest.mark.needs_helm


def _docs(*args: str) -> list[dict]:
    proc = _helm.render(_CHART, *args)
    assert proc.returncode == 0, proc.stderr
    return [d for d in yaml.safe_load_all(proc.stdout) if d]


_SHARDS = ["--set", "thresholdConfig.configMaps={" + ",".join(_NAMES) + "}"]


def _of(docs: list[dict], kind: str) -> list[dict]:
    return [d for d in docs if d["kind"] == kind]


def _pod_spec(docs: list[dict]) -> dict:
    (dep,) = _of(docs, "Deployment")
    return dep["spec"]["template"]["spec"]


def _init(docs: list[dict]) -> dict:
    (c,) = [c for c in _pod_spec(docs).get("initContainers", [])
            if c["name"] == "shard-owner"]
    return c


def _env(container: dict) -> dict:
    return {e["name"]: e for e in container.get("env", [])}


# ── render ──────────────────────────────────────────────────────────────────

@_needs_helm
def test_nothing_is_rendered_when_disabled():
    docs = _docs(*_SHARDS, "--set", "shardOwner.enabled=false")
    for kind, name in (("ServiceAccount", "threshold-exporter"),
                       ("Role", "threshold-exporter-shard-owner"),
                       ("RoleBinding", "threshold-exporter-shard-owner")):
        assert not [d for d in _of(docs, kind)
                    if d["metadata"]["name"] == name], kind
    spec = _pod_spec(docs)
    assert "shard-owner" not in [c["name"] for c in spec.get("initContainers", [])]
    assert "serviceAccountName" not in spec
    vols = [v["name"] for v in spec["volumes"]]
    assert not [v for v in vols if v.startswith("shard-owner")], vols
    (exporter,) = [c for c in spec["containers"] if c["name"] == "threshold-exporter"]
    assert "-shard-owner-status" not in exporter["args"]


@_needs_helm
def test_the_exporter_reads_the_status_file_the_init_container_writes():
    """Both containers' -shard-owner-status name one file, on one emptyDir: writable in the init
    container, read-only in the exporter."""
    spec = _pod_spec(_docs(*_SHARDS))
    init = _init(_docs(*_SHARDS))
    (exporter,) = [c for c in spec["containers"] if c["name"] == "threshold-exporter"]
    status = init["args"][init["args"].index("-shard-owner-status") + 1]
    args = exporter["args"]
    assert args[args.index("-shard-owner-status") + 1] == status
    (vol,) = [v for v in spec["volumes"] if v["name"] == "shard-owner-status"]
    assert "emptyDir" in vol
    for c, ro in ((init, False), (exporter, True)):
        (m,) = [m for m in c["volumeMounts"] if m["name"] == "shard-owner-status"]
        assert status.startswith(m["mountPath"].rstrip("/") + "/")
        assert bool(m.get("readOnly")) is ro, c["name"]


@_needs_helm
def test_the_role_writes_only_the_listed_shards():
    docs = _docs(*_SHARDS)
    (role,) = [r for r in _of(docs, "Role")
               if r["metadata"]["name"] == "threshold-exporter-shard-owner"]
    assert role["rules"] == [
        {"apiGroups": ["apps"], "resources": ["replicasets"], "verbs": ["get"]},
        {"apiGroups": [""], "resources": ["configmaps"],
         "verbs": ["patch", "delete"],
         "resourceNames": _NAMES},
    ]
    (rb,) = [r for r in _of(docs, "RoleBinding")
             if r["metadata"]["name"] == "threshold-exporter-shard-owner"]
    (sa,) = _of(docs, "ServiceAccount")
    assert rb["roleRef"]["name"] == role["metadata"]["name"]
    assert rb["subjects"] == [{"kind": "ServiceAccount",
                               "name": sa["metadata"]["name"],
                               "namespace": sa["metadata"]["namespace"]}]
    assert _pod_spec(docs)["serviceAccountName"] == sa["metadata"]["name"]


@_needs_helm
def test_only_the_init_container_holds_a_token():
    docs = _docs(*_SHARDS)
    spec = _pod_spec(docs)
    (sa,) = _of(docs, "ServiceAccount")
    assert sa.get("automountServiceAccountToken") is False
    assert spec["automountServiceAccountToken"] is False
    (token,) = [v for v in spec["volumes"] if v["name"] == "shard-owner-token"]
    assert any("serviceAccountToken" in s for s in token["projected"]["sources"])
    for c in [*spec.get("initContainers", []), *spec["containers"]]:
        mounts = [m["name"] for m in c.get("volumeMounts", [])]
        assert ("shard-owner-token" in mounts) == (c["name"] == "shard-owner"), (
            c["name"], mounts)


@_needs_helm
def test_the_init_container_is_the_exporter_given_the_list_and_its_replicaset():
    """The exporter's own image and entrypoint: no second image to pin. The
    ReplicaSet is <Deployment name>-<pod-template-hash>."""
    docs = _docs(*_SHARDS)
    init = _init(docs)
    (dep,) = _of(docs, "Deployment")
    (exporter,) = [c for c in _pod_spec(docs)["containers"] if c["name"] == "threshold-exporter"]
    assert (init["image"], init["imagePullPolicy"]) == (exporter["image"], exporter["imagePullPolicy"])
    assert "command" not in init
    assert init["args"] == ["-own-shards", " ".join(_NAMES),
                            "-own-shards-as", dep["metadata"]["name"] + "-$(POD_TEMPLATE_HASH)",
                            "-shard-owner-status", "/var/run/shard-owner/unowned"]
    assert _env(init)["POD_TEMPLATE_HASH"]["valueFrom"]["fieldRef"]["fieldPath"] == (
        "metadata.labels['pod-template-hash']")


@_needs_helm
def test_the_init_container_is_restricted():
    sc = _init(_docs(*_SHARDS))["securityContext"]
    assert sc["allowPrivilegeEscalation"] is False
    assert sc["readOnlyRootFilesystem"] is True
    assert sc["capabilities"] == {"drop": ["ALL"]}


def _egress(docs: list[dict]) -> list[dict]:
    (np,) = [d for d in _of(docs, "NetworkPolicy")
             if d["metadata"]["name"] == "threshold-exporter-egress"]
    return np["spec"]["egress"]


_API_RULE = {"ports": [{"protocol": "TCP", "port": 443},
                       {"protocol": "TCP", "port": 6443}]}


@_needs_helm
def test_the_egress_policy_lets_the_init_container_reach_the_api_server():
    """Without it the chart's own DNS-only egress policy makes every owner
    write time out, and the feature does nothing."""
    assert _API_RULE in _egress(_docs(*_SHARDS))
    narrowed = _egress(_docs(*_SHARDS, "--set",
                             "shardOwner.apiServerEgress.cidrs={10.0.0.1/32}"))
    assert {**_API_RULE, "to": [{"ipBlock": {"cidr": "10.0.0.1/32"}}]} in narrowed


@_needs_helm
def test_no_api_server_egress_without_the_init_container():
    assert len(_egress(_docs(*_SHARDS, "--set", "shardOwner.enabled=false"))) == 1   # DNS only
