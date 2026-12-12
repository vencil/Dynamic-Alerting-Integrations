"""test_log_projection_reader.py — ADR-042: the generator reads conf.d through the exporter's index

The log-projection generator (helm/vector) cannot list ConfigMaps by label,
and RBAC `resourceNames` cannot follow names that change with every content
hash. So the exporter chart, which renders the shard names, also renders:

- a fixed-name index ConfigMap whose one key holds the JSON array of names, in
  the order the Deployment mounts them;
- a Role with `get` on exactly the index and those names;
- a RoleBinding whose subject is the generator's ServiceAccount, cross-namespace.

Two charts, one contract. Each side is pinned against the other here, not
against a copy of the other's literals: the RoleBinding subject must be the
ServiceAccount the vector chart runs the generator as, the index name must be
the one the generator is told to read, the key must be the Go reader's
`ConfdIndexKey`, and the Role and the index must name exactly what the
exporter's Deployment mounts.

Render checks need helm and carry their own fail-closed guard.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from _helm_gate import helm_required
from _render_baseline import EXPORTER_BASELINE_CONFIGMAPS, baseline_args

_REPO_ROOT = Path(__file__).resolve().parents[2]
_EXPORTER = _REPO_ROOT / "helm" / "threshold-exporter"
_VECTOR = _REPO_ROOT / "helm" / "vector"
_VECTOR_BASELINE = _REPO_ROOT / "tests" / "helm" / "victorialogs_render_baseline.yaml"
_GO_READER = _REPO_ROOT / "components" / "tenant-api" / "cmd" / "server" / "logproj_cmd.go"
_NAMES = ["threshold-config-3f9a1c2b7d", "threshold-config-8e04d6a1f2"]
_VECTOR_NS = "logging"

_HAS_HELM = shutil.which("helm") is not None
_needs_helm = pytest.mark.skipif(not _HAS_HELM, reason="helm CLI not on PATH")
_REQUIRE_HELM = helm_required()


def test_helm_present_when_required() -> None:
    """Fail-closed guard against silent disarmament."""
    if _REQUIRE_HELM:
        assert _HAS_HELM, (
            f"{_REQUIRE_HELM}: but no `helm` on PATH — every render assertion "
            "in this file would have skipped silently"
        )


def _run(chart: Path, ns: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["helm", "template", "t", str(chart), *baseline_args(chart), "-n", ns, *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120,
    )


def _docs(chart: Path, ns: str, *args: str) -> list[dict]:
    proc = _run(chart, ns, *args)
    assert proc.returncode == 0, proc.stderr
    return [d for d in yaml.safe_load_all(proc.stdout) if d]


# The exporter chart has other Roles (in shard mode, the shard owner's).
_READER_ROLE = "threshold-exporter-log-projection-reader"


def _one(docs: list[dict], kind: str, name: str | None = None) -> dict:
    hits = [d for d in docs if d.get("kind") == kind
            and (name is None or d["metadata"]["name"] == name)]
    assert len(hits) == 1, f"want one {kind} {name or ''}, got {len(hits)}"
    return hits[0]


def _vector_docs() -> list[dict]:
    return _docs(_VECTOR, _VECTOR_NS, "-f", str(_VECTOR_BASELINE),
                 "--set", "logProjection.enabled=true",
                 "--set", "logProjection.state.namespace=tenant-api",
                 "--set", "logProjection.confd.namespace=monitoring",
                 "--set", "logProjection.generator.image.tag=v9.9.9")


def _generator(vector: list[dict]) -> tuple[str, dict[str, str]]:
    """The generator's ServiceAccount name and its --flag=value args."""
    deps = [d for d in vector if d.get("kind") == "Deployment"
            and any("--confd-index" in a for c in d["spec"]["template"]["spec"]["containers"]
                    for a in c.get("args", []))]
    assert len(deps) == 1, f"want one generator Deployment, got {len(deps)}"
    spec = deps[0]["spec"]["template"]["spec"]
    args = {}
    for a in spec["containers"][0]["args"]:
        k, _, v = a.partition("=")
        args[k] = v
    return spec["serviceAccountName"], args


def _exporter_docs(*args: str) -> list[dict]:
    return _docs(_EXPORTER, "monitoring",
                 "--set", "logProjectionReader.enabled=true",
                 "--set", f"logProjectionReader.namespace={_VECTOR_NS}", *args)


def _mounted(docs: list[dict]) -> list[str]:
    """The ConfigMap names the exporter Deployment's `config` volume mounts, in order."""
    dep = _one(docs, "Deployment")
    vol = next(v for v in dep["spec"]["template"]["spec"]["volumes"] if v["name"] == "config")
    if "projected" in vol:
        return [s["configMap"]["name"] for s in vol["projected"]["sources"]]
    return [vol["configMap"]["name"]]


def _go_index_key() -> str:
    m = re.search(r'^const ConfdIndexKey = "([^"]+)"$', _GO_READER.read_text(encoding="utf-8"), re.M)
    assert m, f"no `const ConfdIndexKey = \"...\"` in {_GO_READER}"
    return m.group(1)


def _vector_defaults() -> dict:
    return yaml.safe_load((_VECTOR / "values.yaml").read_text(encoding="utf-8"))


def _exporter_defaults() -> dict:
    return yaml.safe_load((_EXPORTER / "values.yaml").read_text(encoding="utf-8"))


def test_default_names_agree_across_the_two_charts() -> None:
    """Both charts default to the same index name, and the exporter binds the
    ServiceAccount the vector chart names its generator — no `--set` needed."""
    lpr = _exporter_defaults()["logProjectionReader"]
    lp = _vector_defaults()["logProjection"]
    assert lpr["enabled"] is False, "the reader is opt-in: it grants a cross-namespace read"
    assert lpr["indexName"] == lp["confd"]["indexName"]


@_needs_helm
def test_binding_subject_is_the_generator_service_account() -> None:
    sa, _ = _generator(_vector_docs())
    rb = _one(_exporter_docs(), "RoleBinding", "threshold-exporter-log-projection-reader")
    assert rb["subjects"] == [{"kind": "ServiceAccount", "name": sa, "namespace": _VECTOR_NS}]
    assert rb["roleRef"]["name"] == _one(_exporter_docs(), "Role", _READER_ROLE)["metadata"]["name"]


@_needs_helm
def test_index_is_what_the_generator_reads() -> None:
    _, args = _generator(_vector_docs())
    docs = _exporter_docs()
    index = _one(docs, "ConfigMap", args["--confd-index"])
    assert list(index["data"]) == [_go_index_key()]
    assert index["metadata"]["namespace"] == args["--confd-namespace"]


@_needs_helm
@pytest.mark.parametrize("extra", [
    pytest.param([], id="baseline-list"),
    pytest.param(["--set", "thresholdConfig.configMaps={" + ",".join(_NAMES) + "}"], id="shards"),
])
def test_index_and_role_name_exactly_what_is_mounted(extra: list[str]) -> None:
    docs = _exporter_docs(*extra)
    mounted = _mounted(docs)
    name = _exporter_defaults()["logProjectionReader"]["indexName"]
    listed = json.loads(_one(docs, "ConfigMap", name)["data"][_go_index_key()])
    assert listed == mounted, "the index must list the mounted ConfigMaps in mount order"
    (rule,) = _one(docs, "Role", _READER_ROLE)["rules"]
    assert rule["verbs"] == ["get"]
    assert rule["resources"] == ["configmaps"]
    assert rule["resourceNames"] == [name, *mounted]


@_needs_helm
def test_disabled_renders_nothing() -> None:
    docs = _docs(_EXPORTER, "monitoring")
    assert not [d for d in docs if d["metadata"].get("labels", {}).get(
        "app.kubernetes.io/component") == "log-projection-reader"]


@_needs_helm
@pytest.mark.parametrize("args, needle", [
    pytest.param(["--set", "logProjectionReader.enabled=true"], "logProjectionReader.namespace",
                 id="no-namespace"),
    pytest.param(["--set", "logProjectionReader.enabled=true",
                  "--set", f"logProjectionReader.namespace={_VECTOR_NS}",
                  "--set", f"logProjectionReader.indexName={EXPORTER_BASELINE_CONFIGMAPS[0]}"],
                 EXPORTER_BASELINE_CONFIGMAPS[0], id="index-shadows-a-mounted-name"),
])
def test_refuses_a_reader_it_cannot_render_correctly(args: list[str], needle: str) -> None:
    proc = _run(_EXPORTER, "monitoring", *args)
    assert proc.returncode != 0
    assert needle in proc.stderr, proc.stderr
