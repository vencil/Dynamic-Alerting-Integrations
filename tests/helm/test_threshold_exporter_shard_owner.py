"""test_threshold_exporter_shard_owner.py — ADR-207: shards are owned by ReplicaSets

The chart mounts `thresholdConfig.configMaps` (ADR-207); an init container (`shard-owner`) adds
the pod's ReplicaSet to the ownerReferences of every listed shard; the
garbage collector then removes a shard once no retained ReplicaSet owns it.

Held here:
  - render: the init container, its ServiceAccount and Role exist only with
    `shardOwner.enabled` (the default); the Role patches and deletes only the
    listed shards (delete: OwnerReferencesPermissionEnforcement) and reads
    ReplicaSets, nothing else; only the init container holds
    an API token; its env carries the list and the Deployment's own name;
  - files/shard-owner.sh against a kubectl stub: one server-side apply per
    shard under a field manager named for the ReplicaSet, and exit 0 on every
    failure (a missed owner costs a later rollback to that ReplicaSet, never the
    running exporter).

The garbage collector itself (owners accumulate, the last owner's deletion
collects) is Kubernetes behaviour and is not re-run here; the measurement
against kube-controller-manager is in the commit that added this file.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
import _helm

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CHART = _REPO_ROOT / "helm" / "threshold-exporter"
_SCRIPT = _CHART / "files" / "shard-owner.sh"
_NAMES = ["threshold-config-3f9a1c2b7d", "threshold-config-8e04d6a1f2"]

_needs_helm = pytest.mark.needs_helm
_SH = shutil.which("sh")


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
    """The init container's STATUS_FILE is the file the exporter's
    -shard-owner-status names, on one emptyDir: writable in the init
    container, read-only in the exporter."""
    spec = _pod_spec(_docs(*_SHARDS))
    init = _init(_docs(*_SHARDS))
    (exporter,) = [c for c in spec["containers"] if c["name"] == "threshold-exporter"]
    status = _env(init)["STATUS_FILE"]["value"]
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
def test_the_init_container_is_given_the_list_and_the_deployment():
    docs = _docs(*_SHARDS)
    env = _env(_init(docs))
    assert env["SHARDS"]["value"].split() == _NAMES
    (dep,) = _of(docs, "Deployment")
    # The script names the ReplicaSet <DEPLOYMENT>-<pod-template-hash>.
    assert env["DEPLOYMENT"]["value"] == dep["metadata"]["name"]
    assert env["POD_TEMPLATE_HASH"]["valueFrom"]["fieldRef"]["fieldPath"] == (
        "metadata.labels['pod-template-hash']")


@_needs_helm
def test_the_init_container_runs_the_shipped_script():
    c = _init(_docs(*_SHARDS))
    assert c["command"] == ["/bin/sh", "-c"]
    assert c["args"][0].strip() == _SCRIPT.read_text(encoding="utf-8").strip()


@_needs_helm
def test_the_image_is_pulled_by_digest_unless_the_digest_is_cleared():
    """The digest wins over the tag, so another tag needs its own digest or
    an empty one; the schema has to accept the empty one."""
    values = yaml.safe_load((_CHART / "values.yaml").read_text(encoding="utf-8"))
    img = values["shardOwner"]["image"]
    assert _init(_docs(*_SHARDS))["image"] == (
        f"{img['repository']}:{img['tag']}@{img['digest']}")
    assert _init(_docs(*_SHARDS, "--set", "shardOwner.image.tag=1.36.4",
                       "--set", "shardOwner.image.digest="))["image"] == (
        f"{img['repository']}:1.36.4")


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


# ── the script, against a kubectl stub ──────────────────────────────────────

_STUB = """#!/bin/sh
echo "$*" >> "$LOG"
# Every call must bound its wait: a blocked API server must not stall pod start.
[ -n "$BOUNDED" ] || { echo unbounded >&2; exit 3; }
# As the real one does in a pod: with this flag it does not look for the service
# account, and asks localhost:8080.
for a in "$@"; do case "$a" in --request-timeout*)
  echo "The connection to the server localhost:8080 was refused" >&2; exit 1 ;; esac; done
case "$1" in
  get) [ -n "$GET_UID" ] && { printf '%s' "$GET_UID"; exit 0; }; echo nf >&2; exit 1 ;;
  apply) body=$(cat); echo "$body" >> "$LOG"
         case "$body" in *"$FAIL_ON"*) [ -n "$FAIL_ON" ] && exit 1 ;; esac
         # FLAKY: the first apply fails, every later one passes.
         [ -n "$FLAKY" ] && [ ! -e "$FLAKY" ] && { : > "$FLAKY"; exit 1; }
         exit 0 ;;
esac
exit 2
"""

_TIMEOUT_STUB = """#!/bin/sh
[ "$1" = 10 ] || exit 3
shift
[ -z "$TIMES_OUT" ] || exit "$TIMES_OUT"
BOUNDED=1 exec "$@"
"""


def _run_script(tmp_path: Path, *, hash_: str, uid: str, fail_on: str = "", flaky: bool = False,
                times_out: str = ""):
    assert _SH, "no sh on PATH"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, text in (("kubectl", _STUB), ("timeout", _TIMEOUT_STUB)):
        (bin_dir / name).write_text(text, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    log = tmp_path / "log"
    log.write_text("", encoding="utf-8")
    env = {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "LOG": str(log),
           "GET_UID": uid, "FAIL_ON": fail_on, "DEPLOYMENT": "threshold-exporter",
           "POD_TEMPLATE_HASH": hash_, "SHARDS": " ".join(_NAMES),
           "STATUS_FILE": str(tmp_path / "unowned"), "RETRY_DELAY": "0", "TIMES_OUT": times_out,
           "FLAKY": str(tmp_path / "flaked") if flaky else ""}
    proc = subprocess.run([_SH, str(_SCRIPT)], env=env, capture_output=True,
                          encoding="utf-8",
                          text=True, timeout=60)
    status = tmp_path / "unowned"
    proc.status = status.read_text(encoding="utf-8") if status.exists() else None
    return proc, log.read_text(encoding="utf-8").splitlines()


@pytest.mark.skipif(os.name == "nt", reason="POSIX sh script")
def test_each_shard_gets_the_replicaset_as_owner(tmp_path):
    proc, log = _run_script(tmp_path, hash_="5d7db765dd", uid="u-1")
    assert proc.returncode == 0, proc.stderr
    assert log[0] == "get replicaset threshold-exporter-5d7db765dd -o jsonpath={.metadata.uid}"
    applies = [i for i, line in enumerate(log) if line.startswith("apply ")]
    assert len(applies) == len(_NAMES)
    for i, name in zip(applies, _NAMES):
        assert log[i] == "apply --server-side --field-manager=da-shard-owner-u-1 -f -"
        body = json.loads(log[i + 1])
        assert body["metadata"] == {"name": name, "ownerReferences": [{
            "apiVersion": "apps/v1", "kind": "ReplicaSet",
            "name": "threshold-exporter-5d7db765dd", "uid": "u-1"}]}
        # Only metadata: the shard is immutable, its data is the deploy step's.
        assert set(body) == {"apiVersion", "kind", "metadata"}
    assert "owns every listed shard" in proc.stdout
    assert proc.status == "0 threshold-exporter-5d7db765dd\n"


@pytest.mark.skipif(os.name == "nt", reason="POSIX sh script")
@pytest.mark.parametrize("hash_, uid", [("", "u-1"), ("5d7db765dd", "")])
def test_no_replicaset_means_no_apply_and_a_running_pod(tmp_path, hash_, uid):
    proc, log = _run_script(tmp_path, hash_=hash_, uid=uid)
    assert proc.returncode == 0
    assert not [line for line in log if line.startswith("apply ")], log
    assert "cannot read ReplicaSet" in proc.stderr
    assert "a rollback to it may find one missing" in proc.stderr
    # No ReplicaSet: it owns none of them.
    assert proc.status == f"{len(_NAMES)} threshold-exporter-{hash_}\n"


@pytest.mark.skipif(os.name == "nt", reason="POSIX sh script")
@pytest.mark.parametrize("rc", ["143", "124"])
def test_a_call_cut_off_by_the_time_limit_says_so(tmp_path, rc):
    """kubectl prints nothing when it is stopped, and this log is where the alert
    sends its reader for the cause."""
    proc, _ = _run_script(tmp_path, hash_="5d7db765dd", uid="u-1", times_out=rc)
    assert proc.returncode == 0
    assert "kubectl get got no answer from the API server in 10s" in proc.stderr


@pytest.mark.skipif(os.name == "nt", reason="POSIX sh script")
def test_a_failed_apply_is_named_and_the_rest_still_applied(tmp_path):
    proc, log = _run_script(tmp_path, hash_="5d7db765dd", uid="u-1",
                            fail_on=_NAMES[0])
    assert proc.returncode == 0
    # The failing one tried three times, the rest once.
    assert len([line for line in log if line.startswith("apply ")]) == len(_NAMES) + 2
    assert f"could not add owner threshold-exporter-5d7db765dd to: {_NAMES[0]}" in proc.stderr
    assert _NAMES[1] not in proc.stderr
    assert proc.status == "1 threshold-exporter-5d7db765dd\n"


@pytest.mark.skipif(os.name == "nt", reason="POSIX sh script")
def test_a_failure_the_retry_absorbs_leaves_every_shard_owned(tmp_path):
    proc, log = _run_script(tmp_path, hash_="5d7db765dd", uid="u-1", flaky=True)
    assert proc.returncode == 0, proc.stderr
    assert len([line for line in log if line.startswith("apply ")]) == len(_NAMES) + 1
    assert "owns every listed shard" in proc.stdout and not proc.stderr
    assert proc.status == "0 threshold-exporter-5d7db765dd\n"


@pytest.mark.skipif(os.name == "nt", reason="POSIX sh script")
def test_after_one_call_fails_every_try_the_rest_are_tried_once(tmp_path):
    """A failure that outlasts the retries is not transient: the shards after
    it are tried once, so a refused Role does not hold pod start for three
    tries of every shard."""
    proc, log = _run_script(tmp_path, hash_="5d7db765dd", uid="u-1", fail_on='"name":"threshold-config')
    assert proc.returncode == 0
    assert len([line for line in log if line.startswith("apply ")]) == 3 + (len(_NAMES) - 1)
    assert proc.status == f"{len(_NAMES)} threshold-exporter-5d7db765dd\n"
