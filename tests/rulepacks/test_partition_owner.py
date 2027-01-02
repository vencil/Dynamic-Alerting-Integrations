"""The partition-owner join has one source: scripts/tools/_lib_partition_owner.py (#4391, ADR-110).

* Every rule it writes — the Oracle and DB2 tablespace records and the two
  liveness alerts — carries exactly the expression the module renders
  (parsed YAML, not grepped).
* The partition labels a rule joins on are the labels the exporter accepts
  in ``_partition_owners`` (``partitionLabels`` in partition_owners.go) and
  the schema's ``label`` enum, both ways: a label the exporter accepts with no
  rule reading it is a declaration that moves nothing; one a rule reads that
  the exporter refuses is a rule no declaration can reach.
* Each raw metric of the table is one its exporter definition serves with
  that label (rule-packs/exporters/<pack>.yaml).
* The join key names ``tenant`` (a row moves only series of the owner that
  wrote it) and not ``da_cluster`` (a threshold-exporter series is per
  tenant, not per cluster: ADR-401 §Contract item 3); the right side is reduced to
  one row per key before the join.

What the rules DO is promtool's: rule-pack-partition-owner_test.yaml.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]

import _lib_partition_owner as po  # noqa: E402

SCHEMA = ROOT / "docs" / "schemas" / "tenant-config.schema.json"
GO_SOURCE = (ROOT / "components" / "threshold-exporter" / "app" / "pkg" / "config"
             / "partition_owners.go")
COLLECTOR = (ROOT / "components" / "threshold-exporter" / "app" / "internal" / "scrape"
             / "collector.go")


def _rules(path: Path) -> list[dict]:
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [r for g in doc["groups"] for r in g.get("rules", [])]


def _find(node, key):
    """Every value under *key* anywhere in the JSON tree *node*."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k == key:
                yield v
            yield from _find(v, key)
    elif isinstance(node, list):
        for v in node:
            yield from _find(v, key)


def _copy_registry(root: Path) -> None:
    """A tree a generator is pointed at with `--root` carries its own
    threshold registry: the presence table is read from it (#4570)."""
    dst = root / "rule-packs" / "threshold-registry.yaml"
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes((ROOT / "rule-packs" / "threshold-registry.yaml").read_bytes())


def test_rule_exprs_are_fresh():
    exprs = po.rule_exprs()
    # One tablespace record per partition metric, the databases record, the alerts.
    assert len(exprs) == sum(len(r) for r in po.PARTITION_METRICS.values()) + 1 + len(ALERTS)
    for (pack, kind, name), want in exprs.items():
        matches = [r for r in _rules(ROOT / pack) if r.get(kind) == name]
        assert len(matches) == 1, (pack, kind, name)
        assert matches[0]["expr"] == want + "\n", (
            f"{pack}: {kind} {name} is stale: python3 scripts/tools/_lib_partition_owner.py --write")


def test_cli_check_mode_reports_fresh():
    assert po.main(["--root", str(ROOT)]) == 0


def test_cli_check_mode_reports_stale_and_write_restores(tmp_path):
    texts = {}
    for pack in sorted({p for p, _k, _n in po.rule_exprs()}):
        dst = tmp_path / pack
        dst.parent.mkdir(parents=True, exist_ok=True)
        texts[dst] = (ROOT / pack).read_text(encoding="utf-8")
        dst.write_text(texts[dst].replace("topk by(tenant", "bottomk by(tenant"), encoding="utf-8")
    _copy_registry(tmp_path)
    assert po.main(["--root", str(tmp_path)]) == 1
    assert po.main(["--root", str(tmp_path), "--write"]) == 0
    for dst, text in texts.items():
        assert dst.read_text(encoding="utf-8") == text


def test_labels_equal_the_exporters_and_the_schemas():
    text = GO_SOURCE.read_text(encoding="utf-8")
    m = re.search(r"^var partitionLabels = \[\]string\{([^}]*)\}$", text, flags=re.M)
    assert m, "partitionLabels not found in partition_owners.go"
    go_labels = sorted(re.findall(r'"([^"]+)"', m[1]))
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    owners = list(_find(schema, "_partition_owners"))
    assert len(owners) == 1, "the schema must describe _partition_owners once"
    enum = owners[0]["items"]["properties"]["label"]["enum"]
    assert po.partition_labels() == go_labels == sorted(enum)


def test_metric_and_label_names_are_the_collectors():
    text = COLLECTOR.read_text(encoding="utf-8")
    assert f'"{po.INFO_METRIC}"' in text
    assert f'"{po.DATABASE_LABEL}"' in text
    assert f'"{po.TARGET_LABEL}"' in text


def test_each_metric_is_served_with_its_label():
    for pack, rows in po.PARTITION_METRICS.items():
        spec = yaml.safe_load((ROOT / "rule-packs" / "exporters" / f"{pack}.yaml").read_text(
            encoding="utf-8"))
        for _record, metric, label in rows:
            assert metric in spec["metrics"], (pack, metric)
            assert label in spec["metrics"][metric]["labels"], (pack, metric, label)
            # The join key's database label, and the database id where the
            # pack has one (#4581): served by the same metric.
            assert po.DATABASE_LABEL in spec["metrics"][metric]["labels"], (pack, metric)
            id_label = po.DATABASE_ID_LABELS.get(pack)
            if id_label:
                assert id_label in spec["metrics"][metric]["labels"], (pack, metric, id_label)


def test_every_database_id_pack_has_partition_metrics():
    assert set(po.DATABASE_ID_LABELS) <= set(po.PARTITION_METRICS)


def test_join_key_has_tenant_not_cluster_and_the_right_side_is_reduced():
    for _pack, rows in po.PARTITION_METRICS.items():
        for _record, metric, label in rows:
            expr = po.record_expr(metric, label)
            ons = re.findall(r"(?:\*|unless) on\(([^)]*)\)", expr)
            assert len(ons) == 2, expr
            for on in ons:
                labels = sorted(x.strip() for x in on.split(","))
                assert labels == sorted(["tenant", po.DATABASE_LABEL, label]), on
            assert f"topk by(tenant, {po.DATABASE_LABEL}, {label}) (1," in expr
            # The only da_cluster is the outer aggregation's: the raw series
            # keep their own through the join.
            assert expr.startswith("max by(tenant, da_cluster) (")
            assert expr.count("da_cluster") == 1, expr


def test_label_flow_keeps_tenant_through_every_rendered_record(da_read_env):
    """da-read trusts partition_tenant only through the declaration join
    (promql_label_flow.go partitionTenantLabel); every record the generator
    renders is that join, so each must stay ``kept`` — a tightening of the
    trust that refused the generator's own shape would show here."""
    import _lib_consumer_read as cr
    exprs = [po.record_expr(metric, label)
             for rows in po.PARTITION_METRICS.values() for _r, metric, label in rows]
    assert exprs
    flows = cr.promql_label_flow("tenant", exprs, metrics={}, jobs=())
    assert [f["result"] for f in flows] == ["kept"] * len(exprs), flows


ALERTS = ("PartitionOwnerConflict", "PartitionOwnerUnmatched", "PartitionOwnerDatabaseUnseen",
          "PartitionOwnerDatabaseAmbiguous")


def test_the_alerts_go_to_the_owner_and_respect_maintenance():
    rules = {r["alert"]: r for r in _rules(ROOT / po.LIVENESS_PACK) if "alert" in r}
    for name in ALERTS:
        assert rules[name]["labels"]["tenant"] == "{{ $labels.tenant }}"
        assert 'user_state_filter{filter="maintenance"}' in rules[name]["expr"], name
        assert rules[name]["labels"].get("maintenance") == "mute", name


def test_database_unseen_reads_the_presence_registry():
    """The liveness series DatabaseUnseen tells a down database by are the
    presence registry's for every pack with partition metrics, not a copy."""
    import _lib_exporter_presence as presence
    table = presence.presence_table()
    want = [e for pack in po.PARTITION_METRICS for e in table[pack]]
    assert want and po.liveness_selectors() == want
    for sel in want:
        assert sel in po.database_unseen_expr()
        assert presence.selector(sel) in po.rule_exprs()[
            (po.LIVENESS_PACK, "alert", "PartitionOwnerDatabaseUnseen")]


def test_a_presence_series_query_exporter_does_not_serve_is_refused(monkeypatch):
    """Whether a database answers is read off query-exporter's
    query_timestamp beside the presence query_interval: a pack told by any
    other series cannot say, and the generator refuses it rather than treat
    its databases as always up."""
    monkeypatch.setattr(po, "liveness_selectors", lambda: ["oracledb_up"])
    with pytest.raises(ValueError, match="cannot tell whether its database answers"):
        po.database_down_expr()


def test_a_partition_pack_without_presence_is_refused(monkeypatch):
    import _lib_exporter_presence as presence
    monkeypatch.setattr(presence, "presence_table", lambda: {"oracle": ("x",)})
    with pytest.raises(ValueError, match="db2"):
        po.liveness_selectors()


_TWO_SELECTOR_TEST = """
rule_files: [{rules}]
evaluation_interval: 1m
tests:
  - interval: 1m
    input_series:
      - series: 'da_partition_owner{{tenant="t", db_name="ORCL", tablespace="APP", partition_tenant="p", instance="te-0:8080", pod="te-0"}}'
        values: '1x50'
      - series: 'tenant_expected_exporter{{tenant="t", pack="db2", expected_cluster=""}}'
        values: '1x50'
      - series: 'oracledb_up{{job="tenant-exporters", tenant="t", instance="ora:9161"}}'
        values: '1x4 stale'
      - series: 'tenant_instance:exporter_up:current{{job="tenant-exporters", tenant="t", instance="ora:9161"}}'
        values: '1x4 0x46'
    promql_expr_test:
      - expr: count(ALERTS{{alertstate="firing", alertname="Unseen"}})
        eval_time: 45m
        exp_samples:
          - labels: '{{}}'
            value: 1
"""


@pytest.mark.skipif(shutil.which("promtool") is None, reason="promtool not on PATH")
def test_every_liveness_selector_of_a_pack_is_bound_to_its_declaration(monkeypatch, tmp_path):
    """A pack the presence registry gives two liveness selectors: an exporter
    of it seen at a down target excuses DatabaseUnseen only when the owner
    declares THAT pack. `and` binds tighter than `or` in PromQL, so the
    selectors must be grouped before the declaration is joined: otherwise
    every selector but the last is excused with no declaration at all.
    Here the owner declares only DB2 and the down Oracle exporter answered
    through the first selector, so the alert must still fire. The rule is
    the declarations less :func:`exporter_down_expr` alone: a selector that
    is not query-exporter's cannot be read for whether its database answers
    (:func:`database_down_expr` refuses it)."""
    import _lib_exporter_presence as presence
    table = dict(presence.presence_table())
    table["oracle"] = ("oracledb_up",) + tuple(table["oracle"])
    monkeypatch.setattr(presence, "presence_table", lambda: table)
    rules = tmp_path / "rules.yaml"
    rules.write_text(yaml.safe_dump({"groups": [{"name": "g", "rules": [
        {"alert": "Unseen", "expr": "max by(tenant, db_name) (da_partition_owner) unless on(tenant) ("
                                     + po.exporter_down_expr() + ")", "for": "30m"}]}]}),
        encoding="utf-8")
    test = tmp_path / "rules_test.yaml"
    test.write_text(_TWO_SELECTOR_TEST.format(rules=rules), encoding="utf-8")
    run = subprocess.run(["promtool", "test", "rules", str(test)], capture_output=True,
                         text=True, encoding="utf-8", timeout=120, check=False)
    assert run.returncode == 0, run.stdout[-3000:] + run.stderr[-2000:]


def test_maintenance_tail_is_the_derived_generators():
    import generate_rulepack_derived
    assert po._MAINTENANCE_TAIL == generate_rulepack_derived.MAINTENANCE_TAIL
    for name in ALERTS:
        want = po.rule_exprs()[(po.LIVENESS_PACK, "alert", name)]
        assert want.endswith(po._MAINTENANCE_TAIL), name


def test_a_refused_pack_is_rc2_and_writes_nothing(tmp_path):
    """stdout appended onto one stale pack: refused before the first write —
    rc 2, one line naming it — and every other stale pack keeps its bytes."""
    import subprocess
    stale = {}
    for pack in sorted({p for p, _k, _n in po.rule_exprs()}):
        dst = tmp_path / pack
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text((ROOT / pack).read_text(encoding="utf-8").replace(
            "topk by(tenant", "bottomk by(tenant"), encoding="utf-8")
        stale[dst] = dst.read_bytes()
    _copy_registry(tmp_path)
    # The Oracle pack: stale (its record has the topk), and written after
    # nothing — the DB2 pack is stale too and must keep its bytes.
    target = tmp_path / "rule-packs" / "rule-pack-oracle.yaml"
    tool = Path(po.__file__).resolve()
    with open(target, "a", encoding="utf-8") as out:
        proc = subprocess.run([sys.executable, str(tool), "--root", str(tmp_path), "--write"],
                              stdout=out, stderr=subprocess.PIPE, text=True,
                              encoding="utf-8", timeout=120)
    assert proc.returncode == 2, proc.stderr
    assert proc.stderr.strip().splitlines() == [
        f"ERROR: cannot write {target}: is this process's standard stream"
        " — internal output path, this is a bug or an unwritable workspace"], proc.stderr
    for dst, before in stale.items():
        assert dst.read_bytes() == before, dst


def _other_tree(tmp_path: Path) -> Path:
    """A checkout whose registry tells Oracle's exporter by another series:
    the rule packs as committed, the registry's Oracle presence changed."""
    for pack in sorted({p for p, _k, _n in po.rule_exprs()}):
        dst = tmp_path / pack
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes((ROOT / pack).read_bytes())
    _copy_registry(tmp_path)
    reg = tmp_path / "rule-packs" / "threshold-registry.yaml"
    text = reg.read_text(encoding="utf-8")
    old = "'query_interval{query=\"oracle_liveness\"}'"
    assert text.count(old) == 1
    reg.write_text(text.replace(old, "'query_interval{query=\"oracle_alive\"}'"), encoding="utf-8")
    return tmp_path


def test_root_reads_that_trees_presence_registry(tmp_path):
    """#4570: `--root` generates from the tree it names — its rule packs and
    its presence registry — so DatabaseUnseen in that tree is told by the
    series that tree's registry declares, not this one's."""
    other = _other_tree(tmp_path)
    assert po.main(["--root", str(other)]) == 1          # stale against ITS registry
    assert po.main(["--root", str(other), "--write"]) == 0
    (unseen,) = [r["expr"] for r in _rules(other / po.LIVENESS_PACK)
                 if r.get("alert") == "PartitionOwnerDatabaseUnseen"]
    assert 'query_interval{query="oracle_alive", job="tenant-exporters", tenant!=""}' in unseen
    assert 'query="oracle_liveness"' not in unseen
    assert po.main(["--root", str(other)]) == 0
    assert po.main(["--root", str(ROOT)]) == 0           # this tree is untouched by it


def test_a_root_without_a_registry_is_rc2(tmp_path, capsys):
    for pack in sorted({p for p, _k, _n in po.rule_exprs()}):
        dst = tmp_path / pack
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes((ROOT / pack).read_bytes())
    assert po.main(["--root", str(tmp_path)]) == 2
    err = capsys.readouterr().err
    assert "threshold-registry.yaml" in err and len(err.strip().splitlines()) == 1, err
