"""diagnose：Pod 在哪裡，照 scrape 說的（#4763）。

先前 Pod 檢查與 log 都假設 namespace == tenant：N:1（一個租戶跨多個
namespace）或共用 namespace 的租戶會查錯地方。tenant-exporters job 現在從
target 的 namespace 寫 `namespace`（抓取契約 TENANT-NAMESPACE），exporter
健康查詢多依 `namespace`、`pod` 分組：它的列就是告警找到這個租戶 exporter
的地方。exporter 是 MariaDB Pod 的 sidecar 時 `pod` 就是那個 Pod（共用
namespace 裡只看自己的）；`pod` 對不上列出的 MariaDB Pod（exporter 自成一個
Deployment）時看該 namespace 的每一個。

列沒有 `namespace`（契約之前寫的 scrape job）時，退回租戶名，並在文件
`pod_namespaces` 寫明是假設的；沒有任何列（exporter 沒被抓到）時照舊看
租戶名，不另外說明。只看租戶名、而且 scrape 也這麼說時，文件與先前相同。
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

import pytest

_TOOLS = Path(__file__).resolve().parents[2] / "scripts" / "tools"
sys.path.insert(0, str(_TOOLS))
sys.path.insert(0, str(_TOOLS / "ops"))
import diagnose  # noqa: E402

PROM = "http://prom:9090"
_DECLARED = [{"metric": {"tenant": "t1", "pack": "mariadb"}, "value": [0, "1"]}]


def _row(value="1", **labels):
    return {"metric": {"tenant": "t1", **labels}, "value": [0, value]}


def _pod(ns, name, phase="Running"):
    return {"metadata": {"namespace": ns, "name": name}, "status": {"phase": phase}}


def _run(up, *, up_err=None):
    """跑一次 check()；回 (文件, pod_phase 的呼叫, mariadb_logs 的呼叫)。"""
    def fake(_url, query):
        if query.startswith("tenant_expected_exporter"):
            return _DECLARED, None
        if "mysql_up{" in query:
            return (None, up_err) if up_err else (up, None)
        return [], None

    with mock.patch.object(diagnose, "query_prometheus", side_effect=fake), \
            mock.patch.object(diagnose, "pod_phase", return_value=None) as phase, \
            mock.patch.object(diagnose, "mariadb_logs", return_value="") as logs:
        doc = diagnose.check("t1", PROM)
    return doc, phase.call_args_list, logs.call_args_list


def test_an_n_to_1_tenant_is_looked_for_in_each_of_its_namespaces():
    doc, phase, logs = _run([_row("0", namespace="ns-x", pod="m-0"),
                             _row("0", namespace="ns-y", pod="m-1")])
    where = {"ns-x": ("m-0",), "ns-y": ("m-1",)}
    assert phase == [mock.call("t1", where)] and logs == [mock.call("t1", where)]
    assert doc["pod_namespaces"] == {"namespaces": ["ns-x", "ns-y"], "from": "scrape"}


def test_the_tenants_own_namespace_reads_as_before():
    doc, phase, _ = _run([_row("0", namespace="t1", pod="m-0")])
    assert phase == [mock.call("t1", {"t1": ("m-0",)})]
    assert "pod_namespaces" not in doc


def test_a_series_without_namespace_falls_back_and_says_so():
    """契約之前寫的 scrape job：退回租戶名，並寫明是假設的。"""
    doc, phase, _ = _run([_row("0", namespace="ns-x"), _row("0")])
    assert phase == [mock.call("t1", {"ns-x": (), "t1": ()})]
    assert doc["pod_namespaces"] == {"namespaces": ["ns-x", "t1"],
                                     "from": diagnose.NAMESPACE_ASSUMED}


@pytest.mark.parametrize("up, err", [([], None), (None, "refused")])
def test_no_exporter_series_looks_where_it_always_did(up, err):
    """沒有列（exporter 沒被抓到）或查詢沒回答：照舊看租戶名，不另外說明。"""
    doc, phase, _ = _run(up, up_err=err)
    assert phase == [mock.call("t1", {"t1": ()})]
    assert "pod_namespaces" not in doc


def _listing(monkeypatch, pods):
    monkeypatch.setattr(diagnose, "kubectl_list",
                        lambda kind, namespace=None, **kw: [
                            p for p in pods if p["metadata"]["namespace"] == namespace])


def test_in_a_shared_namespace_only_the_tenants_own_pods_count(monkeypatch):
    """sidecar：`pod` 是 MariaDB Pod 本身——別的租戶在同一個 namespace 的
    Pod 不算，它 Pending 也不影響這個租戶。"""
    _listing(monkeypatch, [_pod("shared", "a-0"), _pod("shared", "b-0", "Pending")])
    assert diagnose.pod_phase("t1", {"shared": ("a-0",)}) == "Running"
    assert diagnose.pod_phase("t2", {"shared": ("b-0",)}) == "Pending"


def test_an_exporter_of_its_own_deployment_reads_every_pod_there(monkeypatch):
    """`pod` 對不上任何 MariaDB Pod：看那個 namespace 的每一個。"""
    _listing(monkeypatch, [_pod("ns-x", "m-0"), _pod("ns-x", "m-1", "Pending")])
    assert diagnose.pod_phase("t1", {"ns-x": ("exporter-7f",)}) == "Pending"


def test_pod_phase_is_running_only_when_every_pod_is(monkeypatch):
    _listing(monkeypatch, [_pod("ns-x", "m-0"), _pod("ns-y", "m-1", "Failed")])
    assert diagnose.pod_phase("t1", {"ns-x": ("m-0",)}) == "Running"
    assert diagnose.pod_phase("t1", {"ns-x": ("m-0",), "ns-y": ("m-1",)}) == "Failed"
    assert diagnose.pod_phase("t1", {"ns-z": ()}) is None


def test_logs_are_the_named_pods_else_the_deployment(monkeypatch):
    _listing(monkeypatch, [_pod("ns-x", "m-0")])
    seen = []
    monkeypatch.setattr(diagnose, "kubectl_logs",
                        lambda ns, target, **kw: seen.append((ns, target)) or "")
    diagnose.mariadb_logs("t1", {"ns-x": ("m-0",), "ns-y": ("exporter-7f",), "ns-z": ()})
    assert seen == [("ns-x", "pod/m-0"), ("ns-y", "deploy/mariadb"), ("ns-z", "deploy/mariadb")]


def test_the_batched_pod_list_answers_any_namespace(monkeypatch):
    """batch-diagnose 一次列出所有 namespace 的 Pod：先前以租戶名分組，
    不叫租戶名的 namespace 的 Pod 被丟掉。"""
    listed = [_pod("ns-x", "m-0", "Pending"), _pod("t2", "m-0")]

    def fake_query(_url, query):
        if query.startswith("tenant_expected_exporter"):
            return _DECLARED, None
        return [], None
    monkeypatch.setattr(diagnose, "query_prometheus", fake_query)
    monkeypatch.setattr(diagnose, "kubectl_list", lambda *a, **k: listed)
    answers = diagnose.prefetch_answers(["t1", "t2"], PROM)
    assert set(answers.pods) == {"ns-x", "t2"}
    with diagnose.answering(answers):
        assert diagnose.pod_phase("t1", {"ns-x": ("m-0",)}) == "Pending"
        assert diagnose.pod_phase("t2") == "Running"


def test_the_health_query_groups_by_where_the_exporter_is():
    assert diagnose.up_query("t1") == ('min by(tenant, namespace, pod, da_cluster) '
                                       '(mysql_up{job="tenant-exporters",tenant="t1"})')
