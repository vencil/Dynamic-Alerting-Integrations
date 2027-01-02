"""``onboard --share-rules`` (ADR-112 step 2): every tenant's copy of an alert
rule turned into one shared rule.

The rewrite of the expression is judged on Prometheus' own engine in
``components/da-read/promql_share_test.go``. Here the whole output is: the
shared rules and the originals, given the same series, raise the same alerts
in a real Prometheus (promtool), and a shared rule that is wrong is seen.
"""
from __future__ import annotations

import csv
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

import _rule_share
from _lib_validation import threshold_number

OPS = Path(__file__).resolve().parents[2] / "scripts" / "tools" / "ops"

SHOPS = ("shop-1", "shop-2", "shop-3")


def _rule(alert, expr, **more):
    return {"alert": alert, "expr": expr, "labels": {"severity": "warning"}, **more}


def _chart(ns, connections="80"):
    """One tenant's copy: a threshold, a rule with none, a default for no data."""
    return [
        _rule("HighConnections", f'max by (pod) (conn{{namespace="{ns}"}}) > {connections}',
              **{"for": "1m", "annotations": {"summary": f"{ns}/db has {{{{ $value }}}}"}}),
        _rule("Restarted", f'changes(started{{namespace="{ns}"}}[5m]) == 1',
              labels={"severity": "critical", "namespace": ns}),
        _rule("Offline", f'(count(up_db{{namespace="{ns}"}}) or on() vector(0)) == 0'),
    ]


def _write(where, tenants):
    where.mkdir(exist_ok=True)
    for name, rules in tenants.items():
        (where / f"{name}.yaml").write_text(yaml.safe_dump(
            {"groups": [{"name": name, "rules": rules}]}), encoding="utf-8")
    return where


def _run(rules, out, *more):
    return subprocess.run(
        [sys.executable, str(OPS / "onboard_platform.py"), "--rule-files", str(rules),
         "--tenant-label", "namespace", "--share-rules", "-o", str(out), *more],
        capture_output=True, text=True, encoding="utf-8", timeout=120)


def _share(tmp_path, tenants, *more):
    """(shared rule groups or None, conf.d documents, report rows)"""
    out = tmp_path / "out"
    proc = _run(_write(tmp_path / "in", tenants), out, *more)
    assert proc.returncode == 0, proc.stderr
    rules = out / "phase2-rules" / "shared-rules.yaml"
    confd = {p.name: yaml.safe_load(p.read_text(encoding="utf-8"))
             for p in sorted((out / ".onboard" / "conf.d").glob("*.yaml"))}
    with (out / "phase2-rules" / "shared-rules.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    return (yaml.safe_load(rules.read_text(encoding="utf-8")) if rules.exists() else None), confd, rows


def _of(rows, result):
    return [r for r in rows if r["result"] == result]


def _kept(rows):
    return {r["alert"]: r["detail"] for r in rows if r["result"] == "kept"}


def _alerts(doc):
    return [r for g in doc["groups"] for r in g["rules"] if "alert" in r]


def _promtool(tmp_path, rule_files, series, alert_tests, interval="1m"):
    exe = shutil.which("promtool")
    if exe is None and os.environ.get("RULE_SHARE_PROMTOOL_REQUIRE") == "1":
        pytest.fail("RULE_SHARE_PROMTOOL_REQUIRE=1 but promtool is not on PATH")
    if exe is None and os.environ.get("CLAUDE_CODE_REMOTE") == "true":
        pytest.fail("promtool is not on PATH (session-start installs it)")
    if exe is None:
        pytest.skip("promtool is not on PATH")
    path = tmp_path / "t.yml"
    path.write_text(yaml.safe_dump(
        {"rule_files": [str(f) for f in rule_files], "evaluation_interval": "1m",
         "tests": [{"interval": interval, "input_series": series,
                    "alert_rule_test": alert_tests}]}), encoding="utf-8")
    return subprocess.run([exe, "test", "rules", str(path)], capture_output=True, text=True,
                          encoding="utf-8", timeout=120)


SERIES = [
    {"series": 'conn{namespace="shop-1",pod="a"}', "values": "90x10"},
    {"series": 'conn{namespace="shop-1",pod="b"}', "values": "10x10"},
    {"series": 'conn{namespace="shop-2",pod="a"}', "values": "90x10"},   # its own number is 95
    {"series": 'conn{namespace="shop-3",pod="a"}', "values": "97x10"},
    {"series": 'conn{namespace="other",pod="a"}', "values": "99x10"},    # no tenant of the chart's
    {"series": 'started{namespace="shop-2",pod="a"}', "values": "1 1 1 2x7"},
    {"series": 'up_db{namespace="shop-1",pod="a"}', "values": "1x10"},
    {"series": 'up_db{namespace="shop-3",pod="a"}', "values": "1x10"},   # shop-2 has no data
]


def _expected(shared):
    """What the originals raise at 5m, and the shared rules, which add the tenant."""
    def of(ns, severity, summary=None, **labels):
        own = {"namespace": ns, "tenant": ns, "da_migrated": "true"} if shared else {}
        return {"exp_labels": {"severity": severity, **own, **labels},
                **({"exp_annotations": {"summary": summary}} if summary else {})}
    return [
        {"eval_time": "5m", "alertname": "HighConnections", "exp_alerts": [
            of("shop-1", "warning", "shop-1/db has 90", pod="a"),
            of("shop-3", "warning", "shop-3/db has 97", pod="a")]},
        {"eval_time": "5m", "alertname": "Restarted", "exp_alerts": [
            of("shop-2", "critical", namespace="shop-2", pod="a")]},
        {"eval_time": "5m", "alertname": "Offline", "exp_alerts": [of("shop-2", "warning")]},
    ]


THREE = {"shop-1": _chart("shop-1"), "shop-2": _chart("shop-2", "95"), "shop-3": _chart("shop-3")}


def test_the_shared_rules_raise_the_alerts_the_copies_raise(tmp_path):
    shared, confd, rows = _share(tmp_path, THREE)
    assert len(_alerts(shared)) == 3 and not _kept(rows)
    assert confd == {"_defaults.yaml": {"defaults": {"migrated_warning_high_connections": 80}},
                     "shop-2.yaml": {"tenants": {"shop-2": {
                         "migrated_warning_high_connections": "95"}}}}
    before = _promtool(tmp_path, sorted((tmp_path / "in").iterdir()), SERIES, _expected(False))
    assert before.returncode == 0, before.stdout + before.stderr
    path = tmp_path / "out" / "phase2-rules" / "shared-rules.yaml"
    after = _promtool(tmp_path, [path], SERIES, _expected(True))
    assert after.returncode == 0, after.stdout + after.stderr


@pytest.mark.parametrize("right, wrong", [
    ("+ 95", "+ 80"), ("max by (pod, namespace)", "max by (namespace)"),
    ('namespace!=""', 'namespace="shop-1"'), ("$labels.namespace", "$labels.pod"),
    ("group_left (tenant)", "group_left ()"), ("for: 1m", "for: 9m"),
])
def test_that_comparison_sees_a_wrong_shared_rule(tmp_path, right, wrong):
    _share(tmp_path, THREE)
    path = tmp_path / "out" / "phase2-rules" / "shared-rules.yaml"
    text = path.read_text(encoding="utf-8")
    assert right in text
    path.write_text(text.replace(right, wrong), encoding="utf-8")
    assert _promtool(tmp_path, [path], SERIES, _expected(True)).returncode != 0


def _installed(ns, name, connections="80"):
    """A copy whose chart was installed as *name*, which its rules say."""
    pods = f'pod=~"{name}-([1-9][0-9]*)$"'
    return [
        _rule("HighConnections", f'max by (pod) (conn{{namespace="{ns}",{pods}}}) > {connections}',
              labels={"severity": "warning", "cluster": name},
              annotations={"summary": f"{ns}/{name} has {{{{ $value }}}}, see {name}-rw"}),
        _rule("Offline", f'(count(up_db{{namespace="{ns}",{pods}}}) or on() vector(0)) == 0'),
        _rule("Restarted", f'changes(started{{namespace="{ns}"}}[5m]) == 1'),
    ]


NAMES = {"shop-1": "pg", "shop-2": "pg-1", "shop-3": "shop-3"}   # one begins another


def _own(name):
    """What the shared rule adds to an alert that says the name."""
    return {"migrated_install": name} if name else {}


def test_tenants_that_chose_other_names_share_the_rules(tmp_path):
    tenants = {ns: _installed(ns, name) for ns, name in NAMES.items()}
    shared, confd, rows = _share(tmp_path, tenants)
    assert _kept(rows) == {}
    assert [(r["alert"], r["namespaces"]) for r in _of(rows, "shared")] == [
        ("HighConnections", "2"), ("Offline", "3"), ("Restarted", "3"), ("HighConnections", "1")]
    assert confd == {"_defaults.yaml": {"defaults": {"migrated_warning_high_connections": 80}}}
    # shop-3's chart is named after its namespace: its texts say the namespace.
    series = [{"series": f'{m}{{namespace="{ns}",pod="{pod}"}}', "values": "90x10"}
              for m in ("conn", "up_db") for ns, pod in (
                  ("shop-1", "pg-1"), ("shop-1", "pg-1-1"), ("shop-1", "web-1"),
                  ("shop-2", "pg-1"), ("shop-2", "pg-1-1"), ("shop-3", "pg-1"))]

    def expected(more):
        def high(ns, name, pod, add):
            return {"exp_labels": {"severity": "warning", "cluster": name, "pod": pod,
                                   **(more(ns, add))},
                    "exp_annotations": {"summary": f"{ns}/{name} has 90, see {name}-rw"}}
        return [{"eval_time": "5m", "alertname": "HighConnections", "exp_alerts": [
                    high("shop-1", "pg", "pg-1", "pg"), high("shop-2", "pg-1", "pg-1-1", "pg-1")]},
                {"eval_time": "5m", "alertname": "Offline", "exp_alerts": [
                    {"exp_labels": {"severity": "warning", **more("shop-3", "")}}]}]
    originals = _promtool(tmp_path, sorted((tmp_path / "in").iterdir()), series,
                          expected(lambda ns, add: {}))
    assert originals.returncode == 0, originals.stdout + originals.stderr
    rules = tmp_path / "out" / "phase2-rules" / "shared-rules.yaml"
    result = _promtool(tmp_path, [rules], series, expected(
        lambda ns, add: {"namespace": ns, "tenant": ns, "da_migrated": "true", **_own(add)}))
    assert result.returncode == 0, result.stdout + result.stderr


def _marked(ns, text="{{ $labels.tenant }} of {{ .Labels.tenant }}"):
    """A copy whose metrics may come with a `tenant` label of their own."""
    return [_rule("High", f'conn{{namespace="{ns}"}} > 80', annotations={"summary": text}),
            _rule("Same", f'changes(started{{namespace="{ns}"}}[5m]) == 1'),
            _rule("Most", f'max(conn{{namespace="{ns}"}}) > 80')]


def test_a_tenant_label_of_the_metrics_own_is_kept_apart(tmp_path):
    """Overwritten by the owner's, two series that only it told apart became
    one and the rule failed for every tenant; a lone one lost it."""
    shared, _, rows = _share(tmp_path, {s: _marked(s) for s in SHOPS})
    assert not _kept(rows)
    series = [{"series": f'{metric}{{namespace="{ns}",pod="a"{own}}}', "values": values}
              for metric, values in (("conn", "90x10"), ("started", "1 1 1 2x7"))
              for ns, own in (("shop-1", ',tenant="acme"'), ("shop-1", ',tenant="beta"'),
                              ("shop-2", ',tenant="acme"'), ("shop-3", ""))]

    def expected(new):
        def alert(name, ns, own, **more):
            owner = {"namespace": ns, "tenant": ns, "da_migrated": "true"} if new else {}
            mine = {("migrated_tenant" if new else "tenant"): own} if own else {}
            return {"exp_labels": {"severity": "warning", **more, **mine, **owner},
                    **({"exp_annotations": {"summary": f"{own} of {own}"}} if name == "High" else {})}
        each = (("shop-1", "acme"), ("shop-1", "beta"), ("shop-2", "acme"), ("shop-3", ""))
        return [{"eval_time": "5m", "alertname": name, "exp_alerts": [
                    alert(name, ns, own, namespace=ns, pod="a") for ns, own in each]}
                for name in ("High", "Same")] + [
                {"eval_time": "5m", "alertname": "Most",
                 "exp_alerts": [alert("Most", ns, "") for ns in SHOPS]}]

    before = _promtool(tmp_path, sorted((tmp_path / "in").iterdir()), series, expected(False))
    assert before.returncode == 0, before.stdout + before.stderr
    after = _promtool(tmp_path, [tmp_path / "out" / "phase2-rules" / "shared-rules.yaml"],
                      series, expected(True))
    assert after.returncode == 0, after.stdout + after.stderr
    most = next(r for r in _alerts(shared) if r["alert"] == "Most")
    assert "label_replace" not in most["expr"]     # max() leaves no such label to keep


@pytest.mark.parametrize("text, shared", [
    ("{{ $labels.tenant }} {{- .Labels.tenant -}}",
     "{{ $labels.migrated_tenant }} {{- .Labels.migrated_tenant -}}"),
    ('{{ reReplaceAll "}}" "" $labels.tenant }}', '{{ reReplaceAll "}}" "" $labels.migrated_tenant }}'),
    ('{{ range query "x" }}{{ $.Labels.tenant }}{{ end }}',
     '{{ range query "x" }}{{ $.Labels.migrated_tenant }}{{ end }}'),
    ("the tenant, {{ $labels.tenant_id }}, {{ $externalLabels.tenant }}",) * 2,
    ('{{ range query "x" }}{{ .Labels.tenant }}{{ end }}', None),    # the sample's own
    ("""{{ printf "%c %s" '"' $labels.tenant }}""", """{{ printf "%c %s" '"' $labels.migrated_tenant }}"""),
    ("{{/* don't */}}{{ .Labels.tenant }}", "{{/* don't */}}{{ .Labels.migrated_tenant }}"),
    ('{{ (query "x" | first).Labels.tenant }}', None),
    ('{{ $x := query "x" | first }}{{ $x.Labels.tenant }}', None),
    ('{{ "unended $labels.tenant }}', None),
    ('{{ index $labels "tenant" }}', None),
    ("{{ with $labels }}{{ .tenant }}{{ end }}", None),
])
def test_a_text_reads_the_metrics_tenant_where_it_went(text, shared):
    assert _rule_share._own_tenant(text) == shared


def test_a_text_that_may_mean_another_tenant_keeps_its_rule(tmp_path):
    text = '{{ range query "x" }}{{ .Labels.tenant }}{{ end }}'
    _, _, rows = _share(tmp_path, {s: _marked(s, text) for s in SHOPS})
    assert set(_kept(rows)) == {"High"} and "`tenant`" in _kept(rows)["High"]


def test_a_rule_that_reads_alerts_is_kept(tmp_path):
    _, _, rows = _share(tmp_path, {s: [*_marked(s), _rule("Firing", f'ALERTS{{namespace="{s}"}} == 1')]
                                   for s in SHOPS})
    assert set(_kept(rows)) == {"Firing"}


def test_the_name_is_left_in_where_every_tenant_has_the_same(tmp_path):
    """Reading it off every series is work, and nothing is gained."""
    shared, _, rows = _share(tmp_path, {ns: _installed(ns, "pg") for ns in SHOPS})
    assert len(_of(rows, "shared")) == 3
    assert "migrated_install" not in yaml.safe_dump(shared)
    assert all("pg-(" in r["expr"] for r in _alerts(shared) if r["alert"] != "Restarted")


def test_the_name_is_the_one_the_conditions_are_about(tmp_path):
    """`<release>-db` is both the release and the chart's own name for it."""
    shared, _, rows = _share(tmp_path, {
        "shop-1": _installed("shop-1", "orders-db"), "shop-2": _installed("shop-2", "billing")})
    assert len(_of(rows, "shared")) == 3
    assert [r["labels"]["migrated_install"] for r in shared["groups"][0]["rules"]
            if r["record"] == _rule_share.ENROLLED] == ["orders-db", "billing"]


def test_a_name_that_cannot_be_read_back_keeps_its_rule_apart(tmp_path):
    """`pg-1-0` is of `pg` and of `pg-1` when anything may follow."""
    def chart(ns, name):
        return [_rule("High", f'conn{{namespace="{ns}",pod=~"{name}-[0-9]+.*"}} > 1',
                      labels={"cluster": name})]
    shared, _, rows = _share(tmp_path, {
        "shop-1": chart("shop-1", "pg"), "shop-2": chart("shop-2", "pg-1"),
        "shop-3": chart("shop-3", "db")})
    assert [r["namespaces"] for r in _of(rows, "shared")] == ["2", "1"]
    assert _kept(rows) == {}
    assert 'pod=~"pg-1-[0-9]+.*"' in _alerts(shared)[1]["expr"]


def test_a_threshold_key_does_not_depend_on_what_else_is_read(tmp_path):
    """Two alerts of one name have keys of their own: neither a tenant read
    before them nor one that says its install's name changes them."""
    def chart(ns):
        return [_rule("High", f'{m}{{namespace="{ns}",pod=~"pg-[0-9]+"}} > {n}')
                for m, n in (("conn", 80), ("disk", 90))]
    says = [_rule("Other", 'x{namespace="shop-2"} > 1', labels={"cluster": "pg"})]
    keys = []
    for i, tenants in enumerate((
            {"shop-2": chart("shop-2")}, {"shop-2": chart("shop-2") + says},
            {"shop-1": chart("shop-1"), "shop-2": chart("shop-2") + says},
            {"shop-2": chart("shop-2") + says, "shop-3": chart("shop-3")})):
        (tmp_path / str(i)).mkdir()
        defaults = _share(tmp_path / str(i), tenants)[1]["_defaults.yaml"]["defaults"]
        keys.append(sorted(k for k in defaults if "high" in k))
    assert len(keys[0]) == 2 and keys == [keys[0]] * 4


@pytest.mark.parametrize("text, kept", [("see {%s} now", True), ("${%s}", True), ("{ %s }", False)])
def test_a_name_in_braces_does_not_end_the_run(tmp_path, text, kept):
    """An action after a `{` is no template Prometheus reads."""
    def chart(ns, name):
        return [_rule("High", f'conn{{namespace="{ns}",pod=~"{name}-[0-9]+"}} > 1',
                      annotations={"summary": text % name}, labels={"cluster": name}),
                _rule("Low", f'conn{{namespace="{ns}"}} < 1', annotations={"summary": text % ns})]
    _, _, rows = _share(tmp_path, {
        "shop-1": chart("shop-1", "pg"), "shop-2": chart("shop-2", "db")})
    # the install's name stays in a rule per name, the namespace's in the original
    assert sum(r["alert"] == "High" and r["result"] == "shared" for r in rows) == (2 if kept else 1)
    assert ("Low" in _kept(rows)) is kept


def test_the_threshold_is_live_then_the_last_one_then_the_charts(tmp_path):
    """ADR-112 §4: conf.d's number while the exporter is up, its last one for
    an hour after it stops, then the chart's. A tenant the exporter serves
    without the key has switched the alert off."""
    _share(tmp_path, {"shop-1": _chart("shop-1"), "shop-2": _chart("shop-2")})
    user = 'user_threshold{component="migrated",metric="warning_high_connections",severity="warning",tenant="shop-1"}'
    series = [{"series": f'conn{{namespace="{ns}",pod="a"}}', "values": "85x40"} for ns in SHOPS[:2]]
    series += [{"series": user, "values": "90x4 _x36"},      # up for 20 minutes
               {"series": 'da_tenant_namespace{tenant="shop-1",namespace="shop-1"}', "values": "1x4 _x36"},
               {"series": 'da_tenant_namespace{tenant="shop-2",namespace="shop-2"}', "values": "1x40"}]

    def at(when, *who):
        return {"eval_time": when, "alertname": "HighConnections", "exp_alerts": [
            {"exp_labels": {"severity": "warning", "da_migrated": "true", "namespace": ns, "tenant": ns, "pod": "a"},
             "exp_annotations": {"summary": f"{ns}/db has 85"}} for ns in who]}
    path = tmp_path / "out" / "phase2-rules" / "shared-rules.yaml"
    got = _promtool(tmp_path, [path], series,
                    [at("10m"), at("60m"), at("100m", "shop-1")], interval="5m")
    assert got.returncode == 0, got.stdout + got.stderr


def test_what_cannot_be_shared_stays_and_says_why(tmp_path):
    def rules(ns):
        return [
            _rule("Gone", f'absent(up{{namespace="{ns}"}})'),
            _rule("Everyone", "sum(x) > 1"),
            _rule("Two", 'x{namespace=~"shop-1|shop-2"} > 1'),
            _rule("Partly", f'x{{namespace="{ns}"}} * on(node) group_left() kube_node_labels > 1'),
            _rule("Recorded", f'job:x:sum{{namespace="{ns}"}} > 1'),
            _rule("InTemplate", f'x{{namespace="{ns}"}} > 1',
                  annotations={"d": '{{ query "y{namespace=\'%s\'}" }}' % ns}),
            _rule("OthersLabel", f'x{{namespace="{ns}"}} > 1', labels={"tenant": "someone"}),
            _rule("Fine", f'x{{namespace="{ns}"}} > 2'),
            {"record": "job:x:sum", "expr": "sum by (namespace) (x)"},
        ]
    shared, _, rows = _share(tmp_path, {ns: rules(ns) for ns in SHOPS[:2]})
    assert [r["alert"] for r in _alerts(shared)] == ["Fine"]
    kept = _kept(rows)
    for alert, why in {"Gone": "which tenant is missing", "Everyone": "does not say which",
                       "Two": "several tenants", "Partly": "reads kube_node_labels without",
                       "Recorded": "recording rule job:x:sum", "InTemplate": "a template",
                       "OthersLabel": "label `tenant`"}.items():
        assert why in kept.pop(alert)
    assert not kept


def test_a_rule_that_read_every_tenant_is_shared_and_said(tmp_path):
    shared, _, rows = _share(tmp_path, {ns: [_rule("Open", "x > 1", labels={"namespace": ns})]
                                        for ns in SHOPS})
    [alert] = _alerts(shared)
    assert 'x{namespace!=""}' in alert["expr"]
    assert "each copy alerted on every tenant's series" in rows[0]["detail"]


def test_a_second_install_in_a_namespace_is_left_alone(tmp_path):
    shared, _, rows = _share(tmp_path, {"a": _chart("shop-1"), "b": _chart("shop-1"),
                                        "c": _chart("shop-2")})
    assert "more than one install" in _kept(rows)["HighConnections"]
    enrolled = [r["labels"]["namespace"] for r in shared["groups"][0]["rules"] if "labels" in r]
    assert enrolled == ["shop-2"]


def test_a_kind_only_some_tenants_have_does_not_reach_the_others(tmp_path):
    shared, _, _ = _share(tmp_path, {
        "shop-1": [_rule("A", 'x{namespace="shop-1"} > 1'), _rule("B", 'y{namespace="shop-1"} == 1')],
        "shop-2": [_rule("A", 'x{namespace="shop-2"} > 1')],
        "shop-3": [_rule("A", 'x{namespace="shop-3"} > 1', **{"for": "5m"})]})
    exprs = [(r["alert"], r["expr"]) for r in _alerts(shared)]
    assert len(exprs) == 3
    assert 'info{namespace!~"shop-3"}' in exprs[0][1]
    assert exprs[1][0] == "B" and 'info{namespace=~"shop-1"}' in exprs[1][1]
    assert 'info{namespace=~"shop-3"}' in exprs[2][1]


def test_two_alerts_of_one_name_in_a_tenant_have_a_threshold_each(tmp_path):
    shared, confd, rows = _share(tmp_path, {ns: [
        _rule("Lag", f'x{{namespace="{ns}"}} > 1'), _rule("Lag", f'y{{namespace="{ns}"}} > 9')]
        for ns in SHOPS})
    assert sorted(confd["_defaults.yaml"]["defaults"].values()) == [1, 9]
    assert len(_alerts(shared)) == 2
    assert all("key is not migrated_warning_lag" in r["detail"] for r in _of(rows, "shared"))


def test_one_rule_read_at_two_intervals_is_two_alerts(tmp_path):
    rules = _write(tmp_path / "in", {})
    (rules / "a.yaml").write_text(yaml.safe_dump({"groups": [
        {"name": each, "interval": each, "rules": [_rule("Lag", f'x{{namespace="shop-1"}} > {n}')]}
        for each, n in (("1m", 5), ("5m", 9))]}), encoding="utf-8")
    proc = _run(rules, tmp_path / "out")
    assert proc.returncode == 0, proc.stderr
    groups = yaml.safe_load((tmp_path / "out" / "phase2-rules" / "shared-rules.yaml").read_text(
        encoding="utf-8"))["groups"]
    assert [g.get("interval") for g in groups[1:]] == ["1m", "5m"]


def test_groups_that_differ_in_their_timing_have_their_own_names(tmp_path):
    rules = _write(tmp_path / "in", {})
    for name, timing in (("a", {"interval": "1m"}), ("b", {"query_offset": "1m"})):
        (rules / f"{name}.yaml").write_text(yaml.safe_dump({"groups": [
            {"name": name, **timing, "rules": [_rule(name, 'x{namespace="shop-1"} > 1')]}]}),
            encoding="utf-8")
    proc = _run(rules, tmp_path / "out")
    assert proc.returncode == 0, proc.stderr
    groups = yaml.safe_load((tmp_path / "out" / "phase2-rules" / "shared-rules.yaml").read_text(
        encoding="utf-8"))["groups"]
    assert [g["name"] for g in groups[1:]] == ["migrated-alerts-interval-1m",
                                               "migrated-alerts-query_offset-1m"]


@pytest.mark.parametrize("number", ["1e20", "0.00012345678901234567", "-3", "0.5"])
def test_an_override_is_a_number_the_exporter_reads(tmp_path, number):
    _, confd, _ = _share(tmp_path, {
        "shop-1": _chart("shop-1"), "shop-2": _chart("shop-2", number), "shop-3": _chart("shop-3")})
    [text] = confd["shop-2.yaml"]["tenants"]["shop-2"].values()
    assert threshold_number(text) == float(number)


def test_a_second_threshold_on_the_same_alert_is_not_lost(tmp_path):
    shared, confd, rows = _share(tmp_path, {ns: [
        _rule("Lag", f'x{{namespace="{ns}"}} > 1'), _rule("Lag", f'x{{namespace="{ns}"}} > 9')]
        for ns in SHOPS})
    assert len(_alerts(shared)) == 1
    assert confd["_defaults.yaml"]["defaults"] == {"migrated_warning_lag": 1}
    assert "another threshold" in _kept(rows)["Lag"]
    # which of the originals stays: the one rule to leave in place
    assert [(r["namespace"], r["expr"]) for r in rows if r["result"] == "kept"] == [
        (ns, f'x{{namespace="{ns}"}} > 9') for ns in SHOPS]
    assert all(r["source"].endswith(".yaml") for r in rows if r["result"] == "kept")


def test_the_tenant_of_a_namespace_comes_from_conf_d(tmp_path):
    confd = tmp_path / "live"
    confd.mkdir()
    (confd / "_defaults.yaml").write_text(
        "namespace_tenants: {shop-1: acme, shop-2: acme}\n", encoding="utf-8")
    (confd / "acme.yaml").write_text(
        'tenants:\n  acme:\n    mysql_connections: "1"\n', encoding="utf-8")
    shared, written, rows = _share(tmp_path, {
        "1": _chart("shop-1"), "2": _chart("shop-2", "95"), "3": _chart("shop-3"),
        "4": _chart("acme")}, "--config-dir", str(confd))
    enrolled = {r["labels"]["namespace"]: r["labels"]["tenant"]
                for r in shared["groups"][0]["rules"] if "labels" in r}
    assert enrolled == {"shop-1": "acme", "shop-2": "acme", "shop-3": "shop-3"}
    # acme's two namespaces have two numbers, conf.d holds one per tenant; and
    # the namespace named `acme` is not acme's.
    said = [(r["alert"], r["detail"], r["namespace"]) for r in rows if r["result"] == "kept"]
    for ns in ("shop-1", "shop-2"):
        assert ("HighConnections", "one tenant's namespaces have different thresholds for it", ns) in said
    assert ("Offline", "its `namespace` belongs to no tenant", "acme") in said
    assert written == {"_defaults.yaml": {"defaults": {"migrated_warning_high_connections": 80}}}


def test_a_namespace_conf_d_gives_to_an_undeclared_tenant_is_no_tenants(tmp_path):
    """The exporter leaves it unassigned; enrolling it under its own name
    would send its alerts to whoever that name's route notifies."""
    confd = tmp_path / "live"
    confd.mkdir()
    (confd / "_defaults.yaml").write_text(
        "namespace_tenants: {shop-1: nobody, other: shop-2, shop-4: [x], another: 0123}\n", encoding="utf-8")
    (confd / "acme.yaml").write_text(
        'tenants:\n  acme:\n    mysql_connections: "1"\n', encoding="utf-8")
    shared, _, rows = _share(tmp_path, {ns: _chart(ns) for ns in (*SHOPS, "shop-4", "0123")},
                             "--config-dir", str(confd))
    assert [r["labels"] for r in shared["groups"][0]["rules"] if "labels" in r] == [
        {"tenant": "shop-3", "namespace": "shop-3"}]
    assert {r["namespace"] for r in rows if r["detail"] == "its `namespace` belongs to no tenant"} == {
        "shop-1", "shop-2", "shop-4", "0123"}


def _keep(tmp_path, *entries):
    path = tmp_path / "keep.yaml"
    path.write_text(yaml.safe_dump([dict(zip(("namespace", "alert", "severity"), e)) for e in entries]),
                    encoding="utf-8")
    return "--keep", path


def _versions(shared):
    return {r["labels"]["alertname"]: r["labels"]["rule"] for g in shared["groups"] for r in g["rules"]
            if r.get("record") == _rule_share.RUNS}


def test_a_kept_alert_leaves_its_shared_rule_and_restarts_no_one(tmp_path):
    """The others' rule is the version it was: what they ran beside it counts on."""
    before, _, _ = _share(tmp_path, THREE)
    shared, _, rows = _share(tmp_path, THREE, *_keep(tmp_path, ("shop-3", "HighConnections")))
    assert _kept(rows) == {"HighConnections": "--keep names it"}
    assert "shop-3" in {r["labels"]["namespace"] for r in shared["groups"][0]["rules"] if "labels" in r}
    assert _versions(shared) == _versions(before)
    (runs,) = [r for g in shared["groups"] for r in g["rules"]
               if r.get("record") == _rule_share.RUNS and r["labels"]["alertname"] == "HighConnections"]
    assert runs["expr"] == 'migrated:tenant_namespace:info{namespace!~"shop-3"}'


@pytest.mark.parametrize("entries, kept", [
    ([("*", "Restarted")], {("Restarted", ns) for ns in SHOPS}),
    ([("shop-1", "Two", "critical")], {("Two", "shop-1")}),
    ([("shop-1", "Two")], {("Two", "shop-1")}),
])
def test_what_keep_can_name(tmp_path, entries, kept):
    two = {ns: [*_chart(ns), *(_rule("Two", f'two{{namespace="{ns}"}} > {n}', labels={"severity": s})
                               for s, n in (("warning", 1), ("critical", 2)))] for ns in SHOPS}
    _, _, rows = _share(tmp_path, two, *_keep(tmp_path, *entries))
    assert {(r["alert"], r["namespace"]) for r in _of(rows, "kept")} == kept
    assert len(_of(rows, "kept")) == {3: 3, 2: 2}.get(len(kept), 1 if len(entries[0]) == 3 else 2)
    (warning,) = [r for r in _of(rows, "shared") if r["alert"] == "Two" and "severity critical" in r["detail"]]
    assert "no longer lets this one silence Two at severity critical" in warning["detail"]


@pytest.mark.parametrize("text, says", [
    ("- {namespace: shop-9, alert: HighConnections}", "no alert of these rules is shop-9/HighConnections"),
    ("- {namespace: shop-1, alert: HighConnections, severity: info}", "shop-1/HighConnections (info)"),
    ("- {namespace: shop-1}", "entry 1 is not a mapping with"),
    ("- {namespace: shop-1, alert: A, sevrity: x}", "entry 1 is not a mapping with"),
    ("- {namespace: shop-1, alert: 5}", "alert must be text"),
])
def test_a_keep_list_that_keeps_nothing_is_refused(tmp_path, text, says):
    (tmp_path / "keep.yaml").write_text(text, encoding="utf-8")
    proc = _run(_write(tmp_path / "in", THREE), tmp_path / "out", "--keep", tmp_path / "keep.yaml")
    assert proc.returncode == 2 and says in proc.stderr and not (tmp_path / "out").exists()


def _as_listed(where, rows, to):
    """The rule files of *where* without what *rows* says is replaced, in *to*."""
    gone = [(Path(r["source"]).name, r["alert"], r["expr"]) for r in _of(rows, "replaced")]
    to.mkdir()
    for path in where.iterdir():
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        for g in doc["groups"]:
            left = []
            for r in g["rules"]:
                one = path.name, r.get("alert"), r["expr"]
                if one in gone:
                    gone.remove(one)
                else:
                    left.append(r)
            g["rules"] = left
        (to / path.name).write_text(yaml.safe_dump(doc), encoding="utf-8")
    assert not gone
    return to


def test_every_original_is_listed_and_without_those_replaced_every_alert_is_raised(tmp_path):
    """Once: as replaced, or as what stays. What a kept rule reads stays with it."""
    def rules(ns):
        return [*_chart(ns, "95" if ns == "shop-2" else "80"),
                {"record": "shop:conn:max", "expr": f'max by (namespace) (conn{{namespace="{ns}"}})'},
                _rule("Recorded", f'shop:conn:max{{namespace="{ns}"}} > 96'),
                _rule("Gone", f'absent(gone{{namespace="{ns}"}})', labels={"severity": "none", "namespace": ns})]
    tenants = {**{ns: rules(ns) for ns in SHOPS},
               "all": [_rule("Busy", 'count(ALERTS{alertstate="firing",alertname="HighConnections"}) > 1')]}
    shared, _, rows = _share(tmp_path, tenants, *_keep(tmp_path, ("shop-3", "HighConnections")))
    left = [(Path(r["source"]).name, r["alert"], r["expr"]) for r in rows if r["result"] != "shared"]
    assert sorted(left) == sorted((f"{name}.yaml", r.get("alert") or r["record"], r["expr"])
                                  for name, of in tenants.items() for r in of)
    by = {(r["alert"], r["namespace"]): r for r in rows if r["result"] != "shared"}
    assert by["HighConnections", "shop-1"]["result"] == "replaced" == by["Offline", "shop-3"]["result"]
    assert by["HighConnections", "shop-3"]["result"] == "kept" and by["HighConnections", "shop-3"]["tenant"] == "shop-3"
    assert by["shop:conn:max", "shop-1"]["result"] == "recording" and by["shop:conn:max", "shop-1"]["tenant"] == "shop-1"
    assert by["shop:conn:max", "shop-1"]["detail"] == "read by Recorded, which stay"
    assert 'da_migrated=""' in by["Busy", ""]["detail"] and by["Busy", ""]["tenant"] == ""

    after = [*sorted(_as_listed(tmp_path / "in", rows, tmp_path / "left").iterdir()),
             tmp_path / "out" / "phase2-rules" / "shared-rules.yaml"]
    raised = _expected(True)
    raised[0]["exp_alerts"][1] = _expected(False)[0]["exp_alerts"][1]      # by the original
    raised += [
        {"eval_time": "5m", "alertname": "Recorded", "exp_alerts": [
            {"exp_labels": {"severity": "warning", "namespace": "shop-3"}}]},
        {"eval_time": "5m", "alertname": "Gone", "exp_alerts": [
            {"exp_labels": {"severity": "none", "namespace": ns}} for ns in SHOPS]},
        {"eval_time": "5m", "alertname": "Busy", "exp_alerts": [{"exp_labels": {"severity": "warning"}}]}]
    got = _promtool(tmp_path, after, SERIES, raised)
    assert got.returncode == 0, got.stdout + got.stderr


def test_an_input_that_lacks_what_is_shared_is_refused(tmp_path):
    """A switched tenant's chart has its rules off: read from the cluster, its
    originals are not there, and its shared alerts would end."""
    _share(tmp_path, THREE)
    rules, out = tmp_path / "in", tmp_path / "out" / "phase2-rules" / "shared-rules.yaml"
    before = out.read_bytes()
    (rules / "shop-3.yaml").unlink()
    doc = yaml.safe_load((rules / "shop-1.yaml").read_text(encoding="utf-8"))
    doc["groups"][0]["rules"] = [r for r in doc["groups"][0]["rules"] if r["alert"] != "Offline"]
    (rules / "shop-1.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    for more in ((), ("--dry-run",), ("--drop", "shop-3"), ("--drop", "*/Offline"), ("--drop", "shop-1/Restarted")):
        proc = _run(rules, tmp_path / "out", *more)
        assert proc.returncode == 2 and out.read_bytes() == before, more
        assert ("Offline (warning) of shop-1" in proc.stderr) is (more != ("--drop", "*/Offline")), more
        assert ("HighConnections (warning) of shop-3" in proc.stderr) is (more != ("--drop", "shop-3")), more
    assert "--drop shop-1/Restarted names nothing" in proc.stderr
    proc = _run(rules, tmp_path / "out", "--drop", "shop-3", "--drop", "shop-1/Offline")
    assert proc.returncode == 0, proc.stderr
    assert "shop-3" not in out.read_text(encoding="utf-8")
    assert _run(rules, tmp_path / "out").returncode == 0      # once is enough


def test_a_kept_alert_of_the_same_name_does_not_hide_one_that_is_gone(tmp_path):
    """Read from the cluster, a switched tenant has only what stays."""
    def two(ns):
        return [_rule("Two", f'two{{namespace="{ns}"}} > {n}', labels={"severity": s})
                for s, n in (("warning", 1), ("critical", 2))]
    keep = _keep(tmp_path, ("shop-1", "Two", "critical"))
    _share(tmp_path, {ns: two(ns) for ns in SHOPS}, *keep)
    rules = _write(tmp_path / "in", {ns: two(ns)[ns == "shop-1":] for ns in SHOPS})
    proc = _run(rules, tmp_path / "out", *keep)
    assert proc.returncode == 2 and "these rules do not have Two (warning) of shop-1" in proc.stderr


@pytest.mark.parametrize("severity", ["critical", "warning"])
def test_one_that_stayed_before_takes_no_shared_ones_place(tmp_path, severity):
    """--keep names the one that could not be shared; the other is lost."""
    def two(ns):
        return [_rule("Two", f'two{{namespace="{ns}"}} > 1', labels={"severity": "warning"}),
                _rule("Two", f'absent(two{{namespace="{ns}"}})', labels={"severity": severity})]
    _share(tmp_path, {ns: two(ns) for ns in SHOPS})
    rules = _write(tmp_path / "in", {ns: two(ns)[ns == "shop-1":] for ns in SHOPS})
    proc = _run(rules, tmp_path / "out", *_keep(tmp_path, ("shop-1", "Two", severity)))
    assert proc.returncode == 2 and "these rules do not have Two (warning) of shop-1" in proc.stderr


def test_a_kept_alert_that_takes_the_place_of_the_shared_one_is_no_replacement(tmp_path):
    """Once the shared one is gone, the other can be shared: as many as before."""
    def lag(*numbers):
        return [_rule("Lag", f'lag{{namespace="shop-1"}} > {n}') for n in numbers]
    others = {ns: [_rule("Lag", f'lag{{namespace="{ns}"}} > 10')] for ns in SHOPS[1:]}
    _share(tmp_path, {"shop-1": lag(10, 20), **others})
    proc = _run(_write(tmp_path / "in", {"shop-1": lag(20), **others}), tmp_path / "out")
    assert proc.returncode == 2 and "these rules do not have Lag (warning) of shop-1" in proc.stderr, proc.stderr
    # The other one may go.
    proc = _run(_write(tmp_path / "in", {"shop-1": lag(10), **others}), tmp_path / "out")
    assert proc.returncode == 0, proc.stderr


def _sev(**of):
    """An alert of one name per severity: {severity: metrics}, in each shop."""
    return {ns: [_rule("Lag", f'{m}{{namespace="{ns}"}} > 10', labels={"severity": severity})
                 for severity, metrics in of.items() for m in metrics] for ns in SHOPS}


@pytest.mark.parametrize("was, now, said", [
    (_sev(warning=["a"]), _sev(critical=["a"]), {("warning", "critical")}),
    (_sev(warning=["a"], critical=["b"]), _sev(warning=["b"], critical=["a"]),
     {("warning", "critical"), ("critical", "warning")}),
    (_sev(info=["a"], warning=["b"]), _sev(warning=["a"], critical=["b"]), {("info", "warning"), ("warning", "critical")}),
    (_sev(warning=["a"], critical=["b"]), _sev(info=["a"], page=["b"]), {("warning", "info"), ("critical", "page")}),
], ids=["one", "swap", "shift", "two"])
def test_a_severity_the_chart_changed_moves_the_threshold_key(tmp_path, was, now, said):
    _share(tmp_path, was)
    proc = _run(_write(tmp_path / "in", now), tmp_path / "out")
    assert proc.returncode == 0, proc.stderr
    assert set(re.findall(r"WARN: the threshold key migrated_([a-z]+)_\w+ is migrated_([a-z]+)_", proc.stderr)) == said


def test_each_of_two_whose_severity_changed_has_its_own_key(tmp_path):
    _share(tmp_path, _sev(warning=["a", "b"]))
    proc = _run(_write(tmp_path / "in", _sev(critical=["a", "b"])), tmp_path / "out")
    assert proc.returncode == 0 and proc.stderr.count("WARN: the threshold key") == 2, proc.stderr
    proc = _run(_write(tmp_path / "in", _sev(warning=["a"], critical=["b"])), tmp_path / "out")
    assert proc.returncode == 0, proc.stderr


def test_another_alert_of_another_severity_is_no_replacement(tmp_path):
    _share(tmp_path, _sev(warning=["a"]))
    proc = _run(_write(tmp_path / "in", _sev(critical=["b"])), tmp_path / "out")
    assert proc.returncode == 2 and "these rules do not have Lag (warning)" in proc.stderr, proc.stderr


def _lags(ns, old=True):
    return [_rule("Lag", f'lag{{namespace="{ns}"}} > 10'), *[_rule("Lag", f'lag_old{{namespace="{ns}"}} > 20')] * (
        old and ns == "shop-3")]


def _keys(rows):
    return {r["namespace"]: r["threshold_key"] for r in _of(rows, "replaced") if r["namespace"] != "shop-3"}


def test_keeping_one_tenants_alert_leaves_the_others_threshold_keys(tmp_path):
    """What they set under the key would be read no more."""
    tenants = {ns: _lags(ns) for ns in SHOPS}
    _, _, before = _share(tmp_path, tenants)
    proc = _run(tmp_path / "in", tmp_path / "out", *_keep(tmp_path, ("shop-3", "Lag")))
    assert proc.returncode == 0 and "WARN: the threshold key" not in proc.stderr, proc.stderr
    after = list(csv.DictReader((tmp_path / "out" / "phase2-rules" / "shared-rules.csv").open(encoding="utf-8")))
    assert _keys(before) == _keys(after) and len(_keys(after)) == 2
    assert all(k.startswith("migrated_warning_lag_") for k in _keys(after).values())


def test_naming_one_that_cannot_be_shared_changes_no_shared_rule(tmp_path):
    """It says nothing of its install's name, as it does without --keep."""
    (tmp_path / "in").mkdir()
    for ns, group, name in (("shop-1", "pg-rw", "pg"), ("shop-2", "db-rw", "db"), ("shop-3", "ora", "ora")):
        (tmp_path / "in" / f"{ns}.yaml").write_text(yaml.safe_dump({"groups": [{"name": group, "rules": [
            {"record": "r:x", "expr": f'sum by (namespace) (x{{namespace="{ns}"}})'},
            _rule("Main", f'm{{namespace="{ns}",cluster="{group}"}} > 5'),
            _rule("Rec", f'r:x{{namespace="{ns}"}} * on (namespace) y{{namespace="{ns}",cluster="{name}"}} > 5')]}]}),
            encoding="utf-8")
    for out, more in (("out", ()), ("out2", _keep(tmp_path, ("shop-1", "Rec")))):
        assert _run(tmp_path / "in", tmp_path / out, *more).returncode == 0
    one, other = ((tmp_path / out / "phase2-rules" / "shared-rules.yaml").read_text(encoding="utf-8")
                  for out in ("out", "out2"))
    assert one == other


def test_a_threshold_key_that_changes_is_told(tmp_path):
    _share(tmp_path, {ns: _lags(ns, old=False) for ns in SHOPS})
    proc = _run(_write(tmp_path / "in", {ns: _lags(ns) for ns in SHOPS}), tmp_path / "out")
    assert proc.returncode == 0, proc.stderr
    assert "the threshold key migrated_warning_lag is migrated_warning_lag_" in proc.stderr
    assert "for 3 namespace(s), e.g. shop-1" in proc.stderr


def test_an_alert_that_stops_being_shared_has_to_be_named(tmp_path):
    """Its original may be gone: a second install in a namespace would end
    every alert of a switched tenant."""
    _share(tmp_path, THREE)
    rules, report = _write(tmp_path / "in", {**THREE, "more": _chart("shop-3")}), (
        tmp_path / "out" / "phase2-rules" / "shared-rules.csv")
    before = report.read_bytes()
    proc = _run(rules, tmp_path / "out")
    assert proc.returncode == 2 and report.read_bytes() == before
    assert "HighConnections (warning) of shop-3" in proc.stderr and "can no longer be shared (more than one install" in proc.stderr
    keep = _keep(tmp_path, *(("shop-3", a) for a in {r["alert"] for r in THREE["shop-3"]}))
    proc = _run(rules, tmp_path / "out", *keep)
    assert proc.returncode == 0 and "HighConnections (warning) of shop-3" in proc.stderr and "Load their originals again" in proc.stderr
    assert "Load their originals" not in _run(rules, tmp_path / "out", *keep).stderr    # said once


def test_a_drop_that_lost_its_alert_is_not_the_whole_namespace(tmp_path):
    proc = _run(_write(tmp_path / "in", THREE), tmp_path / "out", "--drop", "shop-1/")
    assert proc.returncode == 2 and "nothing after its `/`" in proc.stderr


def test_a_recording_rule_read_by_a_pattern_of_its_name_is_read(tmp_path):
    """It would go with what was replaced."""
    def rules(ns):
        return [{"record": "job:conn:sum", "expr": f'sum by (namespace) (conn{{namespace="{ns}"}})'},
                _rule("ByName", f'{{__name__=~"job:.*",namespace="{ns}"}} > 5'),
                _rule("ByAlerts", f'count({{__name__=~"ALERTS.*",namespace="{ns}"}}) > 5'),
                _rule("ByOther", f'{{__name__=~"conn|up_db",__name__!="job:conn:sum",namespace="{ns}"}} > 5'),
                _rule("Told", f'up_db{{namespace="{ns}"}} == 0', annotations={"is": '{{ query "job:conn:sum" }}'})]
    _, _, rows = _share(tmp_path, {ns: rules(ns) for ns in SHOPS})
    assert _kept(rows) == {
        "ByName": "reads the recording rule job:conn:sum of the same files",
        "ByAlerts": next(r["detail"] for r in rows if r["alert"] == "ByAlerts")}
    assert "reads the alerts themselves" in _kept(rows)["ByAlerts"]
    assert {r["detail"] for r in _of(rows, "recording")} == {
        "read by ByName, which stay; named in the text of Told"}


@pytest.mark.parametrize("before, after", [((80,), (90, 80)), ((80, 90), (90, 80))], ids=["added", "moved"])
def test_another_alert_does_not_take_the_place_of_the_shared_one(tmp_path, before, after):
    """As many are shared as before, and the one whose original is gone is not."""
    def two(numbers):
        return {ns: [_rule("High", f'conn{{namespace="{ns}"}} > {n}') for n in numbers] for ns in SHOPS}
    _, _, rows = _share(tmp_path, two(before))
    assert {r["expr"][-2:] for r in _of(rows, "replaced")} == {"80"}
    proc = _run(_write(tmp_path / "again", two(after)), tmp_path / "out")
    assert proc.returncode == 2 and "High (warning) of shop-1" in proc.stderr
    assert "can no longer be shared (the same alert, with another threshold" in proc.stderr


def test_the_same_rules_again_are_not_refused(tmp_path):
    """A severity that is written anew, classes only RE2 has, a very long one."""
    long = "|".join(f"pod-{i:06}" for i in range(14000))
    rules = {ns: [_rule("Sev", f'conn{{namespace="{ns}"}} > 80', labels={"severity": "{{ $labels.tenant }}"}),
                  _rule("Class", f'{{__name__=~"kube_[[:alpha:]]+",namespace="{ns}"}} > 80'),
                  _rule("Long", f'conn{{namespace="{ns}",pod=~"{long}"}} > 80')] for ns in SHOPS}
    limit = csv.field_size_limit(2**20)
    try:
        _, _, rows = _share(tmp_path, rules)
    finally:
        csv.field_size_limit(limit)
    assert not _kept(rows)
    proc = _run(tmp_path / "in", tmp_path / "out")
    assert proc.returncode == 0, proc.stderr[:500]


def test_who_reads_a_recording_rule_is_told_also_where_it_is_hard_to_see(tmp_path):
    """Its own name, a class of letters only RE2 has, and one not known here."""
    for name, alert, expr in (("same", "Lag", 'Lag{{namespace="{ns}"}} > 1'),
                              ("class", "Any", '{{__name__=~"[[:alpha:]]+",namespace="{ns}"}} > 1'),
                              ("other", "Any", '{{__name__=~"[^[:punct:]]+",namespace="{ns}"}} > 1')):
        (tmp_path / name).mkdir()
        _, _, rows = _share(tmp_path / name, {ns: [
            {"record": "Lag", "expr": f'max by (namespace) (lag{{namespace="{ns}"}})'},
            _rule(alert, expr.format(ns=ns))] for ns in SHOPS})
        assert {r["detail"] for r in _of(rows, "recording")} == {f"read by {alert}, which stay"}


def test_a_report_that_was_cut_short_is_not_taken_for_the_whole(tmp_path):
    """It would say that less was shared."""
    _share(tmp_path, {ns: _chart(ns) for ns in SHOPS})
    report = tmp_path / "out" / "phase2-rules" / "shared-rules.csv"
    text = report.read_text(encoding="utf-8")
    rules = _write(tmp_path / "in", {ns: _chart(ns) for ns in SHOPS[1:]})
    first = text.index(",replaced,")
    for cut in (text.index("\n") + 1, first, first - 20, text.rindex(",replaced,") + 20, text.rindex(",replaced,") - 20):
        report.write_text(text[:cut], encoding="utf-8")
        proc = _run(rules, tmp_path / "out")
        assert proc.returncode == 2 and "is not as onboard wrote it" in proc.stderr, (cut, proc.stderr)


def test_keeping_an_alert_of_no_namespace_says_that_it_stays(tmp_path):
    rules = _write(tmp_path / "in", {"shop-1": [*_chart("shop-1"), _rule("Dead", "vector(1)")]})
    proc = _run(rules, tmp_path / "out", *_keep(tmp_path, ("shop-1", "Dead")))
    assert proc.returncode == 2 and "Dead does not say which `namespace`" in proc.stderr


@pytest.mark.parametrize("left", [None, "alert,result\n"])
def test_an_earlier_report_that_cannot_be_read_is_no_empty_one(tmp_path, left):
    _share(tmp_path, THREE)
    report = tmp_path / "out" / "phase2-rules" / "shared-rules.csv"
    report.unlink()
    if left:
        report.write_text(left, encoding="utf-8")
    assert _run(tmp_path / "in", tmp_path / "out").returncode == 2


def test_nothing_to_share_writes_no_rule_file(tmp_path):
    shared, confd, rows = _share(tmp_path, {"shop-1": [_rule("Gone", 'absent(up{namespace="shop-1"})')]})
    assert shared is None and confd == {} and len(rows) == 1


def test_an_earlier_runs_override_does_not_stay_in_the_draft(tmp_path):
    _share(tmp_path, THREE)
    _share(tmp_path, THREE)     # its own files: replaced
    proc = _run(_write(tmp_path / "in", {ns: _chart(ns) for ns in SHOPS}), tmp_path / "out")
    assert proc.returncode == 2 and "holds shop-2.yaml" in proc.stderr


@pytest.mark.parametrize("argv, why", [
    (["--share-rules"], "needs --rule-files"),
    (["--share-rules", "--rule-files", "r", "--tenant-label", "cluster"], "needs --tenant-label namespace"),
    (["--rule-files", "r", "--config-dir", "c"], "read by --share-rules only"),
    (["--rule-files", "r", "--keep", "k"], "read by --share-rules only"),
    (["--rule-files", "r", "--drop", "k"], "read by --share-rules only"),
    (["--share-rules", "--rule-files", "r", "--tenant-label", "namespace",
      "--alertmanager-config", "a.yml"], "run them apart"),
])
def test_what_it_cannot_run_with_is_exit_2(tmp_path, argv, why):
    (tmp_path / "s.yml").write_text("scrape_configs: []\n", encoding="utf-8")
    proc = subprocess.run([sys.executable, str(OPS / "onboard_platform.py"), "--scrape-config",
                           "s.yml", "-o", "out", *argv], cwd=tmp_path, capture_output=True,
                          text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 2 and why in proc.stderr, proc.stderr
    assert not (tmp_path / "out").exists()


def test_an_unread_rule_file_ends_the_run(tmp_path):
    rules = _write(tmp_path / "in", {"shop-1": _chart("shop-1")})
    (rules / "bad.yaml").write_text("groups: [{name: g, rules: [{alert: A, expr: 'sum('}]}]\n",
                                    encoding="utf-8")
    proc = _run(rules, tmp_path / "out")
    assert proc.returncode == 2 and "needs every rule file read" in proc.stderr
    assert not (tmp_path / "out").exists()


def test_json_carries_the_rows_and_dry_run_writes_nothing(tmp_path):
    proc = _run(_write(tmp_path / "in", THREE), tmp_path / "out", "--dry-run", "--json")
    assert proc.returncode == 0, proc.stderr
    rows = json.loads(proc.stdout)["phases"]["phase2"]["summary"]["shared_rules"]
    assert {r["alert"]: r["overrides"] for r in _of(rows, "shared")} == {
        "HighConnections": 1, "Restarted": 0, "Offline": 0}
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("alert, severity, key", [
    ("CNPGClusterHighConnectionsWarning", "warning", "migrated_warning_cnpg_cluster_high_connections"),
    ("HighLoad", "critical", "migrated_critical_high_load"),
    ("disk full (90%)", None, "migrated_disk_full_90"),
    ("Lag", "{{ $labels.level }}", "migrated_lag"),
    ("HighLoadCritical", None, "migrated_high_load_critical_alert"),
    ("HighLoadCritical", "warning", "migrated_warning_high_load_critical_alert"),
])
def test_threshold_keys(alert, severity, key):
    assert _rule_share.threshold_key(alert, severity) == key
