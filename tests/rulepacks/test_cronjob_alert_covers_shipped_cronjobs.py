"""CronJobLastRunFailed 涵蓋本專案出貨的每一個 CronJob，不論裝在哪個 namespace（#3802）。

規則以名稱點名 chart 附的 CronJob（`kube_job_owner{owner_name=…}`），那份名單是
手寫的；這裡讓它不會落後 chart：渲染每個 chart 的全部組合（預設值＋每個
`values-*.yaml`＋`ci/*.yaml`）到 `monitoring` 以外的 namespace，每個渲染出來的
CronJob 都必須在規則的選擇器裡。選擇器取自 da-read 的解析樹，不跑 promtool：Python Tests
沒有 promtool，跑它的測試在那裡只會 skip。規則怎麼響由
`platform-cronjob-failure_test.yaml` 釘住。

防空轉：`helm/*/templates` 裡寫著 `kind: CronJob` 的 chart，必須真的渲染出至少一個。

另一半釘住 ConfigReloader* 兩條為什麼可以只看 `monitoring`：帶 `config-reloader`
容器的只有固定裝在 `monitoring` 的 manifest，沒有 chart 附它。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "tests" / "helm"))

import _helm  # noqa: E402
import _lib_consumer_read  # noqa: E402
from _render_baseline import baseline_args  # noqa: E402

_CHARTS = sorted(p.parent for p in (_REPO / "helm").glob("*/Chart.yaml"))
_ELSEWHERE = "somewhere-else"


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


def _owner_selectors() -> list[dict[str, tuple[str, str]]]:
    """The matchers of every kube_job_owner selector of CronJobLastRunFailed,
    `{label: (operator, value)}`, off Prometheus' parse tree."""
    doc = yaml.safe_load((_REPO / "rule-packs" / "rule-pack-platform.yaml").read_text(encoding="utf-8"))
    exprs = [r["expr"] for g in doc["groups"] for r in g["rules"]
             if r.get("alert") == "CronJobLastRunFailed"]
    assert len(exprs) == 1
    tree = _lib_consumer_read.promql_shape_each(exprs, raise_refused=True)[0]
    selectors = [{m["name"]: (m["type"], m["value"]) for m in node["matchers"]}
                 for node in _lib_consumer_read.shape_nodes(tree) if node["kind"] == "selector"]
    return [s for s in selectors if s["__name__"] == ("=", "kube_job_owner")]


@pytest.mark.needs_helm
@pytest.mark.usefixtures("da_read_env")
def test_every_shipped_cronjob_is_alerted_on_wherever_it_is_installed():
    """兩邊的比較各有一份 `kube_job_owner` 選擇器，每一邊都要：`monitoring` 的全部，
    加上每個出貨的 CronJob 各一條、不限 namespace，此外沒有別的。"""
    names: set[str] = set()
    for chart in (c for c in _CHARTS if _ships_cronjob(c)):
        found = {d["metadata"]["name"] for d in _renders(chart) if d.get("kind") == "CronJob"}
        assert found, (f"{chart.name} has a CronJob template no render reaches: add a "
                       "ci/*.yaml or values-*.yaml that switches it on")
        names |= found
    assert names, "no chart ships a CronJob: drop the name from the rule and this test"

    base = {"__name__": ("=", "kube_job_owner"), "owner_kind": ("=", "CronJob")}
    side = [{**base, "namespace": ("=", "monitoring")},
            *({**base, "owner_name": ("=", n)} for n in sorted(names))]
    got = _owner_selectors()
    assert sorted(got, key=repr) == sorted(side * 2, key=repr), (
        f"shipped CronJobs: {sorted(names)}. Each side of CronJobLastRunFailed "
        "(rule-packs/rule-pack-platform.yaml) must select kube_job_owner of "
        f"namespace=\"monitoring\" and of each of them by owner_name; it has {got}")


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
