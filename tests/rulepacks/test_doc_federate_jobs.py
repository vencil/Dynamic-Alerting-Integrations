"""文件教的每個 `/federate` 抓取工作：抓不到時有告警，而且不開 `track_timestamps_staleness`。

`/federate` 抓不到時，那個來源的序列約 5 分鐘後消失，靠它評估的告警全部跟著失效，
所以每一頁教一個工作，就要教「抓不到」的告警（`up{job=…} == 0`），或點名已經出貨、
會響的那條（`_COVERED_BY_SHIPPED`）。

`track_timestamps_staleness: true` 會讓一次抓取失敗就解除那個來源正在響的告警
（設了 `keep_firing_for` 的除外），且低於 2.48 的 Prometheus 拒絕整份設定；本專案的最低版本見
`toolchain/prometheus-floor.env`。

掃的是 docs/ 全部頁面的 YAML 區塊，不是點名的幾頁：新的一頁教 `/federate` 就在範圍內。
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from _tree import repo_files

_REPO = Path(__file__).resolve().parents[2]
_FENCE = re.compile(
    r"^[ \t]*(`{3,}|~{3,})[ \t]*ya?ml\b[^\n]*\n(.*?)^[ \t]*\1[`~]*[ \t]*$", re.M | re.S | re.I)
_UP_ALERT = re.compile(r'up\{job(=~?)"([^"]+)"\}\s*==\s*0')

#: 工作 -> 已出貨、會為它響的告警；那一頁要點名它。
_COVERED_BY_SHIPPED = {"federation-central-inputs": "KubernetesTenantScopeMissing"}


def _blocks(page: Path) -> "list[object]":
    return _yaml_blocks(page.read_text(encoding="utf-8"), page)


def _yaml_blocks(text: str, page: object = "text") -> "list[object]":
    out = []
    for m in _FENCE.finditer(text):
        try:
            out.append(yaml.safe_load(m.group(2)))
        except yaml.YAMLError:
            assert "/federate" not in m.group(2), f"{page}: a /federate block that is not YAML"
    return out


def _federate_jobs() -> "list[tuple[Path, dict]]":
    found = []
    for page in sorted(p for p in repo_files(".md") if (_REPO / "docs") in p.parents):
        for doc in _blocks(page):
            jobs = doc.get("scrape_configs") if isinstance(doc, dict) else doc
            for job in jobs if isinstance(jobs, list) else []:
                if isinstance(job, dict) and job.get("metrics_path") == "/federate":
                    found.append((page, job))
    return found


@pytest.mark.parametrize("opening,closing", [
    ("```yaml", "```"), ("```yml", "```"), ("``` yaml title=\"x\"", "```"),
    ("````yaml", "````"), ("~~~yaml", "~~~")])
def test_every_way_to_fence_yaml_is_read(opening, closing):
    body = "- job_name: x\n  metrics_path: /federate\n  track_timestamps_staleness: true\n"
    assert _yaml_blocks(f"a\n\n{opening}\n{body}{closing}\n\nb\n") == [
        [{"job_name": "x", "metrics_path": "/federate", "track_timestamps_staleness": True}]]


_JOBS = _federate_jobs()
_IDS = [f"{p.name}:{j.get('job_name')}" for p, j in _JOBS]


def test_the_scan_finds_the_known_jobs():
    names = {j["job_name"] for _p, j in _JOBS}
    assert {"federation-edge-asia-1", "federation-central-inputs", "platform-federation"} <= names
    # 每一頁兩個語言版本教同一組工作。
    by_page: dict[str, set] = {}
    for p, j in _JOBS:
        by_page.setdefault(str(p.relative_to(_REPO)), set()).add(j["job_name"])
    for rel, jobs in by_page.items():
        twin = rel[:-6] + ".md" if rel.endswith(".en.md") else rel[:-3] + ".en.md"
        assert by_page.get(twin) == jobs, (rel, twin)


@pytest.mark.parametrize("page,job", _JOBS, ids=_IDS)
def test_a_failed_scrape_of_the_job_is_alerted_on(page, job):
    text, name = page.read_text(encoding="utf-8"), job["job_name"]
    shipped = _COVERED_BY_SHIPPED.get(name)
    if shipped is not None:
        packs = "".join(f.read_text(encoding="utf-8") for f in (_REPO / "rule-packs").glob("*.yaml"))
        assert f"- alert: {shipped}\n" in packs, f"{shipped} is no longer shipped"
        assert shipped in text, f"{page}: name {shipped}, which covers {name}"
        return
    assert any(name == want if op == "=" else re.fullmatch(want, name)
               for op, want in _UP_ALERT.findall(text)), (
        f"{page}: teach an alert on up{{job=\"{name}\"}} == 0 beside the job")


@pytest.mark.parametrize("page,job", _JOBS, ids=_IDS)
def test_the_job_does_not_track_timestamp_staleness(page, job):
    assert "track_timestamps_staleness" not in job, (
        f"{page}: one failed scrape would resolve that source's firing alerts")


@pytest.mark.parametrize("lang", ["md", "en.md"])
def test_the_taught_edge_alert_fires(lang, tmp_path):
    promtool = shutil.which("promtool")
    if promtool is None:
        pytest.skip("promtool not on PATH")
    page = _REPO / f"docs/integration/federation-integration.{lang}"
    (rules,) = [b for b in _blocks(page) if isinstance(b, dict) and "groups" in b]
    (tmp_path / "rules.yml").write_text(yaml.safe_dump(rules, allow_unicode=True), encoding="utf-8")
    up = 'up{job="%s",instance="%s:9090"}'
    (tmp_path / "case.yml").write_text(yaml.safe_dump({
        "rule_files": ["rules.yml"], "evaluation_interval": "30s",
        "tests": [{
            "interval": "30s",
            "input_series": [
                {"series": up % ("federation-edge-asia-1", "asia"), "values": "1x4 0x20"},
                {"series": up % ("federation-edge-eu-1", "eu"), "values": "1x30"},
                {"series": up % ("node", "n"), "values": "0x30"}],
            "promql_expr_test": [
                {"expr": 'count by (job) (ALERTS{alertstate="firing"})', "eval_time": "3m",
                 "exp_samples": []},
                {"expr": 'count by (job) (ALERTS{alertstate="firing"})', "eval_time": "6m",
                 "exp_samples": [{"labels": '{job="federation-edge-asia-1"}', "value": 1}]}]}]}),
        encoding="utf-8")
    r = subprocess.run([promtool, "test", "rules", str(tmp_path / "case.yml")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
