"""Every documented tenant-exporter scrape config keeps the contract the rule packs select on (#3720 / #3680).

The tenant rule packs read `up{job="tenant-exporters"}` per `tenant`. Before
#3720 the BYO doc taught `job_name: "tenant-db-exporters"` and the Operator
doc a ServiceMonitor whose job is the Service name, so a customer following
either got `TenantExporterAbsent` firing for every healthy tenant: the
anti-join's right side was empty. The lab config scraped the Service VIP with
`instance` overwritten to the namespace (#3680), so two targets merged into
one series and a healthy one masked a dead one.

One predicate decides both: `check_scrape_reachability.tenant_scrape_contract`
judges the repo's raw config (in the scrape gate) and, here, every scrape
config snippet in the integration docs. The Operator ServiceMonitor is not a
prometheus.yml, so it is held to the same three facts directly: it writes
`tenant`, sets `job` to the one name, and leaves `instance` alone.
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
_SCRIPT = REPO / "scripts" / "tools" / "lint" / "check_scrape_reachability.py"
_spec = importlib.util.spec_from_file_location("check_scrape_reachability", _SCRIPT)
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)
sys.path.insert(0, str(REPO / "scripts" / "tools"))
import _lib_metric_sources  # noqa: E402

pytestmark = pytest.mark.usefixtures("da_read_env")

JOB = _lib_metric_sources.TENANT_EXPORTER_JOB
DOCS = REPO / "docs" / "integration"
SCRAPE_DOCS = [f"{name}{lang}.md" for name in ("byo-prometheus-integration", "federation-integration")
               for lang in ("", ".en")]
OPERATOR_DOCS = ["operator-prometheus-integration.md", "operator-prometheus-integration.en.md"]
_YAML_BLOCK = re.compile(r"```yaml\n(.*?)```", re.S)


def _blocks(doc: str) -> list[str]:
    return _YAML_BLOCK.findall((DOCS / doc).read_text(encoding="utf-8"))


def test_the_name_is_the_one_the_packs_select():
    liveness = (REPO / "rule-packs" / "rule-pack-liveness.yaml").read_text(encoding="utf-8")
    assert f'(up{{job="{JOB}"}} == 1)' in liveness


@pytest.mark.parametrize("doc", SCRAPE_DOCS)
def test_every_documented_scrape_config_keeps_the_contract(doc):
    jobs = [j for text in _blocks(doc) if "scrape_configs:" in text
            for j in gate.parse_scrape_jobs(text)]
    tenant_jobs = [j for j in jobs if j["writes_tenant"]]
    assert tenant_jobs, f"{doc}: no scrape config writing `tenant` found — did the snippet move?"
    assert gate.tenant_scrape_contract(jobs, every_tenant_job=True) == [], doc


_IDENTITY_DOCS = [(DOCS / f"{name}{lang}.md") for name in ("byo-prometheus-integration", "federation-integration")
                  for lang in ("", ".en")] + [
    REPO / "docs" / "scenarios" / f"multi-cluster-federation{lang}.md" for lang in ("", ".en")]
_ANY_YAML_BLOCK = re.compile(r"```yaml\n(.*?)```", re.S)


def _external_label_maps(path) -> list[dict]:
    """Every `external_labels` / `externalLabels` mapping a doc's YAML shows
    (a prometheus.yml `global:` or a Prometheus CR / chart values)."""
    found: list[dict] = []

    def walk(node):
        if isinstance(node, dict):
            for k, v in node.items():
                if k in ("external_labels", "externalLabels") and isinstance(v, dict):
                    found.append(v)
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    text = path.read_text(encoding="utf-8")
    for block in _ANY_YAML_BLOCK.findall(text):
        # a snippet quoted inside a `> ` note keeps its quote marks
        block = "\n".join(line[2:] if line.startswith("> ") else line.lstrip(">")
                          for line in block.split("\n"))
        if "external_labels" not in block and "externalLabels" not in block:
            continue
        # a block that shows external labels is read whole: one that does not
        # parse fails here instead of dropping out of the count
        for obj in yaml.safe_load_all(block):
            walk(obj)
    return found


@pytest.mark.parametrize("path", _IDENTITY_DOCS, ids=[p.name for p in _IDENTITY_DOCS])
def test_every_documented_external_labels_block_names_the_cluster(path):
    """ADR-006: a reader who copies a documented `external_labels` block gets
    the platform's cluster identity with it."""
    maps = _external_label_maps(path)
    assert maps, f"{path.name}: no external_labels block found — did the snippet move?"
    for m in maps:
        assert m.get(gate.CLUSTER_LABEL), (path.name, m)


def _tenant_service_monitors(doc: str) -> list[dict]:
    out = []
    for text in _blocks(doc):
        for obj in yaml.safe_load_all(text):
            if not isinstance(obj, dict) or obj.get("kind") != "ServiceMonitor":
                continue
            for ep in (obj.get("spec") or {}).get("endpoints") or []:
                rel = ep.get("relabelings") or []
                if any(r.get("targetLabel") == "tenant" for r in rel):
                    out.append(ep)
    return out


@pytest.mark.parametrize("doc", OPERATOR_DOCS)
def test_the_operator_service_monitor_keeps_the_contract(doc):
    endpoints = _tenant_service_monitors(doc)
    assert endpoints, f"{doc}: no ServiceMonitor endpoint writing `tenant` found"
    for ep in endpoints:
        rel = ep["relabelings"]
        jobs = [r for r in rel if r.get("targetLabel") == "job"]
        # prometheus-operator names the job after the Service unless relabeled;
        # the last write wins.
        last = jobs[-1] if jobs else {}
        assert (last.get("replacement") == JOB and not last.get("sourceLabels")
                and last.get("action", "replace") == "replace"
                and last.get("regex", "(.*)") == "(.*)"), (doc, jobs)
        assert not any(r.get("targetLabel") == "instance" for r in rel), doc


_EXTRA = {
    "job relabeled to the Service name": (
        "      - source_labels: [__meta_kubernetes_service_name]\n        target_label: job\n",
        "TENANT-JOB-NAME"),
    "instance overwritten": (
        "      - source_labels: [__meta_kubernetes_namespace]\n        target_label: instance\n",
        "TENANT-INSTANCE"),
    "Service labels mapped (one may be named instance)": (
        "      - action: labelmap\n        regex: __meta_kubernetes_service_label_(.+)\n",
        "TENANT-INSTANCE"),
    "tenant written, then dropped": (
        "      - action: labeldrop\n        regex: tenant\n",
        "TENANT-LABEL"),
}


@pytest.mark.parametrize("label,snippet,code", [
    ("another job name", 'job_name: "tenant-db-exporters"', "TENANT-JOB-NAME"),
    ("the service role", "role: service", "TENANT-PER-POD"),
] + [(label, None, code) for label, (_rc, code) in _EXTRA.items()])
def test_the_contract_turns_red(label, snippet, code):
    # The acceptance case of #3720: the snippet the BYO doc taught before.
    text = (
        "scrape_configs:\n"
        f"  - job_name: \"{JOB}\"\n"
        "    kubernetes_sd_configs:\n"
        "      - role: endpointslice\n"
        "    relabel_configs:\n"
        "      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_scrape]\n"
        "        action: keep\n        regex: \"true\"\n"
        "      - source_labels: [__meta_kubernetes_namespace]\n"
        "        action: keep\n        regex: \"db-.+\"\n"
        "      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]\n"
        "        action: keepequal\n        target_label: __meta_kubernetes_endpointslice_port\n"
        "      - source_labels: [__meta_kubernetes_namespace]\n"
        "        target_label: tenant\n")
    assert gate.tenant_scrape_contract(gate.parse_scrape_jobs(text)) == []
    if snippet == 'job_name: "tenant-db-exporters"':
        text = text.replace(f'job_name: "{JOB}"', snippet)
    elif snippet:
        text = text.replace("role: endpointslice", snippet)
    else:
        text += _EXTRA[label][0]
    errors = gate.tenant_scrape_contract(gate.parse_scrape_jobs(text))
    assert any(e.startswith(code) for e in errors), (label, errors)


# ── platform components (#4553) ─────────────────────────────────────────────
# The platform alerts select up{job="<Service name>"} (threshold-exporter,
# tenant-api, …: _lib_metric_sources.CHART_SERVICEMONITOR_JOBS, pinned to the
# rendered Services). The BYO doc taught `job_name: "dynamic-thresholds"` for
# threshold-exporter, so ThresholdExporterAbsent fired forever and
# ThresholdExporterDown never could. One predicate judges the repo's raw config
# (in the scrape gate) and every documented scrape config here.

sys.path.insert(0, str(REPO / "tests"))
from _tree import repo_files  # noqa: E402

#: Docs whose `scrape_configs:` snippet is not a prometheus.yml, so Prometheus'
#: loader refuses it — exit-locked: an entry whose snippets all load is an error.
_NOT_PROMETHEUS = {
    # a vmagent config (`remoteWrite`) whose job is the `...` placeholder
    "docs/scenarios/multi-system-migration-playbook.md",
    "docs/scenarios/multi-system-migration-playbook.en.md",
}


#: The docs that teach a scrape job for a platform component — exit-locked, so
#: a snippet that stops naming its target (and with it stops being judged)
#: turns this red instead of dropping out silently.
_TEACH_PLATFORM_JOBS = {
    "docs/adr/004-federation-central-exporter-first.md",
    "docs/adr/004-federation-central-exporter-first.en.md",
    "docs/getting-started/for-platform-engineers.en.md",
    "docs/integration/byo-prometheus-integration.md",
    "docs/integration/byo-prometheus-integration.en.md",
    "docs/integration/federation-integration.md",
    "docs/integration/federation-integration.en.md",
}


def _scrape_texts(block: str) -> list[str]:
    """The prometheus.yml texts a doc's YAML block shows: a `scrape_configs:`
    document, a chart's `additionalScrapeConfigs:` list, or a bare
    `- job_name:` list."""
    if "scrape_configs:" in block:
        return [block]
    if "additionalScrapeConfigs:" in block:
        found = []

        def walk(node):
            if isinstance(node, dict):
                for k, v in node.items():
                    if k == "additionalScrapeConfigs" and isinstance(v, list):
                        found.append(yaml.safe_dump({"scrape_configs": v}))
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)

        for obj in yaml.safe_load_all(block):
            walk(obj)
        return found
    body = [line for line in block.split("\n") if line.strip() and not line.lstrip().startswith("#")]
    if body and body[0].startswith("- job_name:"):
        return ["scrape_configs:\n" + "".join(f"  {line}\n" for line in block.split("\n"))]
    return []


def _documented_scrape_jobs() -> tuple[list[tuple[str, dict]], set[str]]:
    """Every job of every scrape-config snippet under docs/, and the docs
    with a snippet Prometheus' loader refuses."""
    jobs, refused = [], set()
    for path in repo_files(".md"):
        rel = path.relative_to(REPO).as_posix()
        if not rel.startswith("docs/"):
            continue
        for block in _YAML_BLOCK.findall(path.read_text(encoding="utf-8")):
            for text in _scrape_texts(block):
                try:
                    jobs += [(rel, j) for j in gate.parse_scrape_jobs(text)]
                except gate._lib_consumer_read.InputRefused:
                    refused.add(rel)
    return jobs, refused


def test_every_documented_platform_job_is_named_after_its_service():
    jobs, refused = _documented_scrape_jobs()
    assert refused == _NOT_PROMETHEUS, (
        "a docs/ scrape_configs snippet Prometheus refuses must be ledgered in "
        "_NOT_PROMETHEUS, and an entry that loads must leave it", refused ^ _NOT_PROMETHEUS)
    targeting = [(doc, j) for doc, j in jobs if gate.platform_services_targeted(j)]
    assert {doc for doc, _j in targeting} == _TEACH_PLATFORM_JOBS, (
        "the docs teaching a platform scrape job changed — a snippet that no longer names "
        "its target is no longer judged", {doc for doc, _j in targeting} ^ _TEACH_PLATFORM_JOBS)
    assert [(doc, e) for doc, j in targeting
            for e in gate.platform_job_name_contract([j])] == []


_PLATFORM_STATIC = (
    "scrape_configs:\n"
    "  - job_name: \"threshold-exporter\"\n"
    "    static_configs:\n"
    "      - targets: [\"threshold-exporter.monitoring.svc.cluster.local:8080\"]\n")
_PLATFORM_SD = (
    "scrape_configs:\n"
    "  - job_name: \"tenant-api\"\n"
    "    kubernetes_sd_configs:\n"
    "      - role: endpointslice\n"
    "    relabel_configs:\n"
    "      - source_labels: [__meta_kubernetes_service_name]\n"
    "        action: keep\n        regex: \"tenant-api\"\n")


@pytest.mark.parametrize("label,text,old,new", [
    ("static target, another job name", _PLATFORM_STATIC,
     'job_name: "threshold-exporter"', 'job_name: "dynamic-thresholds"'),
    ("static target, job relabelled to a literal", _PLATFORM_STATIC + (
        "    relabel_configs:\n      - target_label: job\n        replacement: exporter\n"), None, None),
    ("Service-name keep, another job name", _PLATFORM_SD,
     'job_name: "tenant-api"', 'job_name: "api"'),
])
def test_the_platform_job_name_contract_turns_red(label, text, old, new):
    if old is None:
        errors = gate.platform_job_name_contract(gate.parse_scrape_jobs(text))
    else:
        assert gate.platform_job_name_contract(gate.parse_scrape_jobs(text)) == []
        errors = gate.platform_job_name_contract(gate.parse_scrape_jobs(text.replace(old, new)))
    assert any(e.startswith("PLATFORM-JOB-NAME") for e in errors), (label, errors)


@pytest.mark.parametrize("label,text", [
    ("a /federate job through a host named like a platform Service",
     "scrape_configs:\n  - job_name: edge\n    metrics_path: /federate\n"
     "    static_configs:\n      - targets: [\"federation-gateway.example.com:443\"]\n"),
    ("a blackbox probe of the exporter (docs/grafana-dashboards.md)",
     "scrape_configs:\n  - job_name: blackbox-threshold-exporter\n    metrics_path: /probe\n"
     "    static_configs:\n      - targets: [\"threshold-exporter:8080\"]\n"),
])
def test_a_job_not_reading_the_components_metrics_is_not_judged(label, text):
    assert gate.platform_job_name_contract(gate.parse_scrape_jobs(text)) == [], label


def test_the_service_name_relabel_does_not_name_a_static_job():
    # no Kubernetes SD, no __meta_kubernetes_service_name: `job` is written empty
    text = _PLATFORM_STATIC.replace('job_name: "threshold-exporter"', 'job_name: "x"') + (
        "    relabel_configs:\n      - source_labels: [__meta_kubernetes_service_name]\n"
        "        target_label: job\n")
    errors = gate.platform_job_name_contract(gate.parse_scrape_jobs(text))
    assert any(e.startswith("PLATFORM-JOB-NAME") for e in errors), errors


def test_a_job_named_by_the_service_name_relabel_keeps_the_contract():
    text = _PLATFORM_SD.replace('job_name: "tenant-api"', 'job_name: "platform-components"') + (
        "      - source_labels: [__meta_kubernetes_service_name]\n        target_label: job\n")
    assert gate.platform_job_name_contract(gate.parse_scrape_jobs(text)) == []


def test_a_static_group_job_label_names_the_job():
    # static_configs[].labels.job overrides job_name for that group's targets
    text = _PLATFORM_STATIC.replace('job_name: "threshold-exporter"', 'job_name: "x"') + (
        "        labels:\n          job: threshold-exporter\n")
    assert gate.platform_job_name_contract(gate.parse_scrape_jobs(text)) == []
    wrong = text.replace("job: threshold-exporter", "job: dynamic-thresholds")
    errors = gate.platform_job_name_contract(gate.parse_scrape_jobs(wrong))
    assert any("'dynamic-thresholds'" in e for e in errors), errors


def test_a_relabel_onto_job_overrides_the_group_label():
    text = _PLATFORM_STATIC + (
        "        labels:\n          job: threshold-exporter\n"
        "    relabel_configs:\n      - target_label: job\n        replacement: other\n")
    errors = gate.platform_job_name_contract(gate.parse_scrape_jobs(text))
    assert any("'other'" in e for e in errors), errors


def test_a_static_target_in_a_service_named_job_is_still_judged():
    # a job mixing Kubernetes SD (named by the Service) with a static target:
    # the static target has no Service-name meta label, so its job is empty
    text = _PLATFORM_SD.replace('job_name: "tenant-api"', 'job_name: "platform-components"') + (
        "      - source_labels: [__meta_kubernetes_service_name]\n        target_label: job\n"
        "    static_configs:\n      - targets: [\"threshold-exporter:8080\"]\n")
    errors = gate.platform_job_name_contract(gate.parse_scrape_jobs(text))
    assert [e for e in errors if "threshold-exporter" in e and "tenant-api" not in e], errors


@pytest.mark.parametrize("relabel", [
    "      - action: labeldrop\n        regex: job\n",
    "      - action: labelkeep\n        regex: instance\n",
])
def test_a_job_label_dropped_by_relabel_is_red(relabel):
    text = _PLATFORM_STATIC + "    relabel_configs:\n" + relabel
    errors = gate.platform_job_name_contract(gate.parse_scrape_jobs(text))
    assert any("set from a source label" in e or "None" in e for e in errors), errors
