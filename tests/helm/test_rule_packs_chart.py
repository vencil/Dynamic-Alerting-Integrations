"""The rule-packs chart installs exactly the rules and scrape jobs the repo ships.

Every expectation is read from the source: the ConfigMaps in
k8s/03-monitoring/, what `operator-generate` builds, the reference
Prometheus' scrape jobs, pack-catalog.yaml. None is written here.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

import _helm
import _lib_consumer_read as cr
import _lib_metric_sources
import _lib_pack_catalog
import check_scrape_reachability as gate
import generate_rule_packs_chart as gen
import operator_generate

ROOT = Path(__file__).resolve().parents[2]
CHART = ROOT / "helm" / "rule-packs"
OPERATOR = ("--set", "mode=operator")
NAMESPACES = ("--set", "scrape.tenantNamespaces={shop,db-b}")
pytestmark = [pytest.mark.needs_helm, pytest.mark.usefixtures("da_read_env")]


def _render(*args: str) -> "list[dict]":
    text = _helm.render(CHART, "--namespace", "prom", *args, check=True).stdout
    return [d for d in yaml.safe_load_all(text) if d]


def _by_name(docs: "list[dict]", kind: str) -> "dict[str, dict]":
    found = {d["metadata"]["name"]: d for d in docs if d["kind"] == kind}
    assert all(d["metadata"]["namespace"] == "prom" for d in docs)
    return found


def _refused(*args: str) -> str:
    done = _helm.render(CHART, *args)
    assert done.returncode != 0, args
    return done.stderr


def _required() -> "list[str]":
    packs = _lib_pack_catalog.load_pack_catalog(
        str(ROOT / "rule-packs" / _lib_pack_catalog.CATALOG_NAME))["packs"]
    return [name for name, pack in packs.items() if pack.get("required")]


def test_the_configmaps_are_the_reference_deployments() -> None:
    want = {}
    for path in cr.CONFIGMAP_RULES.files_under(ROOT):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        want[doc["metadata"]["name"]] = doc
    got = _by_name(_render(), "ConfigMap")
    assert set(got) == set(want) and want
    for name, doc in want.items():
        assert got[name]["data"] == doc["data"], name
        assert doc["metadata"]["labels"].items() <= got[name]["metadata"]["labels"].items()


def test_the_prometheusrules_are_operator_generates() -> None:
    """Groups are compared by name: a PrometheusRule's groups have no order,
    and the chart reads them from the recording and the alert file."""
    got = _by_name(_render(*OPERATOR), "PrometheusRule")
    packs = cr.RULE_PACKS.files_under(ROOT)
    assert len(got) == len(packs) and packs
    for path, rules in zip(packs, cr.prometheus_rule_files(packs)):
        pack, data, dropped = cr.RULE_PACKS.member(path), {"groups": rules.groups}, []
        if cr.is_platform_pack(pack):
            data, dropped = operator_generate.platform_pack_for_operator(data)
        want = operator_generate.build_prometheus_rule(
            pack, data, "prom", excluded_rules=[name for name, _why in dropped])
        have = got[want["metadata"]["name"]]
        assert ({g["name"]: g for g in have["spec"]["groups"]}
                == {g["name"]: g for g in want["spec"]["groups"]}), pack
        assert len(have["spec"]["groups"]) == len(want["spec"]["groups"]), pack
        assert want["metadata"]["labels"].items() <= have["metadata"]["labels"].items()
        assert have["metadata"].get("annotations") == want["metadata"].get("annotations"), pack


def test_a_pack_can_be_left_out() -> None:
    for mode, kind in ((), "ConfigMap"), (OPERATOR, "PrometheusRule"):
        every = _by_name(_render(*mode), kind)
        fewer = _by_name(_render(*mode, "--set", "disabledPacks={oracle}"), kind)
        assert [n.rsplit("-", 1)[1] for n in set(every) - set(fewer)] == ["oracle"]


def test_a_required_or_unknown_pack_is_refused() -> None:
    assert _required()
    for pack in _required():
        assert "cannot be left out" in _refused("--set", f"disabledPacks={{{pack}}}")
    assert "no pack is named" in _refused("--set", "disabledPacks={orcale}")


def test_no_scrape_config_without_namespaces() -> None:
    assert {d["kind"] for d in _render()} == {"ConfigMap"}
    assert "prometheus-scrape-dynamic-alerting" not in _by_name(_render(), "ConfigMap")
    assert {d["kind"] for d in _render(*OPERATOR)} == {"PrometheusRule"}


def test_the_scrape_file_is_the_reference_jobs() -> None:
    text = _by_name(_render(*NAMESPACES), "ConfigMap")[
        "prometheus-scrape-dynamic-alerting"]["data"]["dynamic-alerting.yml"]
    doc = yaml.safe_load(text)
    (reference,) = yaml.safe_load_all((ROOT / gen.PROMETHEUS_CONFIGMAP).read_text(encoding="utf-8"))
    want = gen.scrape_jobs(cr.prometheus_config(reference["data"]["prometheus.yml"]))
    steps = want[0]["relabel_configs"]
    (keep,) = [s for s in steps if s.get("regex") == gen.TENANT_NAMESPACES]
    keep["regex"] = "shop|db-b"
    assert doc == {"scrape_configs": want}
    assert gate.tenant_scrape_contract(gate.parse_scrape_jobs(text), every_tenant_job=True) == []


def test_the_servicemonitor_keeps_the_tenant_contract() -> None:
    (monitor,) = _by_name(_render(*OPERATOR, *NAMESPACES), "ServiceMonitor").values()
    assert monitor["spec"]["namespaceSelector"] == {"matchNames": ["shop", "db-b"]}
    assert cr.PROMETHEUS_RULE_SELECTOR_LABELS.items() <= monitor["metadata"]["labels"].items()
    (endpoint,) = monitor["spec"]["endpoints"]
    drop = _lib_metric_sources.reserved_series_drop()
    assert endpoint["relabelings"] == [
        {"sourceLabels": ["__meta_kubernetes_namespace"], "targetLabel": "tenant"},
        {"targetLabel": "job", "replacement": _lib_metric_sources.TENANT_EXPORTER_JOB}]
    assert endpoint["metricRelabelings"] == [
        {"sourceLabels": drop["source_labels"], "action": drop["action"], "regex": drop["regex"]}]


@pytest.mark.parametrize("change", ["scrape.tenantNamespaces={db-.+}", "mode=crd", "disabledPack={oracle}"])
def test_a_value_the_chart_would_ignore_is_refused(change: str) -> None:
    assert "values don't meet the specifications" in _refused("--set", change)


def test_the_default_service_label_can_be_replaced_but_not_just_dropped() -> None:
    """Helm merges maps, so null is the way out of the default label; with
    none left the ServiceMonitor would select every Service."""
    drop = ("--set", r"scrape.serviceMonitor.matchLabels.prometheus\.io/scrape=null")
    other = ("--set", "scrape.serviceMonitor.matchLabels.team=db")
    (monitor,) = _by_name(_render(*OPERATOR, *NAMESPACES, *drop, *other), "ServiceMonitor").values()
    assert monitor["spec"]["selector"]["matchLabels"] == {"team": "db"}
    assert "values don't meet the specifications" in _refused(*OPERATOR, *NAMESPACES, *drop)


def test_the_installers_labels_do_not_replace_the_charts() -> None:
    got = _by_name(_render("--set", "labels.app=x,labels.sidecar=y"), "ConfigMap")
    for doc in got.values():
        assert doc["metadata"]["labels"]["app"] == "prometheus"
        assert doc["metadata"]["labels"]["sidecar"] == "y"


def test_the_notes_mount_every_installed_pack() -> None:
    done = subprocess.run(
        ["helm", "install", "t", str(CHART), "--dry-run=client", "--namespace", "prom",
         "--set", "disabledPacks={oracle}", *NAMESPACES],
        capture_output=True, encoding="utf-8", timeout=120, check=True)
    notes = done.stdout.partition("\nNOTES:\n")[2]
    volumes = yaml.safe_load(notes[notes.index("volumes:"):notes.index("volumeMounts:")])["volumes"]
    mounted = {s["configMap"]["name"]: s["configMap"].get("optional", False)
               for s in volumes[0]["projected"]["sources"]}
    installed = set(_by_name(_render("--set", "disabledPacks={oracle}", *NAMESPACES), "ConfigMap"))
    assert set(mounted) - {cr.CUSTOM_ALERT_RULES_CONFIGMAP[0]} | {volumes[1]["configMap"]["name"]} == installed
    # ADR-403: a required pack that is missing stops the Pod, any other does not.
    assert {n for n, optional in mounted.items() if not optional} == {
        cr.configmap_rules_object_name(p) for p in _required()}
