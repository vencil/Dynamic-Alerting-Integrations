"""diagnose：Pod 在哪裡，照 scrape 說的（#4763）。

先前 Pod 檢查與 log 都假設 namespace == tenant：N:1（一個租戶跨多個
namespace）或共用 namespace 的租戶會查錯地方。tenant-exporters job 現在從
target 的 namespace 寫 `namespace`（抓取契約 TENANT-NAMESPACE），exporter
健康查詢多依 `namespace`、`pod` 分組：它的列就是告警找到這個租戶 exporter
的地方。exporter 是 MariaDB Pod 的 sidecar 時 `pod` 就是那個 Pod（共用
namespace 裡只看自己的）；`pod` 對不上列出的 MariaDB Pod（exporter 自成一個
Deployment）或沒有 `pod` label 時，只在租戶同名的 namespace 看每一個；
別的 namespace 可能共用，不拿別人的 Pod 頂替，logs 也不讀那裡的
deploy/mariadb。看到的非 Running 狀態不因別的 namespace 沒 Pod 而丟掉。exporter 被抓到的每個 namespace 都要有 Pod，
一個有不能掩蓋另一個沒有。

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
    assert phase == [mock.call("t1", {"ns-x": (), "t1": None})]
    assert doc["pod_namespaces"] == {"namespaces": ["ns-x", "t1"],
                                     "from": diagnose.NAMESPACE_ASSUMED}


@pytest.mark.parametrize("up, err", [([], None), (None, "refused")])
def test_no_exporter_series_looks_where_it_always_did(up, err):
    """沒有列（exporter 沒被抓到）或查詢沒回答：照舊看租戶名，不另外說明。"""
    doc, phase, _ = _run(up, up_err=err)
    assert phase == [mock.call("t1", {"t1": None})]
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
    """`pod` 對不上任何 MariaDB Pod（exporter 自成 Deployment）：在租戶同名
    的 namespace 看每一個——那裡的 MariaDB Pod 都是這個租戶的。"""
    _listing(monkeypatch, [_pod("t1", "m-0"), _pod("t1", "m-1", "Pending")])
    assert diagnose.pod_phase("t1", {"t1": ("exporter-7f",)}) == "Pending"


def test_another_tenants_pod_never_stands_in_for_a_missing_one(monkeypatch):
    """別的 namespace（可能是共用的）裡 `pod` 對不上：不拿別的租戶的 Pod 頂替
    ——sidecar 的 Pod 在抓取後被刪了，b-0 不是 t1 的。"""
    _listing(monkeypatch, [_pod("shared", "b-0")])
    assert diagnose.pod_phase("t1", {"shared": ("a-0",)}) is None
    _listing(monkeypatch, [_pod("shared", "b-0", "Pending")])
    assert diagnose.pod_phase("t1", {"shared": ("a-0",)}) is None


def test_an_exporter_naming_no_pod_takes_none_in_a_shared_namespace(monkeypatch):
    """沒有 `pod` label（抓取設定沒寫）：別的 namespace 裡無從得知哪個是
    t1 的 Pod，b-0 不算——Running 不能掩蓋缺席，Pending 不能誤報給 t1。"""
    for phase in ("Running", "Pending"):
        _listing(monkeypatch, [_pod("shared", "b-0", phase)])
        assert diagnose.pod_phase("t1", {"shared": ()}) is None


def test_a_phase_seen_is_kept_beside_a_namespace_without_pods(monkeypatch):
    """跨叢集：t1/e-0 Pending，west-db 在這個 context 沒有 Pod——Pending
    不能因為另一個 namespace 沒 Pod 而丟掉。"""
    _listing(monkeypatch, [_pod("t1", "e-0", "Pending")])
    assert diagnose.pod_phase("t1", {"t1": ("e-0",), "west-db": ("w-0",)}) == "Pending"


def _two_cluster_check(monkeypatch, listed, *, cluster=None, up=None):
    """check() of t1, declared in east and west; exporters (default) in east
    (t1/e-0) and west (west-db/w-0)."""
    declared = [{"metric": {"tenant": "t1", "pack": "mariadb", "expected_cluster": c},
                 "value": [0, "1"]} for c in ("east", "west")]
    if up is None:
        up = [_row(namespace="t1", pod="e-0", da_cluster="east"),
              _row(namespace="west-db", pod="w-0", da_cluster="west")]

    def fake(_url, query):
        if query.startswith("tenant_expected_exporter"):
            return declared, None
        if "mysql_up{" in query:
            return up, None
        return [], None

    _listing(monkeypatch, listed)
    logs = mock.Mock(return_value="")
    with mock.patch.object(diagnose, "query_prometheus", side_effect=fake), \
            mock.patch.object(diagnose, "mariadb_logs", logs):
        return diagnose.check("t1", PROM, cluster=cluster), logs


def test_with_cluster_only_that_clusters_namespaces_are_looked_in(monkeypatch):
    """#4891／#4884：--cluster east——只在 east 的 namespace 找 Pod；west 的
    namespace 沒被看，列在 pod_check.not_looked_at，phase 照實是 Running。"""
    doc, _ = _two_cluster_check(monkeypatch, [_pod("t1", "e-0")], cluster="east")
    assert doc["pod_check"] == {
        "scope": "current kubectl context only", "cluster": "east", "phase": "Running",
        "not_looked_at": [{"da_cluster": "west", "namespace": "west-db"}]}, doc


def test_with_cluster_a_missing_pod_there_is_the_issue(monkeypatch):
    """叢集已知：該叢集的 namespace 沒有 Pod 就是 `Pod not found`，log 只讀那裡。"""
    doc, logs = _two_cluster_check(monkeypatch, [], cluster="east")
    assert doc["issues"] == ["Pod not found"] and doc["pod_check"]["phase"] is None, doc
    assert logs.call_args.args[1] == {"t1": ("e-0",)}


def test_without_cluster_a_several_cluster_tenants_pods_are_not_taken(monkeypatch):
    """#4884：沒給 --cluster 時不推定目前 context 是哪個叢集——east 的 t1/e-0
    與同名的別人的 Pod 分不開，所以不做 Pod 檢查、不讀 log，明說無法判定。"""
    doc, logs = _two_cluster_check(monkeypatch, [_pod("t1", "e-0", "Pending")])
    assert doc["pod_check"] == {
        "scope": "current kubectl context only", "cluster": None, "phase": None,
        "clusters": ["east", "west"], "note": diagnose.POD_CLUSTER_UNKNOWN}, doc
    assert doc["status"] == "healthy", doc
    logs.assert_not_called()


@pytest.mark.parametrize("cluster", ["north", ""])
def test_a_cluster_that_is_not_the_tenants_is_refused(monkeypatch, cluster):
    """#4884：值對不到租戶的任何 da_cluster（序列與宣告）——rc 2，不猜。"""
    with pytest.raises(diagnose.UnknownClusterError, match="no cluster of tenant"):
        _two_cluster_check(monkeypatch, [], cluster=cluster)


def test_a_declared_cluster_with_no_series_is_accepted(monkeypatch):
    """宣告了、但 exporter 不在（absent）的叢集也是租戶的：正是要查 Pod 的時候。"""
    doc, _ = _two_cluster_check(monkeypatch, [_pod("t1", "m-0")], cluster="west",
                                up=[_row(namespace="t1", pod="e-0", da_cluster="east")])
    assert doc["pod_check"] == {
        "scope": "current kubectl context only", "cluster": "west", "phase": "Running",
        "not_looked_at": [{"da_cluster": "east", "namespace": "t1"}]}, doc


@pytest.mark.parametrize("names", [("m-0",), ()])
def test_a_namespace_with_pods_does_not_hide_one_without(monkeypatch, names):
    """N:1：exporter 在 t1 與 ns-y 都被抓到，t1 的 Pod 不見了——ns-y 的
    Running 不能讓它讀成 Running。"""
    _listing(monkeypatch, [_pod("ns-y", "m-1")])
    assert diagnose.pod_phase("t1", {"t1": names, "ns-y": ("m-1",)}) is None


def test_the_assumed_own_namespace_may_be_empty_beside_others(monkeypatch):
    """租戶同名 namespace 只是假設的（有列不帶 namespace）：沒 Pod 不算缺。"""
    _listing(monkeypatch, [_pod("ns-x", "m-0")])
    assert diagnose.pod_phase("t1", {"ns-x": ("m-0",), "t1": None}) == "Running"
    assert diagnose.pod_phase("t1", {"t1": None}) is None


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
    diagnose.mariadb_logs("t1", {"ns-x": ("m-0",), "ns-y": ("exporter-7f",), "ns-z": (),
                               "t1": None})
    # deploy/mariadb 只在租戶同名的 namespace：別處的可能是別的租戶的，
    # 它的 ERROR 行不能進到 t1 的 recent_logs
    assert seen == [("ns-x", "pod/m-0"), ("t1", "deploy/mariadb")]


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
