"""test_threshold_exporter_configmaps_list.py — ADR-042: the chart mounts the assembler's list

`thresholdConfig.configMaps` is the list `da-guard confd-split` writes as
values.yaml. Set, every reader of the conf.d tree (the exporter's
Deployment and the config-validation CronJob) mounts each listed ConfigMap
through ONE projected volume, each source required; the chart renders no
ConfigMap of its own and no `checksum/config` annotation (the names carry the
content hash); the decode emptyDir's sizeLimit follows the list's length.
Empty, the single-ConfigMap path is unchanged —
test_threshold_exporter_namespace_render.py holds that side.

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
def test_the_list_drops_the_checksum_annotation():
    """The names carry the hash: a new list is a new pod template already."""
    annotations = _pod(_docs(*_list_args()), "Deployment")["metadata"]["annotations"]
    assert "checksum/config" not in annotations, annotations
    # Control: without the list, the annotation is how a change restarts pods.
    annotations = _pod(_docs(), "Deployment")["metadata"]["annotations"]
    assert "checksum/config" in annotations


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
def test_without_the_list_the_decode_size_limit_stays_fixed():
    vols = _volumes(_docs(), "Deployment")
    assert vols["config-decoded"]["emptyDir"]["sizeLimit"] == "16Mi"


@_needs_helm
def test_path_encoded_off_still_mounts_the_list_without_a_decode_dir():
    vols = _volumes(_docs(*_list_args(), "--set", "thresholdConfig.pathEncoded=false"),
                    "Deployment")
    assert "config-decoded" not in vols
    assert [s["configMap"]["name"] for s in vols["config"]["projected"]["sources"]] == _NAMES


@_needs_helm
def test_an_empty_list_is_the_single_configmap_path():
    docs = _docs("--set", "thresholdConfig.configMaps=null")
    assert [d["metadata"]["name"] for d in docs if d["kind"] == "ConfigMap"] == [
        "threshold-config"]
    assert _volumes(docs, "Deployment")["config"] == {
        "name": "config", "configMap": {"name": "threshold-config"}}


# ── end to end: the list da-guard confd-split writes ────────────────────────


@_needs_helm
class TestTheChartMountsTheAssemblersList:
    """The values.yaml `da-guard confd-split` writes, passed to the chart
    with `-f`, mounts exactly the shards its configmaps.yaml defines: the two
    halves of the deploy step agree because one run wrote both."""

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

    def test_the_decode_volume_is_sized_from_the_shard_count(
            self, tmp_path, da_guard_binary):
        defined, _, rendered = self._rendered(tmp_path, da_guard_binary)
        vols = _volumes(rendered, "Deployment")
        assert vols["config-decoded"]["emptyDir"]["sizeLimit"] == \
            f"{max(len(defined) + 1, 16)}Mi"


# ── what the list refuses ───────────────────────────────────────────────────
# Each refusal is checked twice: by the schema (the normal install), and with
# --skip-schema-validation, where only the template guard stands.

_REFUSED = [
    pytest.param(["--set", "thresholdConfig.configMaps=threshold-config-aa"],
                 "must be a LIST", id="not-a-list"),
    pytest.param(["--set", "thresholdConfig.configMaps={a,a}"],
                 "lists a ConfigMap twice", id="repeated"),
    pytest.param(["--set", "thresholdConfig.configMaps[0]="],
                 "non-empty ConfigMap name", id="empty-entry"),
    pytest.param(["--set", "thresholdConfig.configMaps[0]=1"],
                 "non-empty ConfigMap name", id="number-entry"),
    pytest.param(["--set", "thresholdConfig.configMaps={a}",
                  "--set", "thresholdConfig.existingConfigMap=b"],
                 "both set", id="with-existingConfigMap"),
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
