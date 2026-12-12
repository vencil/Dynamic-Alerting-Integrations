"""test_threshold_exporter_configmaps_list.py — ADR-042: the chart mounts the assembler's list

`thresholdConfig.configMaps` is the list `da-guard confd-split` writes as
values.yaml, and the only source of the conf.d tree: every reader of it (the
exporter's Deployment and the config-validation CronJob) mounts each listed
ConfigMap through ONE projected volume, each source required; the chart
renders no ConfigMap of its own and no `checksum/config` annotation (the
names carry the content hash); the decode emptyDir's sizeLimit follows the
list's length. Empty, the render fails and names the steps; the values that
used to render a ConfigMap of the chart's own are refused by the schema.

Render checks need helm and carry their own fail-closed guard, like the other
helm-gated files here.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from _helm_gate import helm_required

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CHART = _REPO_ROOT / "helm" / "threshold-exporter"
_NAMES = ["threshold-config-3f9a1c2b7d", "threshold-config-8e04d6a1f2",
          "threshold-config-01ab23cd45"]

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


def _render(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["helm", "template", "t", str(_CHART), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120,
    )


def _list_args(names=_NAMES) -> list[str]:
    return ["--set", "thresholdConfig.configMaps={" + ",".join(names) + "}"]


def _docs(*args: str) -> list[dict]:
    proc = _render(*args)
    assert proc.returncode == 0, proc.stderr
    return [d for d in yaml.safe_load_all(proc.stdout) if d]


def _one(docs: list[dict], kind: str) -> dict:
    found = [d for d in docs if d["kind"] == kind]
    assert len(found) == 1, [d["kind"] for d in docs]
    return found[0]


def _pod(docs: list[dict], kind: str) -> dict:
    obj = _one(docs, kind)
    if kind == "CronJob":
        return obj["spec"]["jobTemplate"]["spec"]["template"]
    return obj["spec"]["template"]


def _volumes(docs: list[dict], kind: str) -> dict:
    return {v["name"]: v for v in _pod(docs, kind)["spec"]["volumes"]}


def _with_cronjob(*args: str) -> list[str]:
    return [*args, "--set", "configValidation.enabled=true"]


# ── the list is mounted ─────────────────────────────────────────────────────

@_needs_helm
@pytest.mark.parametrize("mode", ["configmap", "operator"])
@pytest.mark.parametrize("kind", ["Deployment", "CronJob"])
def test_every_reader_mounts_the_list_as_one_projected_volume(mode, kind):
    docs = _docs(*_with_cronjob(*_list_args(), "--set", f"rules.mode={mode}"))
    config = _volumes(docs, kind)["config"]
    assert set(config) == {"name", "projected"}, config
    # In the order the assembler wrote them; no source may be optional: a
    # missing ConfigMap must keep the pod from starting.
    assert config["projected"]["sources"] == [
        {"configMap": {"name": n}} for n in _NAMES]


@_needs_helm
def test_the_list_renders_no_configmap_of_the_charts_own():
    docs = _docs(*_list_args())
    assert not [d for d in docs if d["kind"] == "ConfigMap"]


@_needs_helm
def test_no_checksum_annotation():
    """The names carry the hash: a new list is a new pod template already."""
    annotations = _pod(_docs(*_list_args()), "Deployment")["metadata"]["annotations"]
    assert not [k for k in annotations if k.startswith("checksum/")], annotations


@_needs_helm
@pytest.mark.parametrize("n, limit", [(1, "16Mi"), (3, "16Mi"), (15, "16Mi"),
                                      (16, "17Mi"), (40, "41Mi")])
def test_the_decode_size_limit_follows_the_list_above_a_floor(n, limit):
    """One Mi per ConfigMap plus one, never under the single-ConfigMap 16Mi: a
    small tree's files can all land in one ConfigMap, a block each."""
    names = [f"threshold-config-{i:010x}" for i in range(n)]
    vols = _volumes(_docs(*_list_args(names)), "Deployment")
    assert vols["config-decoded"]["emptyDir"]["sizeLimit"] == limit


@_needs_helm
def test_path_encoded_off_still_mounts_the_list_without_a_decode_dir():
    vols = _volumes(_docs(*_list_args(), "--set", "thresholdConfig.pathEncoded=false"),
                    "Deployment")
    assert "config-decoded" not in vols
    assert [s["configMap"]["name"] for s in vols["config"]["projected"]["sources"]] == _NAMES


# ── end to end: the list da-guard confd-split writes ────────────────────────


@_needs_helm
class TestTheChartMountsTheAssemblersList:
    """The values.yaml `da-guard confd-split` writes, passed to the chart
    with `-f`, mounts exactly the shards its configmaps.yaml defines: the two
    halves of the deploy step agree because one run wrote both. (The decode
    volume's size is the parametrized sizing test above: a real tree of a
    few hundred tenants is under 16 shards, where the formula is flat.)"""

    def _rendered(self, tmp_path, da_guard_binary):
        tree = tmp_path / "conf.d"
        tree.mkdir()
        for i in range(300):
            (tree / f"t-{i:04d}.yaml").write_text(
                f"tenants:\n  t-{i:04d}:\n    mysql_connections: 50\n", encoding="utf-8")
        out = tmp_path / "split"
        r = subprocess.run([da_guard_binary, "confd-split", "--config-dir", str(tree),
                            "--out-dir", str(out)],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=300)
        assert r.returncode == 0, r.stdout + r.stderr
        defined = [d["metadata"]["name"] for d in yaml.safe_load_all(
            (out / "configmaps.yaml").read_text(encoding="utf-8")) if d]
        listed = yaml.safe_load((out / "values.yaml").read_text(
            encoding="utf-8"))["thresholdConfig"]["configMaps"]
        return defined, listed, _docs(*_with_cronjob("-f", str(out / "values.yaml")))

    @staticmethod
    def _config_sources(pod_spec) -> list[str]:
        (vol,) = [v for v in pod_spec["volumes"] if v["name"] == "config"]
        return [s["configMap"]["name"] for s in vol["projected"]["sources"]]

    def test_every_reader_mounts_exactly_the_shards_the_manifest_defines(
            self, tmp_path, da_guard_binary):
        defined, listed, rendered = self._rendered(tmp_path, da_guard_binary)
        assert len(defined) > 1 and listed == defined
        assert self._config_sources(_pod(rendered, "Deployment")["spec"]) == defined
        assert self._config_sources(_pod(rendered, "CronJob")["spec"]) == defined
        assert not [d for d in rendered if d["kind"] == "ConfigMap"], (
            "the chart rendered a ConfigMap of its own beside the shards")


# ── what the list refuses ───────────────────────────────────────────────────
# Each refusal is checked twice: by the schema (the normal install), and with
# --skip-schema-validation, where only the template guard stands.

_REFUSED = [
    pytest.param([], "thresholdConfig.configMaps is empty", id="default-values"),
    pytest.param(["--set", "thresholdConfig.configMaps=null"],
                 "thresholdConfig.configMaps is empty", id="null"),
    pytest.param(["--set", "thresholdConfig.configMaps=threshold-config-aa"],
                 "must be a LIST", id="not-a-list"),
    pytest.param(["--set", "thresholdConfig.configMaps={a,a}"],
                 "lists a ConfigMap twice", id="repeated"),
    pytest.param(["--set", "thresholdConfig.configMaps[0]="],
                 "non-empty ConfigMap name", id="empty-entry"),
    pytest.param(["--set", "thresholdConfig.configMaps[0]=1"],
                 "non-empty ConfigMap name", id="number-entry"),
    pytest.param(["--set", "shardOwner.enabled=false"],
                 "thresholdConfig.configMaps is empty", id="empty-without-shard-owner"),
]


@_needs_helm
@pytest.mark.parametrize("args, why", _REFUSED)
def test_the_template_guard_refuses(args, why):
    proc = _render("--skip-schema-validation", *_with_cronjob(*args))
    assert proc.returncode != 0, proc.stdout[:400]
    assert why in proc.stderr, proc.stderr


@_needs_helm
@pytest.mark.parametrize("args, why", _REFUSED)
def test_the_normal_install_refuses(args, why):
    """The schema refuses first where it can; the template guard otherwise.
    Either way the refusal names the list, so an unrelated render failure
    does not pass for this one."""
    proc = _render(*_with_cronjob(*args))
    assert proc.returncode != 0, proc.stdout[:400]
    assert "at '/thresholdConfig/configMaps" in proc.stderr or why in proc.stderr, proc.stderr


@_needs_helm
def test_the_empty_list_refusal_names_the_steps():
    """The first thing an upgrade from a values-held config meets: it says
    what to run and where the move is described, not only what is wrong."""
    proc = _render()
    assert proc.returncode != 0
    for needle in ("da-guard confd-split", "configmaps.yaml", "-f DIR/values.yaml"):
        assert needle in proc.stderr, (needle, proc.stderr)
    # The section it names is a heading of the guide it names.
    import re
    m = re.search(r"(docs/[\w./-]+\.md), section '([^']+)'", proc.stderr)
    assert m, proc.stderr
    guide = (_REPO_ROOT / m.group(1)).read_text(encoding="utf-8")
    assert re.search(rf"^#+ {re.escape(m.group(2))}\s*$", guide, re.M), (
        f"{m.group(1)} has no heading {m.group(2)!r}")


# The values that rendered the chart's own ConfigMap before ADR-042 are gone
# from values.yaml and the schema: an upgrade that still sets one is refused
# by name instead of rendering an exporter whose tree silently lacks it.
_REMOVED_KEYS = ["defaults", "optional_overrides", "dimensions", "max_metrics_per_tenant",
                 "state_filters", "tenants", "existingConfigMap"]


@_needs_helm
@pytest.mark.parametrize("key", _REMOVED_KEYS)
def test_a_removed_key_is_refused_by_name(key):
    proc = _render(*_list_args(), "--set", f"thresholdConfig.{key}.x=1")
    assert proc.returncode != 0, proc.stdout[:400]
    assert "at '/thresholdConfig'" in proc.stderr and f"'{key}'" in proc.stderr, proc.stderr


def test_the_removed_keys_are_gone_from_values_and_schema():
    import json
    values = yaml.safe_load((_CHART / "values.yaml").read_text(encoding="utf-8"))
    schema = json.loads((_CHART / "values.schema.json").read_text(encoding="utf-8"))
    tc_schema = schema["properties"]["thresholdConfig"]
    assert tc_schema["additionalProperties"] is False
    for key in _REMOVED_KEYS:
        assert key not in values["thresholdConfig"], key
        assert key not in tc_schema["properties"], key
