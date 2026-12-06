"""Every documented scrape config for a platform component keeps the contract the platform alerts select on (#4553).

The platform rule pack reads `up{job="threshold-exporter"}` (and
`job="tenant-api"`, `job="vector-metrics"`, …): the job is the platform
Service's name. Before #4553 the BYO doc taught a static job named
`dynamic-thresholds` against the Service address, so a customer following it
got ThresholdExporterAbsent firing forever, ThresholdExporterDown never, and —
one target behind the VIP — ThresholdExporterTooFewReplicas for a healthy
pair. The Federation doc's central job scraped the same VIP.

One predicate decides both: `check_scrape_reachability.platform_scrape_contract`
judges the repo's raw config (in the scrape gate) and, here, every scrape
config snippet in the customer-facing docs. The tenant half of the same
contract is tests/k8s/test_tenant_scrape_contract.py.

ADRs (`docs/adr/`) are decision records, not instructions to copy, and
`docs/internal/` is not customer-facing: both are out of scope. A snippet
Prometheus would refuse (a fragment with `...`) cannot be judged, so it may
not name a platform Service at all — otherwise a broken platform job could
hide behind the refusal.

What it does not see: a job that reaches a platform Service without keeping
the platform label or naming its address — selected by Service name or pod
label, or through `dns_sd_configs` — is not recognised as a platform job, so
its `job` is not judged. A fragment with no discovery at all (the TLS one in
for-platform-engineers) is not judged either.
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
sys.path.insert(0, str(REPO / "tests"))
import _lib_consumer_read  # noqa: E402
from _tree import repo_files  # noqa: E402

pytestmark = pytest.mark.usefixtures("da_read_env")

_YAML_BLOCK = re.compile(r"```ya?ml\n(.*?)```", re.S)
_OUT_OF_SCOPE = ("docs/internal/", "docs/adr/")
DOCS = [p for p in repo_files(".md")
        if p.relative_to(REPO).as_posix().startswith("docs/")
        and not p.relative_to(REPO).as_posix().startswith(_OUT_OF_SCOPE)]
# The docs that must teach the label-keeping platform job (a moved or deleted
# snippet turns the scan below vacuous; this turns it red instead).
TEACHING_DOCS = [REPO / "docs" / "integration" / f"byo-prometheus-integration{lang}.md"
                 for lang in ("", ".en")]
OPERATOR_DOCS = [REPO / "docs" / "integration" / f"operator-prometheus-integration{lang}.md"
                 for lang in ("", ".en")]


def _scrape_blocks(path: Path) -> list[str]:
    return [b for b in _YAML_BLOCK.findall(path.read_text(encoding="utf-8"))
            if "scrape_configs:" in b]


def _doc_jobs(path: Path) -> list[dict]:
    jobs = []
    for text in _scrape_blocks(path):
        try:
            jobs += gate.parse_scrape_jobs(text)
        except _lib_consumer_read.InputRefused:
            named = sorted(s for s in gate.PLATFORM_SERVICES if s in text)
            assert not named, (
                f"{path.relative_to(REPO)}: a scrape snippet Prometheus refuses names "
                f"platform Service(s) {named} — the contract cannot judge it")
    return jobs


def test_the_services_are_the_ones_the_packs_select():
    platform = (REPO / "rule-packs" / "rule-pack-platform.yaml").read_text(encoding="utf-8")
    assert 'up{job="threshold-exporter"}' in platform
    assert "threshold-exporter" in gate.PLATFORM_SERVICES


@pytest.mark.parametrize("path", DOCS, ids=lambda p: p.relative_to(REPO).as_posix())
def test_every_documented_platform_scrape_keeps_the_contract(path):
    assert gate.platform_scrape_contract(_doc_jobs(path)) == []


@pytest.mark.parametrize("path", DOCS, ids=lambda p: p.relative_to(REPO).as_posix())
def test_no_documented_job_also_keeps_a_platform_service(path):
    # Each documented job beside the lab's platform job, one at a time: a
    # doc's snippets may be alternatives (Federation's two tenant modes), so
    # they are not one config — but every one of them sits beside the platform
    # job the BYO doc teaches. A second job keeping a platform Service scrapes
    # it twice and, as the tenant job, rewrites its `job`. (#4553 review F1)
    (platform,) = [j for j in gate.load_repo_jobs() if j["platform_label"] == "keep"]
    for job in _doc_jobs(path):
        if job["platform_label"] != "keep":
            assert gate._platform_double_scrape([platform, job]) == [], (path.name, job["job"])


@pytest.mark.parametrize("path", TEACHING_DOCS, ids=lambda p: p.name)
def test_the_byo_doc_teaches_the_platform_job(path):
    keeping = [j for j in _doc_jobs(path) if j["platform_label"] == "keep"]
    assert keeping, f"{path.name}: no job keeping platform Services — did the snippet move?"


@pytest.mark.parametrize("path", OPERATOR_DOCS, ids=lambda p: p.name)
def test_the_operator_platform_service_monitor_names_the_job_after_the_service(path):
    # prometheus-operator names the job after the Service unless `jobLabel`
    # or a `job` relabeling says otherwise; the platform alerts need the
    # Service name, so a platform ServiceMonitor may do neither.
    monitors = [obj for text in _YAML_BLOCK.findall(path.read_text(encoding="utf-8"))
                for obj in yaml.safe_load_all(text)
                if isinstance(obj, dict) and obj.get("kind") == "ServiceMonitor"
                and (obj.get("metadata") or {}).get("name") in gate.PLATFORM_SERVICES]
    assert monitors, f"{path.name}: no platform ServiceMonitor found — did the snippet move?"
    for sm in monitors:
        spec = sm.get("spec") or {}
        assert "jobLabel" not in spec, (path.name, sm["metadata"]["name"])
        for ep in spec.get("endpoints") or []:
            assert not any(r.get("targetLabel") == "job" for r in ep.get("relabelings") or []), (
                path.name, sm["metadata"]["name"])


# The acceptance case of #4553: the job the BYO doc taught before.
_STATIC_BEFORE = (
    "scrape_configs:\n"
    '  - job_name: "dynamic-thresholds"\n'
    "    static_configs:\n"
    '      - targets: ["threshold-exporter.monitoring.svc.cluster.local:8080"]\n')


@pytest.mark.parametrize("target,red", [
    ("threshold-exporter.monitoring.svc.cluster.local:8080", True),
    ("threshold-exporter:8080", True),
    ("tenant-api.platform:8080", True),
    ("prometheus-edge-1.example.com:9090", False),
    ("threshold-exporter-shadow:8080", False),
])
def test_a_static_platform_address_turns_red(target, red):
    text = _STATIC_BEFORE.replace(
        "threshold-exporter.monitoring.svc.cluster.local:8080", target)
    errors = gate.platform_scrape_contract(gate.parse_scrape_jobs(text))
    assert any(e.startswith("PLATFORM-STATIC-TARGET") for e in errors) is red, errors
