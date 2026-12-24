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


#: #5140: the drop of the platform's own series names, spelt as the docs do.
_DROP = ("      - source_labels: [__name__]\n        action: drop\n"
         f"        regex: \"{_lib_metric_sources.reserved_series_regex()}\"\n")


def _with_drop(text: str) -> str:
    """*text*, one scrape job ending the document, with the #5140 drop."""
    head = "    metric_relabel_configs:\n"
    return text.replace(head, head + _DROP) if head in text else text + head + _DROP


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
    """ADR-401: a reader who copies a documented `external_labels` block gets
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
        drop = _lib_metric_sources.reserved_series_drop()
        assert ep.get("metricRelabelings") == [{
            "sourceLabels": drop["source_labels"], "action": drop["action"],
            "regex": drop["regex"]}], (doc, drop["regex"])


@pytest.mark.parametrize("label,old,new", [
    ("no drop at all", _DROP, "      - action: labeldrop\n        regex: le_old\n"),
    ("a name missing from the drop", "|user_threshold|", "|"),
    ("a series renamed after the drop", _DROP, _DROP +
     "      - source_labels: [__name__]\n        regex: 'x_(.*)'\n        target_label: __name__\n"),
])
def test_a_tenant_job_that_lets_in_platform_series_is_red(label, old, new):
    text = _with_drop(_TAIL_BASE)
    assert text.count(old) == 1, label
    errors = gate.tenant_scrape_contract(gate.parse_scrape_jobs(text.replace(old, new)),
                                         every_tenant_job=True)
    assert [e.split(":")[0] for e in errors] == ["TENANT-RESERVED"], (label, errors)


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
    # #4763: diagnose finds a tenant's Pods where `namespace` says.
    "namespace written from another label": (
        "      - source_labels: [__meta_kubernetes_service_name]\n        target_label: namespace\n",
        "TENANT-NAMESPACE"),
    "namespace written, then dropped": (
        "      - action: labeldrop\n        regex: namespace\n",
        "TENANT-NAMESPACE"),
    # Metric relabelling runs on the samples after the target's labels are
    # attached: it undoes what relabel_configs wrote.
    "namespace dropped from the samples": (
        "    metric_relabel_configs:\n      - action: labeldrop\n        regex: namespace\n",
        "TENANT-NAMESPACE"),
    "namespace overwritten on the samples": (
        "    metric_relabel_configs:\n      - source_labels: [pod]\n"
        "        target_label: namespace\n",
        "TENANT-NAMESPACE"),
    # RE2 syntax Python's re cannot read is not a crash: it may drop the label
    "namespace dropped by an RE2-only regex": (
        "    metric_relabel_configs:\n      - action: labeldrop\n        regex: '\\Qnamespace\\E'\n",
        "TENANT-NAMESPACE"),
    # #4763: outside the namespace named after the tenant, diagnose takes
    # only the Pods its exporters name.
    "pod written from another label": (
        "      - source_labels: [__meta_kubernetes_service_name]\n        target_label: pod\n",
        "TENANT-POD"),
    "pod dropped from the samples": (
        "    metric_relabel_configs:\n      - action: labeldrop\n        regex: pod\n",
        "TENANT-POD"),
    # #4883: a target_label written through a template (the capture is
    # empty, so it reads `pod`) is a writer like any other.
    "pod written through a templated target_label": (
        "      - source_labels: [__meta_kubernetes_service_name]\n"
        "        regex: '(x*).*'\n        target_label: 'p${1}od'\n",
        "TENANT-POD"),
    # #4883: the copy reads its source as an earlier step left it.
    "the pod's source rewritten before the copy": None,
    "the namespace's source rewritten before the copy": None,
    # #4883 review: an exported `x_pod_` maps onto pod — a replacement that
    # can spell the label is a writer on the samples.
    "a labelmap joining two groups on the samples": (
        "    metric_relabel_configs:\n      - action: labelmap\n"
        "        regex: 'x_(.*)_(.*)'\n        replacement: '$1$2'\n",
        "TENANT-POD"),
    # #4920 review: with honor_labels an exported `namespace` wins.
    "honor_labels on the samples": ("    honor_labels: true\n", "TENANT-NAMESPACE"),
    # #4920 review: a copy from another source through a regex — only the
    # standard copy is green, whatever value it ends with.
    "namespace from a Pod label through a regex": (
        "      - source_labels: [__meta_kubernetes_pod_label_namespace]\n"
        "        regex: 'ns-(.+)'\n        target_label: namespace\n",
        "TENANT-NAMESPACE"),
    # #4920 review: an exported label copied over the target's.
    "namespace copied from an exported label": (
        "    metric_relabel_configs:\n      - source_labels: [kubernetes_namespace]\n"
        "        regex: '(.+)'\n        target_label: namespace\n",
        "TENANT-NAMESPACE"),
    # A Service label named `namespace` is legal; mapping Service labels
    # copies it over the target's.
    "Service labels mapped under a prefix": (
        "      - action: labelmap\n        regex: __meta_kubernetes_service_label_app_(.+)\n",
        "TENANT-NAMESPACE"),
}

#: #4883: rewrites of a copy's SOURCE, put before the copies.
_BEFORE = {
    "the pod's source rewritten before the copy": (
        "      - source_labels: [__meta_kubernetes_service_name]\n"
        "        target_label: __meta_kubernetes_pod_name\n", "TENANT-POD"),
    "the namespace's source rewritten before the copy": (
        "      - source_labels: [__meta_kubernetes_service_name]\n"
        "        target_label: __meta_kubernetes_namespace\n", "TENANT-NAMESPACE"),
}

#: Metric relabelling that leaves `namespace` alone keeps the contract.
_HARMLESS_METRIC_RELABEL = (
    "    metric_relabel_configs:\n"
    "      - source_labels: [__name__]\n        action: drop\n        regex: go_.+\n"
    "      - action: labeldrop\n        regex: le_old\n"
    # a labelmap whose replacement can never spell `namespace` or `pod`
    "      - action: labelmap\n        regex: foo_(.+)\n        replacement: copied_$1\n"
    # #4883 (review comment 4938572928): `$1` can only be `bar`
    "      - action: labelmap\n        regex: 'foo_(bar)'\n")


@pytest.mark.parametrize("label,snippet,code", [
    ("another job name", 'job_name: "tenant-db-exporters"', "TENANT-JOB-NAME"),
    ("the service role", "role: service", "TENANT-PER-POD"),
] + [(label, None, (_EXTRA[label] or _BEFORE[label])[1]) for label in _EXTRA])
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
        "        target_label: tenant\n"
        "      - source_labels: [__meta_kubernetes_namespace]\n"
        "        target_label: namespace\n"
        "      - source_labels: [namespace]\n        action: keep\n        regex: .+\n"
        "      - source_labels: [__meta_kubernetes_pod_name]\n"
        "        target_label: pod\n"
        "      - source_labels: [pod]\n        action: keep\n        regex: .+\n")
    assert gate.tenant_scrape_contract(gate.parse_scrape_jobs(_with_drop(text))) == []
    if snippet == 'job_name: "tenant-db-exporters"':
        text = text.replace(f'job_name: "{JOB}"', snippet)
    elif snippet:
        text = text.replace("role: endpointslice", snippet)
    elif _EXTRA[label] is None:
        text = text.replace("      - source_labels: [__meta_kubernetes_namespace]\n"
                            "        target_label: tenant\n",
                            _BEFORE[label][0] + "      - source_labels: [__meta_kubernetes_namespace]\n"
                            "        target_label: tenant\n")
    else:
        text += _EXTRA[label][0]
    errors = gate.tenant_scrape_contract(gate.parse_scrape_jobs(_with_drop(text)))
    assert any(e.startswith(code) for e in errors), (label, errors)


def test_metric_relabelling_that_leaves_namespace_alone_keeps_the_contract():
    text = (
        "scrape_configs:\n"
        f"  - job_name: \"{JOB}\"\n"
        "    kubernetes_sd_configs:\n"
        "      - role: endpointslice\n"
        "    relabel_configs:\n"
        "      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]\n"
        "        action: keepequal\n        target_label: __meta_kubernetes_endpointslice_port\n"
        "      - source_labels: [__meta_kubernetes_namespace]\n"
        "        target_label: tenant\n"
        "      - source_labels: [__meta_kubernetes_namespace]\n"
        "        target_label: namespace\n"
        "      - source_labels: [namespace]\n        action: keep\n        regex: .+\n"
        "      - source_labels: [__meta_kubernetes_pod_name]\n"
        "        target_label: pod\n"
        "      - source_labels: [pod]\n        action: keep\n        regex: .+\n"
        + _HARMLESS_METRIC_RELABEL)
    text = _with_drop(text)
    assert gate.tenant_scrape_contract(gate.parse_scrape_jobs(text), every_tenant_job=True) == []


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


def _documented_scrape_configs() -> tuple[list[tuple[str, list[dict]]], set[str]]:
    """(doc, its jobs) for every scrape-config snippet under docs/ — one
    snippet, one prometheus.yml — and the docs with a snippet Prometheus'
    loader refuses."""
    configs, refused = [], set()
    for path in repo_files(".md"):
        rel = path.relative_to(REPO).as_posix()
        if not rel.startswith("docs/"):
            continue
        for block in _YAML_BLOCK.findall(path.read_text(encoding="utf-8")):
            for text in _scrape_texts(block):
                try:
                    configs.append((rel, gate.parse_scrape_jobs(text)))
                except gate._lib_consumer_read.InputRefused:
                    refused.add(rel)
    return configs, refused


def _teaches_a_platform_job(job: dict) -> bool:
    """A job reaching platform Services: by name, or by keeping their label."""
    return bool(gate.platform_services_targeted(job)) or job["platform_label"] == "keep"


def test_every_documented_platform_job_keeps_the_platform_contract():
    configs, refused = _documented_scrape_configs()
    assert refused == _NOT_PROMETHEUS, (
        "a docs/ scrape_configs snippet Prometheus refuses must be ledgered in "
        "_NOT_PROMETHEUS, and an entry that loads must leave it", refused ^ _NOT_PROMETHEUS)
    teaching = {doc for doc, jobs in configs if any(map(_teaches_a_platform_job, jobs))}
    assert teaching == _TEACH_PLATFORM_JOBS, (
        "the docs teaching a platform scrape job changed — a snippet that no longer names "
        "its target is no longer judged", teaching ^ _TEACH_PLATFORM_JOBS)
    assert [(doc, e) for doc, jobs in configs
            for e in gate.platform_scrape_contract(jobs)] == []


def test_every_documented_tenant_job_leaves_platform_services_to_the_platform_job():
    # A doc shows its tenant job and its platform job in separate snippets
    # (and alternative tenant jobs side by side), so each documented tenant
    # job is judged beside the lab's platform job: kept by both, a platform
    # chart in a tenant namespace reads `job="tenant-exporters"` and every
    # up{job="<Service>"} platform alert loses it (PLATFORM-DOUBLE-SCRAPE, #4582).
    (platform,) = [j for j in gate.load_repo_jobs() if j["platform_label"] == "keep"]
    tenant_jobs = [(doc, j) for doc, jobs in _documented_scrape_configs()[0]
                   for j in jobs if j["writes_tenant"]]
    assert tenant_jobs
    assert [(doc, e) for doc, j in tenant_jobs
            for e in gate.platform_scrape_contract([j, platform])] == []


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
        "      - source_labels: [__meta_kubernetes_service_name]\n        target_label: job\n"
        "      - source_labels: [job]\n        action: keep\n        regex: .+\n")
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


# ── platform Services by address, and tenant jobs keeping them (#4582) ─────

def test_a_platform_service_scraped_by_its_address_is_red():
    # the VIP is one target for every replica: a dead one never reads up 0 and
    # ThresholdExporterTooFewReplicas (count of up == 1 below 2) fires for a healthy pair
    errors = gate.platform_scrape_contract(gate.parse_scrape_jobs(_PLATFORM_STATIC))
    assert [e for e in errors if e.startswith("PLATFORM-STATIC-TARGET")], errors
    # ... by name through Kubernetes SD it is not an address
    assert not [e for e in gate.platform_scrape_contract(gate.parse_scrape_jobs(_PLATFORM_SD))
                if e.startswith("PLATFORM-STATIC-TARGET")]


_PLATFORM_KEEP = (
    "scrape_configs:\n"
    "  - job_name: \"platform-components\"\n"
    "    kubernetes_sd_configs:\n"
    "      - role: endpointslice\n"
    "    relabel_configs:\n"
    "      - source_labels: [__meta_kubernetes_service_label_dynamic_alerting_io_scrape]\n"
    "        action: keep\n        regex: \"platform\"\n"
    "      - source_labels: [__meta_kubernetes_namespace]\n        target_label: namespace\n"
    "      - source_labels: [namespace]\n        action: keep\n        regex: .+\n")


def test_a_job_copied_onto_the_samples_alone_is_red():
    # #4920 review: `up` carries the target's labels and never meets
    # metric_relabel_configs, so a `job` written there names the samples
    # but not up{job="<service>"}.
    on_target = _PLATFORM_KEEP + (
        "      - source_labels: [__meta_kubernetes_service_name]\n        target_label: job\n"
        "      - source_labels: [job]\n        action: keep\n        regex: .+\n")
    assert not [e for e in gate.platform_scrape_contract(gate.parse_scrape_jobs(on_target))
                if e.startswith("PLATFORM-JOB-LABEL")]
    on_samples = _PLATFORM_KEEP + (
        "      - source_labels: [__meta_kubernetes_service_name]\n        target_label: service\n"
        "    metric_relabel_configs:\n"
        "      - source_labels: [service]\n        target_label: job\n")
    errors = gate.platform_scrape_contract(gate.parse_scrape_jobs(on_samples))
    assert [e for e in errors if e.startswith("PLATFORM-JOB-LABEL")], errors


def test_the_repo_config_keeps_the_platform_contract():
    assert gate.platform_scrape_contract(gate.load_repo_jobs()) == []


_TENANT_JOB = (
    "scrape_configs:\n"
    "  - job_name: \"tenant-exporters\"\n"
    "    kubernetes_sd_configs:\n"
    "      - role: endpointslice\n"
    "    relabel_configs:\n"
    "      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_scrape]\n"
    "        action: keep\n        regex: \"true\"\n"
    "      - source_labels: [__meta_kubernetes_service_label_dynamic_alerting_io_scrape]\n"
    "        action: drop\n        regex: \"platform\"\n"
    "      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]\n"
    "        action: keepequal\n        target_label: __meta_kubernetes_endpointslice_port\n"
    "      - source_labels: [__meta_kubernetes_namespace]\n        target_label: tenant\n"
    "      - source_labels: [__meta_kubernetes_namespace]\n        target_label: namespace\n")


def test_a_tenant_job_keeping_platform_services_is_red_beside_the_platform_job():
    (platform,) = [j for j in gate.load_repo_jobs() if j["platform_label"] == "keep"]
    (tenant,) = gate.parse_scrape_jobs(_TENANT_JOB)
    assert gate.platform_scrape_contract([tenant, platform]) == []
    drop = ("      - source_labels: [__meta_kubernetes_service_label_dynamic_alerting_io_scrape]\n"
            "        action: drop\n        regex: \"platform\"\n")
    (keeping,) = gate.parse_scrape_jobs(_TENANT_JOB.replace(drop, ""))
    errors = gate.platform_scrape_contract([keeping, platform])
    assert [e for e in errors if e.startswith("PLATFORM-DOUBLE-SCRAPE")], errors


# ── #4883: the standard tail ──────────────────────────────────────────────
# A copied label is judged by its spelling, not by simulating what value it
# ends with: the last step that may write it is the copy from its meta label,
# immediately followed by `keep [label] .+` (SCRAPE_LABEL_COPIES). Every attempt
# to accept other spellings that end with the same value found another
# spelling it missed.

_TAIL_BASE = (
    "scrape_configs:\n"
    f"  - job_name: \"{JOB}\"\n"
    "    kubernetes_sd_configs:\n"
    "      - role: endpointslice\n"
    "    relabel_configs:\n"
    "      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]\n"
    "        action: keepequal\n        target_label: __meta_kubernetes_endpointslice_port\n"
    "      - source_labels: [__meta_kubernetes_namespace]\n"
    "        target_label: tenant\n"
    "      - source_labels: [__meta_kubernetes_namespace]\n"
    "        target_label: namespace\n"
    "      - source_labels: [namespace]\n        action: keep\n        regex: .+\n"
    "      - source_labels: [__meta_kubernetes_pod_name]\n"
    "        target_label: pod\n"
    "      - source_labels: [pod]\n        action: keep\n        regex: .+\n")
_POD_KEEP = "      - source_labels: [pod]\n        action: keep\n        regex: .+\n"
_NS_KEEP = "      - source_labels: [namespace]\n        action: keep\n        regex: .+\n"
_NS_COPY = ("      - source_labels: [__meta_kubernetes_namespace]\n"
            "        target_label: namespace\n")


def _tail_job(text: str) -> dict:
    (job,) = gate.parse_scrape_jobs(text)
    return job


def test_the_standard_tail_keeps_both_labels():
    job = _tail_job(_with_drop(_TAIL_BASE))
    assert gate.copies(job, "namespace") and gate.copies(job, "pod")
    assert gate.tenant_scrape_contract([job], every_tenant_job=True) == []


@pytest.mark.parametrize("label,old,new,lost", [
    # an endpoint with no Pod has an empty __meta_kubernetes_pod_name: the
    # copy deletes `pod` and the exporter's own `pod` passes through
    ("no keep after the pod copy", _POD_KEEP, "", "pod"),
    ("no keep after the namespace copy", _NS_KEEP, "", "namespace"),
    ("a step between the copy and its keep", _NS_KEEP,
     "      - target_label: env\n        replacement: test\n" + _NS_KEEP, "namespace"),
    ("a keep admitting an empty label", _POD_KEEP,
     _POD_KEEP.replace("regex: .+", "regex: .*"), "pod"),
    # `(.+)` leaves an earlier value in place when the source is empty
    ("a copy that skips empty values", _NS_COPY,
     _NS_COPY.replace("        target_label", "        regex: (.+)\n        target_label"),
     "namespace"),
    ("a copy that fires on some namespaces only", _NS_COPY,
     _NS_COPY.replace("        target_label", "        regex: (db-.+)\n        target_label"),
     "namespace"),
    # a step writing the copy's source makes the copy read a made-up value
    ("a labelmap writing meta labels", _NS_COPY,
     "      - action: labelmap\n        regex: x_(.+)\n        replacement: __meta_kubernetes_$1\n"
     + _NS_COPY, "namespace"),
    ("a templated target_label spelling a meta label", _NS_COPY,
     "      - source_labels: [__meta_kubernetes_service_name]\n        regex: '(_*).*'\n"
     "        target_label: '${1}_meta_kubernetes_namespace'\n" + _NS_COPY, "namespace"),
])
def test_a_job_off_the_standard_tail_is_red(label, old, new, lost):
    assert _TAIL_BASE.count(old) == 1, label
    job = _tail_job(_TAIL_BASE.replace(old, new))
    assert not gate.copies(job, lost), label
    code = {"namespace": "TENANT-NAMESPACE", "pod": "TENANT-POD"}[lost]
    errors = gate.tenant_scrape_contract([job], every_tenant_job=True)
    assert any(e.startswith(code) for e in errors), (label, errors)


@pytest.mark.parametrize("label,before", [
    # Kubernetes label and annotation names start with an alphanumeric
    # character, so `$1` never spells `__meta_…`
    ("Pod labels mapped onto their own names",
     "      - action: labelmap\n        regex: __meta_kubernetes_pod_label_(.+)\n"),
    ("Service annotations mapped onto their own names",
     "      - action: labelmap\n        regex: __meta_kubernetes_service_annotation_(.*)\n"
     "        replacement: ${1}\n"),
    ("a meta label dropped", "      - action: labeldrop\n        regex: __meta_kubernetes_node_.+\n"),
])
def test_steps_that_cannot_touch_the_tail_keep_it(label, before):
    job = _tail_job(_TAIL_BASE.replace(_NS_COPY, before + _NS_COPY))
    assert gate.copies(job, "namespace") and gate.copies(job, "pod"), label


def test_a_labelmap_of_meta_labels_under_another_name_is_red():
    # `__meta_kubernetes_$1` reads the remainder of any meta label back as one
    before = ("      - action: labelmap\n        regex: __meta_kubernetes_pod_label_(.+)\n"
              "        replacement: __meta_kubernetes_$1\n")
    assert not gate.copies(_tail_job(_TAIL_BASE.replace(_NS_COPY, before + _NS_COPY)), "namespace")
