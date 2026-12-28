"""CronJobLastRunFailed 涵蓋本專案出貨的每一個 CronJob，不論裝在哪個 namespace（#3802）。

規則以名稱點名 chart 附的 CronJob（`kube_job_owner{owner_name=…}`），那份名單是
手寫的；這裡讓它不會落後 chart：渲染每個 chart 的全部組合（預設值＋每個
`values-*.yaml`＋`ci/*.yaml`）到 `monitoring` 以外的 namespace，每個渲染出來的
CronJob 都讓它的最近一次 Job 失敗，跑真的 promtool，規則必須為它響。

防空轉：`helm/*/templates` 裡寫著 `kind: CronJob` 的 chart，必須真的渲染出至少一個；
同一個 namespace 裡一個不是我們出貨的 CronJob 必須不響。

另一半釘住 ConfigReloader* 兩條為什麼可以只看 `monitoring`：帶 `config-reloader`
容器的只有固定裝在 `monitoring` 的 manifest，沒有 chart 附它。
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "tests" / "helm"))

import _helm  # noqa: E402
from _render_baseline import baseline_args  # noqa: E402

_CHARTS = sorted(p.parent for p in (_REPO / "helm").glob("*/Chart.yaml"))
_ELSEWHERE = "somewhere-else"
_FOREIGN = "nightly-backup"


def _renders(chart: Path) -> list[dict]:
    """Every object of every render of *chart*: its defaults, and each values
    file that switches something on."""
    docs: list[dict] = []
    variants = [None, *sorted(chart.glob("values-*.yaml")), *sorted((chart / "ci").glob("*.yaml"))]
    for extra in variants:
        args = [*baseline_args(chart), *(["-f", str(extra)] if extra else []), "-n", _ELSEWHERE]
        res = _helm.render(chart, *args)
        assert res.returncode == 0, f"{chart.name} {extra}: {res.stderr}"
        docs += [d for d in yaml.safe_load_all(res.stdout) if isinstance(d, dict)]
    return docs


def _ships_cronjob(chart: Path) -> bool:
    return any(re.search(r"^\s*kind:\s*CronJob\b", f.read_text(encoding="utf-8"), re.M)
               for f in (chart / "templates").rglob("*.yaml"))


def _failed_job(owner: str) -> list[dict]:
    at = f'namespace="{_ELSEWHERE}",job_name="{owner}-1",job="kube-state-metrics"'
    return [
        {"series": f'kube_job_status_start_time{{{at}}}', "values": "200x30"},
        {"series": f'kube_job_failed{{{at},condition="true"}}', "values": "1x30"},
        {"series": f'kube_job_owner{{{at},owner_kind="CronJob",owner_name="{owner}"}}',
         "values": "1x30"},
    ]


@pytest.mark.needs_helm
def test_every_shipped_cronjob_is_alerted_on_wherever_it_is_installed(tmp_path):
    promtool = shutil.which("promtool")
    if promtool is None:
        pytest.skip("promtool not on PATH")
    names: set[str] = set()
    for chart in (c for c in _CHARTS if _ships_cronjob(c)):
        found = {d["metadata"]["name"] for d in _renders(chart) if d.get("kind") == "CronJob"}
        assert found, (f"{chart.name} has a CronJob template no render reaches: add a "
                       "ci/*.yaml or values-*.yaml that switches it on")
        names |= found
    assert names, "no chart ships a CronJob: drop the name from the rule and this test"
    assert _FOREIGN not in names

    doc = {
        "rule_files": [str(_REPO / "rule-packs" / "rule-pack-platform.yaml")],
        "evaluation_interval": "1m",
        "tests": [{
            "interval": "1m",
            "input_series": [s for n in sorted({*names, _FOREIGN}) for s in _failed_job(n)],
            "promql_expr_test": [{
                "expr": 'count by (owner_name) (ALERTS{alertname="CronJobLastRunFailed",'
                        'alertstate="firing"})',
                "eval_time": "20m",
                "exp_samples": [{"labels": f'{{owner_name="{n}"}}', "value": 1}
                                for n in sorted(names)],
            }],
        }],
    }
    case = tmp_path / "case.yaml"
    case.write_text(yaml.safe_dump(doc), encoding="utf-8")
    res = subprocess.run([promtool, "test", "rules", str(case)], capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=60)
    assert res.returncode == 0, (
        f"shipped CronJobs: {sorted(names)}. CronJobLastRunFailed "
        "(rule-packs/rule-pack-platform.yaml) must name each of them in its "
        f"kube_job_owner selectors, and nothing else:\n{res.stdout}{res.stderr}")


def test_the_config_reloader_container_is_only_in_monitoring():
    """ConfigReloaderHighRestarts / ConfigReloaderNotStarting pin
    `namespace="monitoring"`; that is complete only while this holds."""
    manifests = [f for f in (_REPO / "k8s").rglob("*.yaml")
                 if re.search(r"name:\s*config-reloader\b", f.read_text(encoding="utf-8"))]
    assert manifests, "no manifest ships the container: the two alerts watch nothing"
    for f in manifests:
        for d in yaml.safe_load_all(f.read_text(encoding="utf-8")):
            if d and "config-reloader" in yaml.safe_dump(d):
                assert d["metadata"]["namespace"] == "monitoring", f
    templates = [f for f in (_REPO / "helm").rglob("templates/**/*") if f.is_file()
                 and re.search(r"name:\s*config-reloader\b", f.read_text(encoding="utf-8"))]
    assert not templates, f"a chart ships config-reloader in any namespace: {templates}"
