"""diagnose：exporter 健康逐叢集判定（ADR-401 §契約 第 6 點，#1200）。

先前的查詢是 `min by(tenant) (mysql_up{…})`：租戶宣告 `mariadb@east`、
`mariadb@west`，east 完全沒有序列、west 是 1 時回 `healthy`——同一時間
TenantExporterAbsent 正對 east 告警；east 是 0 時只說 DOWN，不說哪個叢集。

判定規則照告警的（_lib_exporter_presence.absent_expr），不另立一套：

* 宣告了叢集：該叢集沒有帶自己 `da_cluster` 的 `mysql_up` 就是缺席；
  但一條**不帶** `da_cluster` 的序列對每個宣告的叢集都算存在。
* 沒宣告叢集：任何一個叢集有序列就算存在（行為不變）。

本工具的 Pod／exporter 檢查只涵蓋 mariadb 一種，所以鏡像的是告警對 mariadb
（`mysql_up`）的判定。
"""
from __future__ import annotations

import sys
from unittest import mock

import pytest

import _lib_cluster_identity  # noqa: E402
import _lib_exporter_presence  # noqa: E402
import _lib_tenant_read  # noqa: E402
import batch_diagnose  # noqa: E402
import diagnose  # noqa: E402

PROM = "http://prom:9090"
DOWN = "Exporter reports DOWN (mysql_up!=1)"


def _declared(*clusters):
    """tenant_expected_exporter 的回應：沒給叢集就是只寫種類的那一條。"""
    if not clusters:
        return [{"metric": {"tenant": "t1", "pack": "mariadb"}, "value": [0, "1"]}]
    return [{"metric": {"tenant": "t1", "pack": "mariadb", "expected_cluster": c},
             "value": [0, "1"]} for c in clusters]


def _up(**by_cluster):
    """健康查詢的回應：`_up(east="1")`；key `none` 是不帶 da_cluster 的那一條。"""
    rows = []
    for cluster, value in by_cluster.items():
        metric = {"tenant": "t1", "namespace": "t1"}  # the scrape writes it (#4763)
        if cluster != "none":
            metric["da_cluster"] = cluster
        rows.append({"metric": metric, "value": [0, value]})
    return rows


def _run(declared, up, *, pod="Running", maintenance=(), silent=(), cluster=None):
    """跑一次 check()；回 (文件, 送出的查詢)。"""
    asked = []

    def fake(_url, query):
        asked.append(query)
        if query.startswith("tenant_expected_exporter"):
            return declared, None
        if "mysql_up{" in query:
            return up, None
        if query.startswith("user_state_filter"):
            return list(maintenance), None
        if query.startswith("user_silent_mode"):
            return list(silent), None
        raise AssertionError(f"unexpected query: {query}")

    with mock.patch.object(diagnose, "query_prometheus", side_effect=fake), \
            mock.patch.object(diagnose, "pod_phase", return_value=pod), \
            mock.patch.object(diagnose, "mariadb_logs", return_value=""):
        return diagnose.check("t1", PROM, cluster=cluster), asked


# ── 重現的兩個案例 ────────────────────────────────────────────────


def test_a_declared_cluster_with_no_series_is_absent_not_healthy():
    doc, _ = _run(_declared("east", "west"), _up(west="1"))
    assert doc["status"] == "error", doc
    assert doc["issues"] == ["Exporter absent in east"], doc
    assert diagnose.exit_code(doc) == 1   # 與 exporter DOWN 同級
    assert doc["exporter_clusters"] == [
        {"cluster": "east", "declared": True, "state": "absent"},
        {"cluster": "west", "declared": True, "state": "up"}], doc


def test_a_down_exporter_names_its_cluster():
    doc, _ = _run(_declared("east", "west"), _up(east="0", west="1"))
    assert doc["issues"] == ["Exporter reports DOWN in east (mysql_up!=1)"], doc
    assert diagnose.exit_code(doc) == 1
    assert [e["state"] for e in doc["exporter_clusters"]] == ["down", "up"], doc


def test_several_down_clusters_are_all_named_without_a_declaration():
    """沒宣告也一樣：序列帶 da_cluster，DOWN 就點名。"""
    doc, _ = _run(_declared(), _up(east="0", north="1", west="0"))
    assert doc["issues"] == ["Exporter reports DOWN in east, west (mysql_up!=1)"], doc


# ── 與告警同一條規則 ──────────────────────────────────────────────


def test_an_unlabelled_series_counts_for_every_declared_cluster():
    """自己抓 exporter 的 Prometheus 序列上沒有 da_cluster：`kind@cluster` 在那裡
    讀成只寫種類，不對每個宣告的叢集報缺席（告警的第二個 `unless`）。"""
    doc, _ = _run(_declared("east", "west"), _up(none="1"))
    assert doc["status"] == "healthy", doc
    assert doc["exporter_clusters"] == [
        {"cluster": None, "declared": False, "state": "up"},
        {"cluster": "east", "declared": True, "state": "unlabelled"},
        {"cluster": "west", "declared": True, "state": "unlabelled"}], doc


def test_no_declaration_and_one_cluster_missing_is_unchanged():
    """沒宣告叢集：至少一個叢集有序列就算存在；一個叢集、沒宣告 ⇒ 文件不多欄位。"""
    doc, _ = _run(_declared(), _up(west="1"))
    assert doc == {"status": "healthy", "tenant": "t1"}, doc


def test_declared_clusters_and_nothing_answering_names_each_cluster():
    doc, _ = _run(_declared("east", "west"), [])
    assert doc["issues"] == ["Exporter absent in east", "Exporter absent in west"], doc


def test_federated_copies_of_one_declaration_are_one_cluster():
    """同一條宣告經兩個 edge federate 上來是兩條序列（各帶該 edge 的 da_cluster）；
    宣告的叢集讀 expected_cluster，不讀那個 da_cluster。"""
    rows = [{"metric": {"tenant": "t1", "pack": "mariadb", "expected_cluster": "east",
                        "da_cluster": via}, "value": [0, "1"]} for via in ("east", "west")]
    doc, _ = _run(rows, _up(east="1", west="1"))
    assert doc["status"] == "healthy", doc
    assert doc["exporter_clusters"] == [
        {"cluster": "east", "declared": True, "state": "up"},
        {"cluster": "west", "declared": False, "state": "up"}], doc


def test_another_kinds_clusters_are_not_mariadbs():
    """`redis@north` 不是 mariadb 的宣告：不會多出一個缺席的 north。"""
    rows = _declared() + [{"metric": {"tenant": "t1", "pack": "redis",
                                      "expected_cluster": "north"}, "value": [0, "1"]}]
    doc, _ = _run(rows, _up(none="1"))
    assert doc == {"status": "healthy", "tenant": "t1"}, doc


# ── 兩個叢集都正常 ────────────────────────────────────────────────


@pytest.mark.parametrize("declared", [_declared("east", "west"), _declared()])
def test_two_clusters_up_is_healthy_and_lists_both(declared):
    doc, _ = _run(declared, _up(east="1", west="1"))
    assert doc["status"] == "healthy" and "issues" not in doc, doc
    assert [(e["cluster"], e["state"]) for e in doc["exporter_clusters"]] == [
        ("east", "up"), ("west", "up")], doc


# ── 單一 Prometheus：逐位元組不變 ─────────────────────────────────


@pytest.mark.parametrize("up,want", [
    (_up(none="1"), {"status": "healthy", "tenant": "t1"}),
    (_up(none="0"), {"status": "error", "tenant": "t1", "issues": [DOWN], "recent_logs": []}),
    ([], {"status": "error", "tenant": "t1", "issues": [DOWN], "recent_logs": []}),
    # 舊替身的列沒有 `metric`：同樣是那一條不帶叢集的序列。
    ([{"value": [0, "1"]}], {"status": "healthy", "tenant": "t1"}),
])
def test_a_single_prometheus_reads_as_before(up, want):
    doc, _ = _run(_declared(), up)
    assert doc == want, doc
    assert diagnose.exit_code(doc) == (0 if want["status"] == "healthy" else 1)


def test_the_health_query_is_per_cluster():
    _, asked = _run(_declared(), _up(none="1"))
    assert asked[1] == ('min by(tenant, namespace, pod, da_cluster) '
                        + _lib_tenant_read.read_of_tenant("mysql_up", "t1")), asked


# ── Pod 檢查：只看目前的 kubectl context ──────────────────────────


_UNKNOWN = {"scope": "current kubectl context only", "cluster": None, "phase": None,
            "clusters": ["east", "west"], "note": diagnose.POD_CLUSTER_UNKNOWN}


@pytest.mark.parametrize("declared,up", [
    (_declared("east", "west"), _up(east="1", west="1")),
    (_declared(), _up(east="1", west="1")),          # 沒宣告，但序列來自兩個叢集
    (_declared("east", "west"), _up(none="1")),      # 宣告了兩個叢集，序列不帶叢集
])
@pytest.mark.parametrize("pod", ["Running", "Pending", None])
def test_without_cluster_a_tenant_in_two_clusters_gets_no_pod_check(declared, up, pod):
    """#4884：跨叢集的租戶，沒給 --cluster 時目前 context 是哪個叢集判不出來
    ——不拿任何 Pod 當它的（同名 namespace 裡同名的 Pod 可能是別的租戶的），
    Pod 狀態不列入 issues，文件明說無法判定與怎麼指定。"""
    doc, _ = _run(declared, up, pod=pod)
    assert doc["status"] == "healthy", doc
    assert doc["pod_check"] == _UNKNOWN, doc


def test_with_cluster_the_pod_check_is_made_there():
    doc, _ = _run(_declared("east", "west"), _up(east="1", west="1"), pod="Pending",
                  cluster="east")
    assert doc["issues"] == ["Pod status is Pending"], doc
    assert doc["pod_check"]["cluster"] == "east" and doc["pod_check"]["phase"] == "Pending", doc
    doc, _ = _run(_declared("east", "west"), _up(east="1", west="1"), pod=None, cluster="east")
    assert doc["issues"] == ["Pod not found"], doc


def test_a_cluster_that_is_not_the_tenants_exits_2():
    with pytest.raises(diagnose.UnknownClusterError):
        _run(_declared("east", "west"), _up(east="1", west="1"), cluster="north")
    with pytest.raises(diagnose.UnknownClusterError):   # rows without any da_cluster
        _run(_declared(), _up(none="1"), cluster="east")


def test_an_unknown_cluster_through_the_cli_is_exit_2_with_stdout_empty(monkeypatch, capsys):
    """文件的契約走 CLI 入口量：結束碼 2、stdout 空、stderr 一行——不是 check() 丟例外而已。"""
    import _lib_exitcodes

    def fake(_url, query):
        if query.startswith("tenant_expected_exporter"):
            return _declared("east", "west"), None
        if "mysql_up{" in query:
            return _up(east="1", west="1"), None
        return [], None

    monkeypatch.setattr(diagnose, "query_prometheus", fake)
    monkeypatch.setattr(diagnose, "kubectl_list", mock.Mock(side_effect=AssertionError("no kubectl")))
    monkeypatch.setattr(sys, "argv", ["diagnose", "t1", "--prometheus", PROM, "--cluster", "north"])
    with pytest.raises(SystemExit) as exc:
        _lib_exitcodes.run(diagnose.main)
    out, err = capsys.readouterr()
    assert exc.value.code == 2
    assert out == ""
    assert len(err.strip().splitlines()) == 1 and "north" in err


@pytest.mark.parametrize("declared,up", [
    (_declared(), _up(none="1")),            # 單一 Prometheus
    (_declared("east"), _up(none="1")),      # 只宣告一個叢集，序列不帶叢集
    (_declared("east"), _up(east="1")),      # 只宣告一個叢集，序列就是它的
    (_declared(), _up(east="1")),            # 沒宣告，只有一個叢集的序列
    (_declared("east"), _up(none="1", east="1")),   # 不帶叢集的那條不是第二個叢集
])
def test_pod_not_found_is_the_issue_it_was_unless_the_tenant_is_in_two_clusters(declared, up):
    """放寬只在租戶確實跨叢集時：兩個以上不同的宣告叢集，或帶 da_cluster 的序列來自
    兩個以上的叢集。只宣告一個叢集的租戶，Pod 不見仍是 `Pod not found`、rc 1
    （第一版把「有任何逐叢集宣告」都算跨叢集，這類租戶因此被報成 healthy）。"""
    doc, _ = _run(declared, up, pod=None)
    assert (doc["status"], doc["issues"]) == ("error", ["Pod not found"]), doc
    assert diagnose.exit_code(doc) == 1
    assert "pod_check" not in doc, doc


def test_pod_not_found_is_softened_for_rows_from_two_clusters_without_a_declaration():
    doc, _ = _run(_declared(), _up(east="1", west="1"), pod=None)
    assert doc["status"] == "healthy" and doc["pod_check"]["phase"] is None, doc


def test_a_failed_health_query_keeps_the_scope_note_for_a_declared_tenant():
    """健康查詢失敗時叢集數不明；有逐叢集宣告就已經知道租戶跨叢集。"""
    def fake(_url, query):
        if query.startswith("tenant_expected_exporter"):
            return _declared("east", "west"), None
        if "mysql_up{" in query:
            return None, "connection refused"
        return [], None
    with mock.patch.object(diagnose, "query_prometheus", side_effect=fake), \
            mock.patch.object(diagnose, "pod_phase", return_value=None), \
            mock.patch.object(diagnose, "mariadb_logs", return_value=""):
        doc = diagnose.check("t1", PROM)
    assert doc["issues"] == [f"Prometheus query failed ({PROM})"], doc
    assert diagnose.exit_code(doc) == 2
    assert doc["pod_check"]["phase"] is None and "exporter_clusters" not in doc, doc


# ── 維護／靜音：federate 上來的多條副本不改變判定 ─────────────────


def _copies(metric):
    return [{"metric": {**metric, "tenant": "t1", "da_cluster": c}, "value": [0, "1"]}
            for c in ("east", "west")]


def test_federated_copies_of_the_maintenance_series_read_as_one():
    one, _ = _run(_declared(), _up(none="1"),
                  maintenance=[{"metric": {"tenant": "t1", "filter": "maintenance"},
                                "value": [0, "1"]}])
    many, _ = _run(_declared(), _up(none="1"), maintenance=_copies({"filter": "maintenance"}))
    assert many == one == {"status": "healthy", "tenant": "t1",
                           "operational_mode": "maintenance"}


@pytest.mark.parametrize("severities,mode", [
    (["warning"], "silent:warning"),
    (["warning", "critical"], "silent:all"),
])
def test_federated_copies_of_the_silent_series_read_as_one(severities, mode):
    single = [{"metric": {"tenant": "t1", "target_severity": s}, "value": [0, "1"]}
              for s in severities]
    copies = [row for s in severities for row in _copies({"target_severity": s})]
    one, _ = _run(_declared(), _up(none="1"), silent=single)
    many, _ = _run(_declared(), _up(none="1"), silent=copies)
    assert many == one == {"status": "healthy", "tenant": "t1", "operational_mode": mode}


# ── 與告警共用的名字；batch-diagnose ──────────────────────────────


def test_the_names_are_the_alerts_own():
    """da-tools 映像不帶 _lib_exporter_presence，所以 diagnose 自己寫這兩個名字；
    這裡把它們釘在告警用的那一份上。"""
    assert diagnose.EXPECTED_CLUSTER_LABEL == _lib_exporter_presence.EXPECTED_CLUSTER_LABEL
    assert _lib_exporter_presence.pack_presence(diagnose.MARIADB_KIND) == (
        diagnose.MARIADB_PRESENCE_METRIC,)
    assert diagnose.CLUSTER_IDENTITY_LABEL is _lib_cluster_identity.CLUSTER_IDENTITY_LABEL
    assert _lib_exporter_presence.CLUSTER_LABEL == diagnose.CLUSTER_IDENTITY_LABEL


def test_the_health_query_reads_what_the_alert_reads():
    """一個租戶的查詢是告警那個讀法的兩半各加上這個租戶，不是另一份近似的選擇器：
    告警認得的 exporter（不論哪個 job 抓的），diagnose 也要看得到。"""
    alerts = _lib_exporter_presence.selector(diagnose.MARIADB_PRESENCE_METRIC)
    asked = diagnose.up_query("t1")
    join = _lib_tenant_read.NAMESPACE_JOIN
    metric = diagnose.MARIADB_PRESENCE_METRIC
    unnamed = _lib_tenant_read.unnamed_selector(metric)
    # One tenant is picked first, so what the platform's job reads as another's is left out by name.
    asked = asked.replace(f"or {_lib_tenant_read.unshadowed(unnamed, metric)}",
                          f"or on(namespace, da_cluster, instance) {unnamed}")
    assert asked.replace(f'{join}{{tenant="t1"}}', join).replace('tenant="t1"', 'tenant!=""') == (
        f"min by(tenant, namespace, pod, da_cluster) {alerts}")
    assert diagnose._BATCHED[diagnose.up_query] == f"min by(tenant, namespace, pod, da_cluster) {alerts}"


def test_batch_diagnose_counts_an_absent_cluster_as_an_issue():
    absent, _ = _run(_declared("east", "west"), _up(west="1"))
    healthy, _ = _run(_declared("east", "west"), _up(east="1", west="1"))
    healthy["tenant"] = "t2"
    report = batch_diagnose.generate_report([absent, healthy], PROM)
    assert (report["issue_count"], report["healthy_count"]) == (1, 1), report
    assert report["tenants"]["t1"]["exporter_clusters"][0]["state"] == "absent"
    assert report["tenants"]["t2"]["pod_check"]["scope"] == "current kubectl context only"
    assert batch_diagnose.batch_exit_code([absent, healthy]) == 1


def test_batch_suggestion_for_a_named_cluster_points_at_that_clusters_context():
    """`kubectl logs` 不帶 context 查的是目前的叢集——可能正是健康的那個。"""
    absent, _ = _run(_declared("east", "west"), _up(west="1"))
    down, _ = _run(_declared("east", "west"), _up(east="1", west="0"))
    down["tenant"] = "t2"
    plain, _ = _run(_declared(), _up(none="0"))
    plain["tenant"] = "t3"
    recs = batch_diagnose.generate_report([absent, down, plain], PROM)["recommendations"]
    assert recs == [
        "t1: Check exporter in cluster east — run against that cluster's kubectl context: "
        "kubectl --context <east> logs -n t1 deploy/mariadb -c exporter --tail=20",
        "t2: Check exporter in cluster west — run against that cluster's kubectl context: "
        "kubectl --context <west> logs -n t2 deploy/mariadb -c exporter --tail=20",
        "t3: Check exporter — kubectl logs -n t3 deploy/mariadb -c exporter --tail=20"], recs


def test_batch_text_report_shows_the_pod_check_not_made(capsys):
    """#4884：跨叢集、沒給 --cluster 的租戶在文字報告裡不能只是一行 `+ t1`：
    要看得到 Pod 檢查沒有做、怎麼做。單叢集的租戶不多這一行。"""
    several, _ = _run(_declared("east", "west"), _up(east="1", west="1"))
    with_issue, _ = _run(_declared("east", "west"), _up(west="1"))
    with_issue["tenant"] = "t2"
    single, _ = _run(_declared("east"), _up(east="1"))
    single["tenant"] = "t3"
    batch_diagnose.print_text_report(
        batch_diagnose.generate_report([several, with_issue, single], PROM))
    lines = capsys.readouterr().out.splitlines()
    note = batch_diagnose.POD_CHECK_NOTE
    following = {name: lines[i + 1] for i, line in enumerate(lines)
                 for name in ("t1", "t2", "t3")
                 if line.startswith((f"    + {name}", f"    - {name}"))}
    assert following["t1"] == following["t2"] == note, lines
    assert lines.count(note) == 2, lines
