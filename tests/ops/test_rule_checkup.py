"""`da-tools onboard` 的規則體檢（ADR-112 步驟 1）：能不能共用、規則本身的錯誤。

規則的寫法取自 CloudNativePG `cluster` chart 的已知問題，改成假的指標名。"""
from __future__ import annotations

import csv
import json
import sys

import pytest
import yaml

import _rule_checkup as rc
import onboard_platform
from _lib_consumer_read import promql_shape
from onboard_platform import analyze_rule_files

NS = "namespace"


def _tree(expr):
    return promql_shape([expr])[0]


def _install(ns, name="db", extra=()):
    """一個租戶裝一份 chart 會產生的 PrometheusRule。"""
    rules = [
        {"alert": "HighConn", "for": "5m", "labels": {"severity": "warning"},
         "expr": f'sum by (pod) (conn{{namespace="{ns}", pod=~"{name}-[0-9]+$"}}) > 80'},
        {"alert": "Offline", "for": "5m", "labels": {"severity": "critical"},
         "expr": f'(count(up{{namespace="{ns}", pod=~"{name}-[0-9]+$"}}) or on() vector(0)) == 0'},
        # 漏了租戶條件，標籤卻寫自己
        {"alert": "SubErrors", "labels": {"severity": "warning", "namespace": ns},
         "expr": "max by (namespace, job) (increase(sub_errors[5m])) > 0"},
        *extra,
    ]
    return {"apiVersion": "monitoring.coreos.com/v1", "kind": "PrometheusRule",
            "metadata": {"name": f"{name}-alerts", "namespace": ns},
            "spec": {"groups": [{"name": f"{ns}/{name}", "rules": rules}]}}


def _checkup(tmp_path, *docs, label=NS):
    path = tmp_path / "rendered.yaml"
    path.write_text(yaml.safe_dump_all(docs), encoding="utf-8")
    _, _, summary = analyze_rule_files([str(path)], label, lambda _m: {})
    assert not summary["errors"], summary["errors"]
    report = summary["checkup"]
    return ({k["alerts"][0]: k for k in report["kinds"]},
            {(f["check"], f["alert"]): f for f in report["findings"]}, summary)


def test_copies_of_a_chart_are_one_shared_rule_each(tmp_path):
    kinds, findings, summary = _checkup(tmp_path, *(_install(f"ns-{i}") for i in range(5)))
    assert {n: (k["shared"], k["rules"], k["tenants"]) for n, k in kinds.items()} == {
        "HighConn": (rc.SHARED, 5, 5), "Offline": (rc.SHARED, 5, 5),
        "SubErrors": (rc.FIX_FIRST, 5, 5)}
    assert list(findings) == [(rc.READS_EVERY_TENANT, "SubErrors")]
    said = findings[(rc.READS_EVERY_TENANT, "SubErrors")]
    assert said["copies"] == 5 and said["tenants"] == "ns-0, ns-1, ns-2 and 2 more"
    assert summary["alert_patterns"]["not_compared"] == 0


def test_two_alerts_that_are_the_same_are_a_duplicate(tmp_path):
    same = [{"alert": n, "labels": {"severity": "warning"}, "expr": 'max(lag{namespace="ns-1"}) > 1'}
            for n in ("LagHigh", "LagWarning")]
    other = {"alert": "LagCritical", "labels": {"severity": "critical"},
             "expr": 'max(lag{namespace="ns-1"}) > 1'}
    _, findings, _ = _checkup(tmp_path, _install("ns-1", extra=[*same, other]))
    assert [a for c, a in findings if c == rc.DUPLICATE] == ["LagHigh = LagWarning"]


def test_two_installs_in_one_namespace_are_not_shared(tmp_path):
    kinds, findings, _ = _checkup(tmp_path, _install("ns-1", "db2"), _install("ns-1"))
    assert findings[(rc.SEVERAL_INSTALLS, "")]["tenants"] == "ns-1"
    assert kinds["HighConn"]["shared"] == rc.BY_HAND
    # 別的租戶只裝一份，那一種仍然可以共用。
    kinds, _, _ = _checkup(tmp_path, _install("ns-1", "db2"), _install("ns-1"), _install("ns-2"))
    assert kinds["HighConn"]["shared"] == rc.SHARED
    # 同一個告警名在同一份裡寫兩個嚴重度，不是裝了兩份。
    twice = {"alert": "HighConn", "labels": {"severity": "critical"},
             "expr": 'sum by (pod) (conn{namespace="ns-1"}) > 95'}
    _, findings, _ = _checkup(tmp_path, _install("ns-1", extra=[twice]))
    assert (rc.SEVERAL_INSTALLS, "") not in findings


def test_severities_in_objects_of_their_own_are_one_install(tmp_path):
    def one(severity, n):
        doc = _install("ns-1")
        doc["metadata"]["name"] = severity
        doc["spec"]["groups"][0]["rules"] = [
            {"alert": "A", "labels": {"severity": severity}, "expr": f'x{{namespace="ns-1"}} > {n}'}]
        return doc
    kinds, findings, _ = _checkup(tmp_path, one("warning", 1), one("critical", 2))
    assert not findings and kinds["A"]["shared"] == rc.SHARED


@pytest.mark.parametrize("expr, said", [
    ("vector(1)", False),                        # 不讀任何資料
    ('x{namespace!=""} > 0', True), ('x{namespace=~".+"} > 0', True),
    ('x{namespace=~"ns-1-.*"} > 0', False),      # 一個租戶的好幾個 namespace
])
def test_copies_that_say_they_are_one_tenants(tmp_path, expr, said):
    def one(ns):
        doc = _install(ns)
        doc["spec"]["groups"][0]["rules"] = [
            {"alert": "A", "labels": {"severity": "warning", "namespace": ns}, "expr": expr}]
        return doc
    kinds, findings, _ = _checkup(tmp_path, one("ns-1"), one("ns-2"))
    assert ((rc.READS_EVERY_TENANT, "A") in findings) is said
    assert bool(kinds) is said


def test_install_names_in_the_conditions_make_more_kinds(tmp_path):
    _, findings, _ = _checkup(tmp_path, _install("ns-1", "a"), _install("ns-2", "b"))
    said = findings[(rc.SEVERAL_KINDS, "HighConn")]
    assert said["detail"] == "2 kinds, not one: the value of `pod` differs between tenants"
    assert said["copies"] == 2
    one = {"alert": "X", "labels": {"severity": "warning"}}
    _, findings, _ = _checkup(
        tmp_path, _install("ns-1", extra=[{**one, "expr": 'x{namespace="ns-1"} > 1 or y > 2'}]),
        _install("ns-2", extra=[{**one, "expr": 'x{namespace="ns-2"} > 1 or y > 3'}]))
    assert "a number in it" in findings[(rc.SEVERAL_KINDS, "X")]["detail"]
    assert (rc.SEVERAL_KINDS, "HighConn") not in findings


def test_a_rule_about_several_tenants_says_why_it_is_not_shared(tmp_path):
    total = {"alert": "Total", "labels": {"severity": "warning"},
             "expr": 'sum(x{namespace=~"ns-1|ns-2"}) > 1'}
    kinds, _, _ = _checkup(tmp_path, _install("ns-1", extra=[total]))
    assert (kinds["Total"]["shared"], kinds["Total"]["reason"]) == (
        rc.BY_HAND, "names several tenants, or their total")


def test_a_regex_is_named_once_for_all_the_installs(tmp_path):
    dead = [{"alert": "Disk", "labels": {"severity": "warning"},
             "expr": f'max(used{{namespace="ns-{n}", pvc=~"{n}-[0-9]+$-wal"}}) > 90'} for n in "ab"]
    _, findings, _ = _checkup(tmp_path, *(
        _install(f"ns-{n}", n, extra=[rule]) for n, rule in zip("ab", dead)))
    said = findings[(rc.DEAD_REGEX, "Disk")]
    assert said["copies"] == 2 and 'pvc=~"a-[0-9]+$-wal"' in said["detail"]


def test_a_rule_for_everyone_is_no_problem(tmp_path):
    rule = {"alert": "Any", "labels": {"severity": "warning"}, "expr": "sum by (namespace) (x) > 1"}
    doc = {"groups": [{"name": "g", "rules": [
        rule, {**rule, "alert": "Every", "expr": 'x{namespace=~"ns-.*"} > 1'}]}]}
    kinds, findings, _ = _checkup(tmp_path, doc)
    assert not kinds and not findings


@pytest.mark.parametrize("kind, spec, said", [
    ("PodMonitor", {"podMetricsEndpoints": [{"honorLabels": True}]}, True),
    ("ServiceMonitor", {"endpoints": [{"port": "a"}, {"honorLabels": True}]}, True),
    ("ScrapeConfig", {"honorLabels": True}, True),
    ("PodMonitor", {"podMetricsEndpoints": [{"honorLabels": False}]}, False),
])
def test_a_monitor_that_keeps_the_applications_labels(tmp_path, kind, spec, said):
    monitor = {"apiVersion": "monitoring.coreos.com/v1", "kind": kind,
               "metadata": {"name": "m", "namespace": "ns-1"}, "spec": spec}
    _, findings, _ = _checkup(tmp_path, _install("ns-1"), monitor)
    assert ((rc.HONOR_LABELS, "") in findings) is said
    if said:
        assert f"{kind} ns-1/m" in findings[(rc.HONOR_LABELS, "")]["detail"]


@pytest.mark.parametrize("expr, loose", [
    ('x{namespace="a"} > 1', []),
    ('x{namespace="a"} * on(node) group_left(zone) node_labels > 1', ["node_labels"]),
    # 用租戶接起來的，範圍由另一邊決定
    ('x{namespace="a"} * on(namespace, pvc) group_left(volume) y > 1', []),
    ('y * on(namespace) group_right() x{namespace="a"} > 1', []),
    ('x{namespace="a"} / y > 1', []),
    ('sum(x{namespace="a"}) / sum(y) > 1', ["y"]),
    # `or` 與 `unless` 的左邊不受另一邊限制
    ('x{namespace="a"} or on(namespace) y', ["y"]),
    ('y unless on(namespace) x{namespace="a"}', ["y"]),
    ('x{namespace="a"} unless on(namespace) y', []),
    ('x{namespace!="a"} > 1', ["x"]),
])
def test_metrics_read_without_the_tenant(expr, loose):
    assert rc.unscoped_metrics(_tree(expr), NS) == loose


@pytest.mark.parametrize("expr, part", [
    ('sum(x{namespace="a"}) by (pod) > 1', None),
    ('topk(3, x{namespace="a"}) > 1', None),
    ('(count(up{namespace="a"}) or on() vector(0)) == 0', None),
    ('absent(up{namespace="a"})', "absent()"),
    ('x{namespace="a"} > scalar(y{namespace="a"})', "scalar()"),
    ('x{namespace="a"} and on() hour() > 8', "hour()"),
    ('hour(x{namespace="a"}) > 8', None),
    ('x{namespace="a"} > on() vector(3)', "vector()"),
    ('label_replace(x{namespace="a"}, "namespace", "$1", "job", "(.*)") > 1', "label_replace()"),
    ('label_replace(x{namespace="a"}, "c", "$1", "namespace", "(.*)") > 1', None),
    ('count_values("namespace", x{namespace="a"}) > 1', "count_values()"),
    ('count_values("v", x{namespace="a"}) > 1', None),
    ('sum without (namespace) (x{namespace="a"}) > 1', "without"),
    ('x{namespace="a"} / ignoring(namespace) y{namespace="a"} > 1', "matching"),
])
def test_the_parts_that_lose_the_tenant(expr, part):
    reasons = rc.by_hand_reasons(_tree(expr), NS)
    assert (part is None and not reasons) or any(part in r for r in reasons), reasons


@pytest.mark.parametrize("expr, fragile", [
    ("x * on(pod) group_left(node) z > 1", ["on(pod)"]),
    ("x * on(pod) group_left(node) max by (pod, node) (z) > 1", ["on(pod)"]),
    ("x * on(pod) group_left() max by (pod) (z) > 1", []),
    ("z * on(pod) group_right() x > 1", ["on(pod)"]),
    ("sum by (pod) (x) / on(pod) (100 * sum by (pod) (y)) > 1", []),
    ("sum by (pod) (x) / on(pod) topk(1, y) > 1", ["on(pod)"]),
    ("x / y > 1", []),
    ("x / ignoring(le) y > 1", ["ignoring(le)"]),
    ("x > 1 and on(pod) y > 1", []),                  # 集合運算不會因重複而失敗
])
def test_a_matching_one_tenant_can_break_for_all(expr, fragile):
    assert rc.fragile_matchings(_tree(expr)) == fragile


def test_a_kind_to_check_says_what(tmp_path):
    zone = {"alert": "Zone", "labels": {"severity": "warning"},
            "expr": 'count(x{namespace="ns-1"} * on(node) group_left(zone) node_labels) < 3'}
    kinds, _, _ = _checkup(tmp_path, _install("ns-1", extra=[zone]))
    assert kinds["Zone"]["shared"] == rc.CHECK
    assert "node_labels carries no `namespace`" in kinds["Zone"]["reason"]
    assert "match of on(node), the rule fails for every tenant" in kinds["Zone"]["reason"]


@pytest.mark.parametrize("value, dead", [
    ("db-([1-9][0-9]*)$-wal", True), ("db-([1-9][0-9]*)$-tbs.*", True), (r"a$\.b", True),
    ("db-([1-9][0-9]*)$", False), ("(a$|b)", False), (r"a\$b", False), ("a[$]b", False),
    ("a[^]$]b", False), ("a$b?", False), ("a$b*", False), ("a$(b)?", False), ("a$$", False),
])
def test_text_after_the_end_of_the_value(value, dead):
    assert rc.dead_regex(value) is dead


def test_the_command_prints_and_writes_it(tmp_path, monkeypatch, capsys):
    path = tmp_path / "rendered.yaml"
    path.write_text(yaml.safe_dump_all([_install("ns-1"), _install("ns-2")]), encoding="utf-8")
    prom = tmp_path / "prometheus.yml"
    prom.write_text("scrape_configs:\n- {job_name: fed, honor_labels: true}\n- {job_name: b}\n",
                    encoding="utf-8")
    argv = ["onboard", "--rule-files", str(path), "--scrape-config", str(prom),
            "--tenant-label", NS, "-o", str(tmp_path / "out")]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as exc:
        onboard_platform.main()
    err = capsys.readouterr().err
    assert exc.value.code == 0
    assert "2 kind(s) (4 rule(s)) can be one shared rule each" in err
    assert "honor_labels: true in fed:" in err
    with open(tmp_path / "out" / "phase2-rules" / "rule-checkup.csv", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert [(r["check"], r["alert"], r["shared"]) for r in rows] == [
        ("kind", "HighConn", "yes"), ("kind", "Offline", "yes"), ("kind", "SubErrors", "fix-first"),
        (rc.READS_EVERY_TENANT, "SubErrors", "")]
    json.dumps(analyze_rule_files([str(path)], NS)[2])  # --json 印得出來
