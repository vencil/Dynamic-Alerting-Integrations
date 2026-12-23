"""Tests for check_cluster_identity.py — rules keep `da_cluster` where they keep an identity (#4097).

Pinned contracts
----------------
1. the masking shape (headline): `a unless on(tenant, instance) b` with both
   sides exporter series is `on-drops-cluster`; with `da_cluster` in the
   matching it is clean.
2. `by (tenant…)` over exporter series is `by-drops-cluster`; with
   `da_cluster` it is clean; a grouping that names no identity label
   (`count(x)`, `sum by (pack)`) is a fleet-wide figure and is clean.
3. `without (da_cluster)` and `ignoring (da_cluster)` are findings.
4. threshold-exporter's series are one per tenant: joining exporter series
   to them with `on(tenant) group_left` is clean, and aggregating them by
   tenant is clean.
5. only the FIRST place the label is dropped is reported: what reads a
   result that already lost it is not a second finding.
6. a recorded series has the scope of the rule that records it, through a
   chain of rules.
7. `up` follows its `job`; a metric nobody classified is held to the contract.
8. a finding fails and there is nowhere to list it: no baseline file is read
   and `--generate` is not a flag.
9. a per-cluster series joined to a one-per-tenant series `on (tenant)`
   must be the "many" side (`group_left`); without it Prometheus refuses the
   match as soon as there are two clusters.
10. two rules of one name with the same finding are counted, so fixing one
    changes the entry.
11. the shipped tree has no finding, and the scan read the real rule packs
    ("no finding" alone cannot be the evidence).
"""
from __future__ import annotations

import json

import yaml
import sys
from pathlib import Path

import pytest

import _lib_consumer_read  # noqa: E402
import check_cluster_identity as cid  # noqa: E402

pytestmark = pytest.mark.usefixtures("da_read_env")


def found(expr: str, records: "dict[str, str] | None" = None) -> "list[tuple[str, str]]":
    out: "list[tuple[str, str]]" = []
    cid.judge(_lib_consumer_read.promql_shape([expr])[0], records or {}, out)
    return out


def scope(expr: str, records: "dict[str, str] | None" = None):
    return cid.judge(_lib_consumer_read.promql_shape([expr])[0], records or {}, [])


def test_masking_join_is_the_headline_finding():
    masked = ("max by (tenant, da_cluster, instance) (db_expected) "
              "unless on (tenant, instance) max by (tenant, da_cluster, instance) (db_up == 1)")
    assert found(masked) == [(cid.ON_DROPS, "tenant,instance")]
    fixed = masked.replace("on (tenant, instance)", "on (tenant, da_cluster, instance)")
    assert found(fixed) == []


@pytest.mark.parametrize("expr, want", [
    ("sum by (tenant) (rate(db_deadlocks_total[5m]))", [(cid.BY_DROPS, "tenant")]),
    ("max by (tenant, instance) (db_up)", [(cid.BY_DROPS, "tenant,instance")]),
    ("max by (namespace, pod) (kube_pod_status_ready)", [(cid.BY_DROPS, "namespace,pod")]),
    ("sum by (tenant, da_cluster) (rate(db_deadlocks_total[5m]))", []),
    ("count(db_up)", []),
    ("sum by (pack) (db_up)", []),
    ("topk by (tenant) (3, db_up)", [(cid.BY_DROPS, "tenant")]),
    # a selecting aggregation returns its input's series, labels and all: the
    # aggregation around it is where the label goes
    ("sum by (tenant) (topk(3, db_up))", [(cid.BY_DROPS, "tenant")]),
    ("max by (tenant) (bottomk(1, db_up))", [(cid.BY_DROPS, "tenant")]),
    ("sum by (tenant, da_cluster) (topk(3, db_up))", []),
    ("sum by (tenant) (topk by (tenant) (3, db_up))",
     [(cid.BY_DROPS, "tenant"), (cid.BY_DROPS, "tenant")]),
    # a date function over a vector keeps the vector's labels
    ("sum by (tenant) (month(db_last_backup_timestamp))", [(cid.BY_DROPS, "tenant")]),
    ("sum by (tenant) (db_up * month())", [(cid.BY_DROPS, "tenant")]),
])
def test_grouping(expr, want):
    assert found(expr) == want


def test_without_and_ignoring_the_cluster_label():
    assert found("sum without (da_cluster) (db_up)") == [(cid.WITHOUT_CLUSTER, "da_cluster")]
    assert found("sum without (pod) (db_up)") == []
    assert found("db_up and ignoring (da_cluster) db_ok") == [(cid.IGNORING_CLUSTER, "da_cluster")]
    assert found("db_up and ignoring (pod) db_ok") == []


def test_tenant_scoped_platform_series_join_on_tenant():
    expr = ('max by (tenant, da_cluster) (db_sessions) > on (tenant) group_left '
            'max by (tenant) (user_threshold{metric="sessions"})')
    assert found(expr) == []
    assert scope(expr) == cid.CLUSTER
    assert found('max by (tenant) (user_state_filter{filter="maintenance"})') == []
    assert scope("tenant_metadata_info") == cid.FLAT


def test_only_the_first_drop_is_reported():
    expr = ("(max by (tenant) (db_a)) unless on (tenant) (max by (tenant) (db_b))")
    assert found(expr) == [(cid.BY_DROPS, "tenant"), (cid.BY_DROPS, "tenant")]


def test_recorded_series_take_their_rules_scope():
    assert found("tenant:x:max > on (tenant) group_left tenant:alert_threshold:x",
                 {"tenant:x:max": cid.FLAT, "tenant:alert_threshold:x": cid.FLAT}) == []
    # `{__name__="x"}` is the same series as `x`: the parser leaves the name in the matcher
    assert found('sum by (tenant) ({__name__="tenant:x:max"})', {"tenant:x:max": cid.FLAT}) == []
    assert found('sum by (tenant) ({__name__="db_up"})') == [(cid.BY_DROPS, "tenant")]
    assert found('sum by (tenant) ({__name__=~"tenant:x:.*"})', {"tenant:x:max": cid.FLAT}) == [
        (cid.BY_DROPS, "tenant")]      # a pattern is nobody's name: held to the contract
    both = {"a:b": cid.CLUSTER, "c:d": cid.CLUSTER}
    assert found("a:b unless on (tenant, instance) c:d", both) == [(cid.ON_DROPS, "tenant,instance")]
    # A flat record read with `da_cluster!=""` is the copies other Prometheus
    # servers sent, each with its cluster (KubernetesTenantScopeMissing, #4990).
    flat = {"tenant:ns:info": cid.FLAT}
    assert scope('tenant:ns:info{da_cluster!=""}', flat) == cid.CLUSTER
    assert found('group by (da_cluster) (up{job="tenant-exporters"}) unless on (da_cluster) '
                 'group by (da_cluster) (tenant:ns:info{da_cluster!=""})', flat) == []
    assert found('group by (da_cluster) (up{job="tenant-exporters"}) unless on (da_cluster) '
                 'group by (da_cluster) (tenant:ns:info)', flat) == [(cid.ON_FLAT, "da_cluster")]


def test_up_follows_its_job_and_the_unclassified_are_held():
    assert scope('up{job="tenant-exporters"}') == cid.CLUSTER
    assert scope('up{job="threshold-exporter"}') == cid.FLAT
    assert scope("up") == cid.CLUSTER
    # a job nobody listed is an exporter's, not the platform's
    assert scope('up{job="mysqld-exporter"}') == cid.CLUSTER
    assert scope('scrape_duration_seconds{job="mysqld-exporter"}') == cid.CLUSTER
    assert scope('scrape_duration_seconds{job="prometheus"}') == cid.FLAT
    assert scope("upstream_requests_total") == cid.CLUSTER and not cid.is_per_target("upstream_x")
    assert scope("some_metric_nobody_listed") == cid.CLUSTER
    assert scope("prometheus_rule_evaluation_failures_total") == cid.FLAT
    assert scope("kube_pod_info") == cid.CLUSTER
    assert scope('ALERTS{alertstate="firing"}') == cid.FLAT
    assert scope("absent(db_up)") == cid.FLAT


@pytest.mark.parametrize("label", sorted(cid.IDENTITY_LABELS))
def test_every_identity_label_is_one(label):
    assert found(f"max by ({label}) (db_up)") == [(cid.BY_DROPS, label)]
    assert found(f"db_up unless on ({label}) db_ok") == [(cid.ON_DROPS, label)]


@pytest.mark.parametrize("expr, want", [
    # set operators: the left side's series come out
    ("db_up and on (tenant) user_state_filter", cid.CLUSTER),
    ("user_state_filter unless on (tenant) db_up", cid.FLAT),
    ("user_state_filter and on (tenant) db_up", cid.FLAT),
    ("user_state_filter or db_up", cid.CLUSTER),
    ("db_up or user_state_filter", cid.CLUSTER),
    ("user_state_filter or tenant_metadata_info", cid.FLAT),
    # a scalar on one side: the vector's scope
    ("db_up > 5", cid.CLUSTER), ("5 < db_up", cid.CLUSTER), ("user_threshold > 5", cid.FLAT),
    # the "many" side's series come out
    ("db_up * on (tenant) group_left user_threshold", cid.CLUSTER),
    ("user_threshold * on (tenant) group_right db_up", cid.CLUSTER),
    ("user_threshold * on (tenant) group_left () tenant_metadata_info", cid.FLAT),
    # one-to-one on(...) keeps only the matched labels
    ("db_up / on (tenant, da_cluster, instance) db_total", cid.CLUSTER),
    ("db_up / db_total", cid.CLUSTER),
    ("db_up / on (tenant) db_total", cid.FLAT),
    ("db_up / on (tenant) user_threshold", cid.FLAT),
    ("histogram_quantile(0.9, db_bucket)", cid.CLUSTER),
    # calls and the rest
    ("rate(db_x_total[5m])", cid.CLUSTER),
    ("clamp_min(user_threshold, 0)", cid.FLAT),
    ('label_replace(db_up, "a", "$1", "b", "(.*)")', cid.CLUSTER),
    ("max_over_time(db_up[5m:1m])", cid.CLUSTER),
    ("-db_up", cid.CLUSTER),
    ("sum without (pod) (db_up)", cid.CLUSTER),
    ("sum without (pod) (user_threshold)", cid.FLAT),
    ("absent(db_up)", cid.FLAT),
    ("scalar(db_up) * user_threshold", cid.FLAT),
    ("topk(3, db_up)", cid.CLUSTER), ("bottomk(2, db_up)", cid.CLUSTER),
    ("topk without (da_cluster) (3, db_up)", cid.CLUSTER),
    ("sum(db_up)", cid.FLAT),
    ("month(db_ts)", cid.CLUSTER), ("day_of_week(user_threshold)", cid.FLAT),
    ("month()", cid.FLAT), ("day_of_week()", cid.FLAT),   # vector(time()): no labels, a vector
    ("time()", None), ("pi()", None),
    ("vector(1)", cid.FLAT),
    ('label_replace(vector(1), "tenant", "t", "__name__", ".*")', cid.FLAT),
    # the two shapes that say what they carry themselves (ADR-401 §Contract item 6)
    ('db_up{da_cluster=""}', cid.FLAT), ('up{job="tenant-exporters", da_cluster=""}', cid.FLAT),
    ('db_up{da_cluster="east"}', cid.CLUSTER), ('db_up{da_cluster!=""}', cid.CLUSTER),
    ('db_up{da_cluster=~""}', cid.CLUSTER),   # only the equality matcher is taken as "none"
    # copied off a source label: only when every series under it has that label
    ('label_replace(user_threshold{expected_cluster!=""}, "da_cluster", "$1", "expected_cluster", "(.+)")',
     cid.CLUSTER),
    ('label_replace(max by (tenant, expected_cluster) (user_threshold{expected_cluster!=""}), '
     '"da_cluster", "$1", "expected_cluster", "(.+)")', cid.CLUSTER),
    # … and every aggregation on the way keeps it: one that dropped the source
    # label leaves label_replace nothing to copy
    ('label_replace(max by (tenant, pack) (user_threshold{expected_cluster!=""}), '
     '"da_cluster", "$1", "expected_cluster", "(.+)")', cid.FLAT),
    ('label_replace(max without (expected_cluster) (user_threshold{expected_cluster!=""}), '
     '"da_cluster", "$1", "expected_cluster", "(.+)")', cid.FLAT),
    ('label_replace(max without (instance, pod) (user_threshold{expected_cluster!=""}), '
     '"da_cluster", "$1", "expected_cluster", "(.+)")', cid.CLUSTER),
    ('label_replace(topk by (tenant) (1, user_threshold{expected_cluster!=""}), '
     '"da_cluster", "$1", "expected_cluster", "(.+)")', cid.CLUSTER),
    ('label_replace(user_threshold, "da_cluster", "$1", "expected_cluster", "(.+)")', cid.FLAT),
    ('label_replace(user_threshold{expected_cluster=~".*"}, "da_cluster", "$1", "expected_cluster", "(.+)")',
     cid.FLAT),
    ('label_replace(user_threshold{expected_cluster!=""} or user_silent_mode, '
     '"da_cluster", "$1", "expected_cluster", "(.+)")', cid.FLAT),
    ('label_replace(user_threshold, "da_cluster", "east", "", "")', cid.CLUSTER),
    ('label_replace(user_threshold, "da_cluster", "", "", "")', cid.FLAT),
    ('label_replace(user_threshold, "cluster", "$1", "da_cluster", "(.+)")', cid.FLAT),
    ('label_join(user_threshold, "da_cluster", "-", "a", "b")', cid.FLAT),
])
def test_scope_of_each_shape(expr, want):
    assert scope(expr) == want


def test_what_is_under_a_node_is_judged_too():
    # an aggregation's parameter, a call's argument, a scalar comparison's vector
    assert found("topk(scalar(max by (tenant) (db_up)), db_other)") == [(cid.BY_DROPS, "tenant")]
    assert found("clamp_min(max by (tenant) (db_up), 0)") == [(cid.BY_DROPS, "tenant")]
    assert found("5 < max by (tenant) (db_up)") == [(cid.BY_DROPS, "tenant")]
    assert found("sum by (tenant, da_cluster) (sum without (pod) (db_up))") == []
    assert found("sum by (tenant) (sum without (pod) (db_up))") == [(cid.BY_DROPS, "tenant")]
    # ignoring / on with one flat side are not the both-sides findings
    assert found("db_up and ignoring (da_cluster) user_state_filter") == []
    assert found("db_up unless on (tenant) user_state_filter") == []


@pytest.mark.parametrize("expr, want", [
    ("max by (tenant, da_cluster) (db_x) > on (tenant) max by (tenant) (user_threshold)",
     [(cid.ONE_SIDE, "tenant")]),
    ("max by (tenant) (user_threshold) < on (tenant) group_left max by (tenant, da_cluster) (db_x)",
     [(cid.ONE_SIDE, "tenant")]),
    ("max by (tenant, da_cluster) (db_x) > on (tenant) group_left max by (tenant) (user_threshold)", []),
    ("max by (tenant) (user_threshold) < on (tenant) group_right max by (tenant, da_cluster) (db_x)", []),
    ("max by (tenant, da_cluster) (db_x) and on (tenant) user_state_filter", []),
    ("count by (da_cluster) (db_x) > on () group_left count(user_threshold)", []),
    ('max by (tenant, da_cluster) (db_x) > on (tenant) label_replace(vector(1), "tenant", "t", "", "")',
     [(cid.ONE_SIDE, "tenant")]),
    ('max by (tenant, da_cluster) (db_x) > on (tenant) label_replace(month(), "tenant", "t", "", "")',
     [(cid.ONE_SIDE, "tenant")]),
    ('label_replace(month(), "tenant", "t", "", "") * on (tenant) group_right max by (tenant, da_cluster) (db_x)',
     []),
])
def test_a_per_cluster_side_must_be_the_many_side(expr, want):
    assert found(expr) == want


def _good_tree() -> dict:
    return _lib_consumer_read.promql_shape(
        ["sum by (tenant) (rate(x_total[5m])) > on (tenant) group_left topk(1, y)"])[0]


@pytest.mark.parametrize("break_it", [
    lambda t: t.pop("matching"),                                  # a key its kind must carry
    lambda t: t.__setitem__("kind", "something-new"),             # a kind this reader does not know
    lambda t: t.__setitem__("start", "0"),                        # an offset that is no number
    lambda t: t["matching"].__setitem__("labels", "tenant"),      # labels that are no list
    lambda t: t["lhs"].__setitem__("without", "no"),              # `without` that is no bool
    lambda t: t["lhs"]["expr"].__setitem__("args", None),         # a call without arguments list
    lambda t: t["lhs"]["expr"]["args"][0].__setitem__("range", 1),  # a selector's range flag
    lambda t: t["rhs"].__setitem__("param", "1"),                 # a parameter that is no node
    lambda t: t["lhs"].__setitem__("expr", {"kind": "paren", "start": 0, "end": 1}),  # a child cut short
    lambda t: t.__setitem__("kind", []),                          # a kind that is no string
    lambda t: t["lhs"]["expr"].__setitem__("name", []),           # a call whose name is no string
    lambda t: t.__setitem__("op", 1),                             # an operator that is no string
    lambda t: t.__setitem__("bool", "false"),                     # `bool` that is no bool
    lambda t: t["lhs"].__setitem__("labels", ["tenant", 1]),      # a label that is no string
    lambda t: t["matching"].__setitem__("include", [None]),       # a carried label that is no string
    lambda t: t["lhs"]["expr"]["args"][0].__setitem__("matchers", [{"name": "a"}]),  # a matcher cut short
], ids=["missing-key", "unknown-kind", "offset", "labels", "without", "args", "range",
        "param", "truncated-child", "kind-type", "name-type", "op-type", "bool-type",
        "label-type", "include-type", "matcher"])
def test_a_tree_of_another_shape_is_not_taken(break_it, monkeypatch):
    """A da-read older or newer than this reader prints another shape: that
    is "could not read" by name, never a tree with a hole a check would read
    as "no grouping here"."""
    assert _lib_consumer_read._is_shape(_good_tree())
    bad = _good_tree()
    break_it(bad)
    assert not _lib_consumer_read._is_shape(bad)
    monkeypatch.setattr(_lib_consumer_read, "_run", lambda *a, **k: {"documents": [[bad]]})
    with pytest.raises(_lib_consumer_read.ConsumerReadError, match="one tree per expression"):
        _lib_consumer_read.promql_shape(["x"])


@pytest.mark.parametrize("answer", [{}, {"documents": []}, {"documents": [[]]},
                                    {"documents": [[], []]}, {"documents": "x"}])
def test_an_answer_without_one_tree_per_expression_is_not_taken(answer, monkeypatch):
    monkeypatch.setattr(_lib_consumer_read, "_run", lambda *a, **k: answer)
    with pytest.raises(_lib_consumer_read.ConsumerReadError, match="one tree per expression"):
        _lib_consumer_read.promql_shape(["x"])


def test_an_unparsable_expression_is_refused_by_name():
    with pytest.raises(_lib_consumer_read.InputRefused):
        _lib_consumer_read.promql_shape(["sum by ("])


def _tree(tmp_path: Path, rules: "list[tuple[str, str]]") -> Path:
    packs = tmp_path / "rule-packs"
    packs.mkdir()
    body = "\n".join(
        f"      - {'record' if ':' in n else 'alert'}: {n}\n        expr: {json.dumps(e)}"
        for n, e in rules)
    (packs / "rule-pack-x.yaml").write_text(f"groups:\n  - name: g\n    rules:\n{body}\n",
                                            encoding="utf-8")
    return tmp_path


def test_an_alert_that_is_an_or_carries_both_sides_scopes(tmp_path):
    """An alert that is `a or b` fires from either side with that side's
    labels: `rule_scopes` lists both (parentheses and nested `or`s seen
    through), where `judge` holds the whole expression to the contract."""
    root = _tree(tmp_path, [
        ("XPerClusterOrTenant", "(max by (tenant, da_cluster) (x_up)) or (user_threshold unless on (tenant) x_up)"),
        ("XNested", "user_threshold or ((tenant_metadata_info) or max by (tenant, da_cluster) (x_up))"),
        ("XBothCluster", "x_a or x_b"),
        ("XBothFlat", "user_threshold or tenant_metadata_info"),
        ("XNotAnOr", "max by (tenant, da_cluster) (x_up) unless on (tenant) (user_threshold or x_b)"),
    ])
    _records, alerts = cid.rule_scopes(root)
    assert alerts == {
        "XPerClusterOrTenant": {cid.CLUSTER, cid.FLAT},
        "XNested": {cid.CLUSTER, cid.FLAT},
        "XBothCluster": {cid.CLUSTER},
        "XBothFlat": {cid.FLAT},
        "XNotAnOr": {cid.CLUSTER},
    }
    assert scope("(max by (tenant, da_cluster) (x_up)) or (user_threshold unless on (tenant) x_up)") == cid.CLUSTER


def test_the_shipped_absence_alert_is_per_cluster_and_per_tenant():
    """TenantExporterAbsent: per cluster for `kind@cluster` entries, per
    tenant for a kind declared alone — both, not one."""
    _records, alerts = cid.rule_scopes()
    assert alerts["TenantExporterAbsent"] == {cid.CLUSTER, cid.FLAT}
    assert alerts["TenantExporterUndeclared"] == {cid.CLUSTER}
    assert alerts["MassExporterOutage"] == {cid.FLAT}


def test_scopes_settle_through_a_chain_of_recording_rules(tmp_path):
    root = _tree(tmp_path, [
        ("XDown", "tenant:x:c unless on (tenant, instance) tenant:x:b"),
        ("tenant:x:c", "tenant:x:b * 2"),
        ("tenant:x:b", "tenant:x:a + 0"),
        ("tenant:x:a", "max by (tenant, da_cluster, instance) (x_up)"),
    ])
    assert cid.findings(root) == {"rule-pack-x.yaml": ["g / XDown: on-drops-cluster (tenant,instance)"]}


def test_a_chain_that_ends_flat_is_flat_all_the_way(tmp_path):
    """The default for a name not settled yet is cluster; a chain whose root
    is flat has to be propagated to be read right, in whatever order the
    rules are written."""
    root = _tree(tmp_path, [
        ("XHigh", "max by (tenant) (tenant:x:c)"),
        ("tenant:x:c", "tenant:x:b * 2"),
        ("tenant:x:b", "tenant:x:a + 0"),
        ("tenant:x:a", "max by (tenant) (user_threshold)"),
    ])
    assert cid.findings(root) == {}


def test_a_record_without_a_colon_is_still_a_record(tmp_path):
    packs = tmp_path / "rule-packs"
    packs.mkdir()
    (packs / "rule-pack-x.yaml").write_text(
        "groups:\n  - name: g\n    rules:\n"
        "      - record: plain_info\n        expr: max by (tenant) (user_threshold)\n"
        "      - alert: XHigh\n        expr: max by (tenant) (plain_info) > 0\n", encoding="utf-8")
    assert cid.findings(tmp_path) == {}


def test_a_name_recorded_with_two_scopes_is_held_to_the_contract(tmp_path):
    for order in ((0, 1), (1, 0)):
        root = tmp_path / f"o{order[0]}"
        root.mkdir()
        recs = [("tenant:x:a", "max by (tenant) (user_threshold)"),
                ("tenant:x:a", "max by (tenant, da_cluster) (x_up)")]
        _tree(root, [recs[order[0]], recs[order[1]], ("XHigh", "max by (tenant) (tenant:x:a)")])
        assert cid.findings(root) == {
            "rule-pack-x.yaml": ["g / XHigh: by-drops-cluster (tenant)"]}, order


def test_same_named_rules_are_counted_together(tmp_path, monkeypatch):
    root = _tree(tmp_path, [("XDown", "max by (tenant) (x_up) == 0"),
                            ("XDown", "max by (tenant) (x_up) == 0")])
    assert cid.findings(root) == {"rule-pack-x.yaml": ["g / XDown: by-drops-cluster (tenant) ×2"]}
    monkeypatch.setattr(cid, "PROJECT_ROOT", root)
    assert cid.check() == cid.EXIT_VIOLATION
    _tree_rewrite = (root / "rule-packs" / "rule-pack-x.yaml")
    _tree_rewrite.write_text(_tree_rewrite.read_text(encoding="utf-8").replace(
        "max by (tenant) (x_up) == 0", "max by (tenant, da_cluster) (x_up) == 0", 1), encoding="utf-8")
    # fixing one of the two changes the entry: the other does not hide behind it
    assert cid.findings(root) == {"rule-pack-x.yaml": ["g / XDown: by-drops-cluster (tenant)"]}
    assert cid.check() == cid.EXIT_VIOLATION


def test_repeats_in_one_rule_are_counted(tmp_path):
    root = _tree(tmp_path, [("XDown", "max by (tenant) (x_a) + on (tenant) max by (tenant) (x_b)")])
    assert cid.findings(root) == {"rule-pack-x.yaml": ["g / XDown: by-drops-cluster (tenant) ×2"]}


@pytest.mark.parametrize("expr, want", [
    ("max by (tenant, da_cluster) (x_up) > on (tenant, da_cluster) group_left user_threshold",
     [("on-cluster-with-flat-side", "tenant,da_cluster")]),
    ("max by (tenant, da_cluster) (x_up) unless on (tenant, da_cluster) (user_state_filter == 1)",
     [("on-cluster-with-flat-side", "tenant,da_cluster")]),
    ("max by (tenant, da_cluster) (x_up) > on (tenant) group_left user_threshold", []),
    ("max by (tenant, da_cluster) (x_a) and on (tenant, da_cluster) max by (tenant, da_cluster) (x_b)", []),
    ("user_threshold and on (tenant, da_cluster) user_state_filter", []),
], ids=["threshold-join", "maintenance-unless", "on-tenant-is-right", "both-per-cluster", "both-flat"])
def test_a_per_tenant_series_is_not_matched_on_the_cluster_label(expr, want):
    found = []
    cid.judge(_lib_consumer_read.promql_shape([expr])[0], {}, found)
    assert found == want


_EXPECTED = ('label_replace(max by (tenant, pack, expected_cluster) (user_threshold{expected_cluster!=""}), '
             '"da_cluster", "$1", "expected_cluster", "(.+)")')
#: the same without `expected_cluster!=""`: the rows that declare no cluster
#: come out of the label_replace without one
_EXPECTED_UNGUARDED = _EXPECTED.replace('{expected_cluster!=""}', "")
#: the same with the source label aggregated away before it is copied:
#: label_replace finds no `expected_cluster` and writes no `da_cluster`
_EXPECTED_DROPPED = _EXPECTED.replace("max by (tenant, pack, expected_cluster)", "max by (tenant, pack)")


@pytest.mark.parametrize("expr, want", [
    # expected in a cluster, against presence per cluster: the contract
    (_EXPECTED + ' unless on (tenant, pack, da_cluster) db_up', []),
    # … and against presence that carries no cluster: a flat side, matched per tenant
    (_EXPECTED + ' unless on (tenant, pack) db_up{da_cluster=""}', []),
    # the cluster dropped from the match against presence that HAS one: the masking
    (_EXPECTED + ' unless on (tenant, pack) db_up', [("on-drops-cluster", "tenant,pack")]),
    # rows that declare no cluster let into the per-cluster match: nothing
    # satisfies them, every tenant that wrote the kind alone alerts forever
    (_EXPECTED_UNGUARDED + ' unless on (tenant, pack, da_cluster) db_up',
     [("on-cluster-with-flat-side", "tenant,pack,da_cluster")]),
    # the source label aggregated away before the copy: no row has a cluster,
    # and none can match presence on it
    (_EXPECTED_DROPPED + ' unless on (tenant, pack, da_cluster) db_up',
     [("on-cluster-with-flat-side", "tenant,pack,da_cluster")]),
    # the declared cluster never copied: a flat side matched on the cluster label
    ('max by (tenant, pack, expected_cluster) (user_threshold) unless on (tenant, pack, da_cluster) db_up',
     [("on-cluster-with-flat-side", "tenant,pack,da_cluster")]),
    # presence with no cluster matched on the cluster label never matches
    (_EXPECTED + ' unless on (tenant, pack, da_cluster) db_up{da_cluster=""}',
     [("on-cluster-with-flat-side", "tenant,pack,da_cluster")]),
], ids=["per-cluster", "unlabelled-presence", "match-drops-cluster", "undeclared-rows-let-in",
        "source-label-aggregated-away", "cluster-not-copied", "unlabelled-on-cluster"])
def test_expected_in_a_cluster_is_matched_per_cluster(expr, want):
    assert found(expr) == want


def _declared_tree(tmp_path: Path, comment: str, expr: str, between: str = "") -> Path:
    packs = tmp_path / "rule-packs"
    packs.mkdir()
    (packs / "rule-pack-x.yaml").write_text(
        "groups:\n  - name: g\n    rules:\n"
        f"      {comment}\n{between}      - alert: XNoPrimary\n        expr: {json.dumps(expr)}\n",
        encoding="utf-8")
    return tmp_path


_TENANT_WIDE = "count by (tenant, da_cluster) (x_a) and on (tenant) count by (tenant) (x_b)"


def test_a_declared_tenant_wide_read_is_not_a_finding(tmp_path):
    root = _declared_tree(
        tmp_path, "# da_cluster: tenant-wide by-drops-cluster (tenant) — asked of all clusters on purpose",
        _TENANT_WIDE)
    assert cid.findings(root) == {} and cid.stale_declarations(root) == []
    # … and without the comment the same rule is one
    plain = _tree(tmp_path / "plain", [("XNoPrimary", _TENANT_WIDE)]) if (tmp_path / "plain").mkdir() is None else None
    assert cid.findings(plain) == {"rule-pack-x.yaml": ["g / XNoPrimary: by-drops-cluster (tenant)"]}


def test_a_declaration_excuses_only_the_finding_it_names(tmp_path):
    root = _declared_tree(
        tmp_path, "# da_cluster: tenant-wide by-drops-cluster (tenant) — on purpose",
        "max by (tenant, instance) (x_a) and on (tenant) count by (tenant) (x_b)")
    assert cid.findings(root) == {
        "rule-pack-x.yaml": ["g / XNoPrimary: by-drops-cluster (tenant,instance)"]}


def test_a_declaration_is_counted_once(tmp_path):
    root = _declared_tree(
        tmp_path, "# da_cluster: tenant-wide by-drops-cluster (tenant) — on purpose",
        "count by (tenant) (x_a) and on (tenant) count by (tenant) (x_b)")
    assert cid.findings(root) == {"rule-pack-x.yaml": ["g / XNoPrimary: by-drops-cluster (tenant)"]}


@pytest.mark.parametrize("comment, expr, between, says", [
    ("# da_cluster: tenant-wide by-drops-cluster (tenant) — on purpose",
     "count by (tenant, da_cluster) (x_a)", "", "has 0 such finding"),
    ("# da_cluster: tenant-wide by-drops-cluster (tenant)", _TENANT_WIDE, "", "needs a reason"),
    ("# da_cluster: tenant-wide by-drops-cluster (tenant) —", _TENANT_WIDE, "", "needs a reason"),
    ("# da_cluster: tenant-wide by-drops-cluster (tenant) — on purpose", _TENANT_WIDE,
     "      - alert: Other\n        expr: vector(1)\n", "has 0 such finding"),
], ids=["nothing-to-excuse", "no-reason", "empty-reason", "above-another-rule"])
def test_a_declaration_that_excuses_nothing_fails(tmp_path, monkeypatch, capsys, comment, expr, between, says):
    root = _declared_tree(tmp_path, comment, expr, between)
    assert any(says in x for x in cid.stale_declarations(root))
    monkeypatch.setattr(cid, "PROJECT_ROOT", root)
    assert cid.check() == cid.EXIT_VIOLATION
    assert "excuse nothing" in capsys.readouterr().out


def test_a_declaration_belongs_to_the_rule_below_it_not_to_its_namesake(tmp_path):
    """Two rules of one name (warning, critical): the declaration above the
    first does not excuse the second."""
    packs = tmp_path / "rule-packs"
    packs.mkdir()
    (packs / "rule-pack-x.yaml").write_text(
        "groups:\n  - name: g\n    rules:\n"
        "      # da_cluster: tenant-wide by-drops-cluster (tenant) — on purpose\n"
        "      - alert: X\n        expr: max by (tenant, da_cluster) (x_up) == 0\n"
        "      - alert: X\n        expr: max by (tenant) (x_up) == 0\n", encoding="utf-8")
    assert cid.findings(tmp_path) == {"rule-pack-x.yaml": ["g / X: by-drops-cluster (tenant)"]}
    assert any("has 0 such finding" in x for x in cid.stale_declarations(tmp_path))


@pytest.mark.parametrize("comment, says", [
    ("# da_cluster: tenant-wide on-cluster-with-flat-side (tenant,da_cluster) — on purpose",
     "cannot be declared"),
    ("# da_cluster: tenant-wide one-side-needs-group (tenant) — on purpose", "cannot be declared"),
    ("# da_cluster: tenant-wide by-drops-cluster tenant — on purpose", "not read as a declaration"),
    ("# da_cluster : tenant-wide by-drops-cluster (tenant) — on purpose", "not read as a declaration"),
], ids=["a-rule-that-does-not-work", "needs-group", "no-parentheses", "stray-space"])
def test_a_declaration_that_is_not_one_is_reported_and_excuses_nothing(tmp_path, comment, says):
    root = _declared_tree(tmp_path, comment, _TENANT_WIDE)
    assert any(says in x for x in cid.stale_declarations(root))
    assert cid.findings(root) == {"rule-pack-x.yaml": ["g / XNoPrimary: by-drops-cluster (tenant)"]}


def test_a_declaration_not_directly_above_a_rule_fails(tmp_path):
    packs = tmp_path / "rule-packs"
    packs.mkdir()
    (packs / "rule-pack-x.yaml").write_text(
        "groups:\n  - name: g\n    # da_cluster: tenant-wide by-drops-cluster (tenant) — on purpose\n"
        "    rules:\n      - alert: XNoPrimary\n"
        f"        expr: {json.dumps(_TENANT_WIDE)}\n", encoding="utf-8")
    assert any("directly above its rule" in x for x in cid.stale_declarations(tmp_path))
    assert cid.findings(tmp_path) == {"rule-pack-x.yaml": ["g / XNoPrimary: by-drops-cluster (tenant)"]}


def test_a_finding_fails_and_there_is_nowhere_to_list_it(tmp_path, monkeypatch, capsys):
    """The check is "zero findings". The baseline file it once compared with
    is gone: a file at that path listing the finding changes nothing — the
    rule keeps the cluster (or declares its tenant-wide read), or it fails."""
    root = _tree(tmp_path, [("XDown", "max by (tenant) (x_up) == 0")])
    monkeypatch.setattr(cid, "PROJECT_ROOT", root)
    assert cid.check() == cid.EXIT_VIOLATION
    out = capsys.readouterr().out
    assert "+ rule-pack-x.yaml: g / XDown: by-drops-cluster (tenant)" in out
    assert "da_cluster: tenant-wide" in out, "the message names the in-place declaration"
    listed = root / "tests" / "rulepacks" / "cluster_identity_baseline.yaml"
    listed.parent.mkdir(parents=True)
    listed.write_text(yaml.safe_dump({"findings": cid.findings(root)}), encoding="utf-8")
    assert cid.check() == cid.EXIT_VIOLATION
    capsys.readouterr()
    (root / "rule-packs" / "rule-pack-x.yaml").write_text(
        "groups:\n  - name: g\n    rules:\n      - alert: XDown\n"
        "        expr: max by (tenant, da_cluster) (x_up) == 0\n", encoding="utf-8")
    assert cid.check() == cid.EXIT_OK


def test_generate_is_not_a_flag_and_no_baseline_is_shipped(monkeypatch, capsys):
    """`--generate` wrote the list of allowed findings; with the list gone the
    flag is refused by name (argparse's 2), not accepted and ignored."""
    monkeypatch.setattr(sys, "argv", ["check_cluster_identity.py", "--generate"])
    with pytest.raises(SystemExit) as exc:
        cid.main()
    assert exc.value.code == 2
    assert "unrecognized arguments: --generate" in capsys.readouterr().err
    assert not (cid.PROJECT_ROOT / "tests" / "rulepacks" / "cluster_identity_baseline.yaml").exists()
    assert not any(hasattr(cid, name) for name in ("load_baseline", "generate", "BASELINE"))


def test_an_empty_tree_cannot_run(tmp_path):
    (tmp_path / "rule-packs").mkdir()
    (tmp_path / "rule-packs" / "rule-pack-x.yaml").write_text("groups: []\n", encoding="utf-8")
    with pytest.raises(cid.CannotRun):
        cid.findings(tmp_path)


def test_shipped_tree_has_no_finding_and_the_scan_is_not_vacuous():
    """"No finding" cannot be what shows the check looked at the real tree:
    the number of rules it read is."""
    assert cid.check() == cid.EXIT_OK
    assert cid.findings() == {}
    rules = cid._rules(cid.PROJECT_ROOT)
    assert len(rules) > 300, f"only {len(rules)} rules read from the rule packs"
    assert {r[0] for r in rules} >= {"rule-pack-db2.yaml", "rule-pack-kubernetes.yaml",
                                     "rule-pack-liveness.yaml", "rule-pack-platform.yaml"}


def test_every_job_the_shipped_rules_read_up_under_is_classified():
    """`up` under a job this check does not know would be read as an
    exporter's by default; the shipped tree must say which it is."""
    jobs = cid.per_target_jobs()
    assert "tenant-exporters" in jobs, "the scan found no tenant-exporter `up`: vacuous"
    unknown = {j for j in jobs if j is not None} - cid.PLATFORM_JOBS - cid.CLUSTER_JOBS
    assert not unknown, f"add to PLATFORM_JOBS or CLUSTER_JOBS on purpose: {sorted(unknown)}"
    assert not cid.PLATFORM_JOBS & cid.CLUSTER_JOBS


def test_every_compiled_recipe_keeps_the_cluster_and_absence_says_it_does_not(tmp_path, da_guard_env):
    """The shipped custom-alert pack is compiled from this repo's conf.d, which
    declares two recipes; that pack having no finding says nothing about the
    others. The example tree declares every recipe of the contract (and `==`),
    so its compiled pack is judged here: nothing in it drops the cluster but the
    absence cores, and those carry the compiler's own tenant-wide
    declaration — rendered without it, they are the findings."""
    import compile_custom_alerts as cc

    pack = cc.build_pack(cid.PROJECT_ROOT / "rule-packs" / "recipes" / "examples" / "conf.d")
    recipes = {r["labels"]["recipe"] for g in pack.groups for r in g["rules"]
               if r.get("record") == "custom_recipe_info"}
    contract = json.loads((cid.PROJECT_ROOT / "components" / "threshold-exporter" / "app" / "pkg" / "config"
                           / "recipe_contract.json").read_text(encoding="utf-8"))
    assert recipes == {r["name"] for r in contract["recipes"]}
    name = _lib_consumer_read.RULE_PACKS.file_name("custom-alerts")
    absence_cores = sorted(r["record"] for g in pack.groups for r in g["rules"]
                           if r.get("record", "").startswith("custom:absence__") and r["record"].endswith(":core"))
    assert len(absence_cores) == 2 and all(":core" in c and "absence__" in c for c in absence_cores)

    declared = tmp_path / "declared"
    (declared / "rule-packs").mkdir(parents=True)
    (declared / "rule-packs" / name).write_text(
        cc._render(pack.rules_yaml), encoding="utf-8")
    assert cid.findings(declared) == {} and cid.stale_declarations(declared) == []

    plain = tmp_path / "plain"
    (plain / "rule-packs").mkdir(parents=True)
    (plain / "rule-packs" / name).write_text(cc._render("".join(
        line for line in pack.rules_yaml.splitlines(True) if "# da_cluster:" not in line)), encoding="utf-8")
    assert cid.findings(plain) == {name: [
        f"custom-alerts-normalization / {core}: by-drops-cluster (tenant)" for core in absence_cores]}
