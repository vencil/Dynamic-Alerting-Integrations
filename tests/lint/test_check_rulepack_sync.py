"""Tests for check_rulepack_sync.py — rule-pack copy semantic drift guard.

Pinned contracts
----------------
1. **Serialization-agnostic**: block-scalar vs `\\n`-escaped vs different
   whitespace/comments around the same PromQL compare EQUAL: an expr is
   Prometheus' parser printing it back (`canonical_exprs`, #4264).
2. **Every value counts**: a label value, a number, a duration, an offset
   that differ make different rules.
3. **Drift detection**: a record whose expr genuinely differs is flagged;
   a missing/extra rule is flagged.
4. **Both committed formats parse**: raw rule-pack / ConfigMap data-keys.
   (#3427: no committed PrometheusRule copy; what operator-generate writes is
   pinned by tests/ops/test_operator_generate_rule_copies.py.)
5. **Live dogfood**: after PR3-pre-1, the HA `sum`/`max` axis is consistent;
   remaining cross-copy differences are the (known, separate) enrichment
   drift — so this test does NOT assert repo-wide sync (that lands with the
   configmap regeneration). It asserts the comparator MECHANICS only.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

_TOOLS_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "tools", "lint")
sys.path.insert(0, _TOOLS_DIR)

import check_rulepack_sync as sync  # noqa: E402


def _same(a: str, b: str) -> bool:
    x, y = sync.canonical_exprs([a, b])
    return x == y


@pytest.mark.parametrize("a,b", [
    ('max by(tenant) (user_threshold{metric="x"})',
     'max  by (tenant)  (\n  user_threshold{metric="x"}\n)'),        # layout
    ("sum by(tenant) (user_threshold)",
     "sum by(tenant) (\n  # a comment\n  user_threshold\n)"),       # comment
    ("a > on(tenant) b", "a>on(tenant)b"),                            # spacing
    ("sum by (tenant) (x)", "sum(x) by (tenant)"),                     # modifier place
    ("rate(x[5m])", "rate(x[300s])"),                                  # duration spelling
    ("x > 80", "x > 8e1"),                                            # number spelling
    ("up{job='a'} == 0", 'up{job="a"} == 0'),                         # quote style
    ("x == 0  # don't do this", "x == 0"),                            # quote in a comment
])
def test_the_same_promql_prints_the_same(a, b):
    """#4264: an expr's identity is Prometheus' parser printing it back."""
    assert _same(a, b), sync.canonical_exprs([a, b])


# ⛔ A string literal is not serialization — a label matcher's value is the
# query. Every pair below once normalized to the same thing under the regex
# this module used; and what the regex never saw (a number, a duration, an
# offset) is in the list too.
@pytest.mark.parametrize("a,b", [
    ('up{job="a#b"} == 0', 'up{job="a#c"} == 0'),          # hash in a value
    ("up{job='x#y'} == 0", "up{job='x#z'} == 0"),          # single-quoted
    ('up{job=`p#q`} == 0', 'up{job=`p#r`} == 0'),          # backtick, raw
    ('up{msg="a  b"} == 0', 'up{msg="a b"} == 0'),         # whitespace
    ('up{path=~"/a, b"} == 0', 'up{path=~"/a,b"} == 0'),   # different regexes
    ('up{re=~"(a )b"} == 0', 'up{re=~"(a)b"} == 0'),       # different regexes
    ('up{msg="a > b"} == 0', 'up{msg="a>b"} == 0'),        # operator chars
    ("x > 80", "x > 90"),                                  # a threshold
    ("rate(x[5m])", "rate(x[1h])"),                        # a range
    ("x offset 1m", "x offset 2m"),                        # an offset
    ("(x > 0)[5m:1m]", "(x > 0)[1h:1m]"),                  # a subquery range
])
def test_different_promql_prints_differently(a, b):
    assert not _same(a, b), sync.canonical_exprs([a, b])


def test_every_shipped_expression_prints_to_a_fixed_point():
    """Printing a printing gives it back: the identity is stable on the
    tree it guards, so two copies equal by it stay equal after either is
    regenerated from the other."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]
                          / "scripts" / "tools" / "lint"))
    from _rule_tree import _rule_containers  # noqa: PLC0415

    exprs = [str(rule["expr"]) for _where, doc, _prov in _rule_containers()
             for group in (doc.get("groups") or [])
             for rule in ((group or {}).get("rules") or []) if rule.get("expr") is not None]
    printed = sync.canonical_exprs(exprs)
    assert sync.canonical_exprs(printed) == printed
    # 643 on the tree since #3427; the floor only has to catch a sweep that went blind.
    assert len(exprs) >= 600, (
        f"only {len(exprs)} expressions examined — the sweep is not covering the "
        "tree it claims to")


def test_extract_and_diff():
    g_a = [{"name": "g", "interval": "15s", "rules": [
        {"record": "r", "expr": "max by(tenant) (user_threshold)"}]}]
    g_b = [{"name": "g", "interval": "15s", "rules": [
        {"record": "r", "expr": "max  by (tenant) ( user_threshold )"}]}]  # same semantics
    assert sync._diff_maps(sync._extract(g_a), sync._extract(g_b)) == []

    g_c = [{"name": "g", "interval": "15s", "rules": [
        {"record": "r", "expr": "sum by(tenant) (user_threshold)"}]}]  # different op
    findings = sync._diff_maps(sync._extract(g_a), sync._extract(g_c))
    assert any("content differs" in f for f in findings)


def test_groups_from_configmap(tmp_path):
    cm = tmp_path / "configmap-rules-t.yaml"
    cm.write_text(
        "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: prometheus-rules-t\n"
        "data:\n  t-recording.yml: |\n    groups:\n      - name: g\n        rules:\n"
        "          - record: r\n            expr: max by(tenant) (user_threshold)\n",
        encoding="utf-8")
    groups = sync._groups_from_configmap(cm)
    assert groups and groups[0]["name"] == "g"


def test_check_pack_missing_copies(tmp_path):
    (tmp_path / "rule-packs").mkdir()
    (tmp_path / "rule-packs" / "rule-pack-t.yaml").write_text("groups: []\n", encoding="utf-8")
    ok, findings = sync.check_pack(tmp_path, "t")
    assert not ok and any("missing" in f for f in findings)


import yaml  # noqa: E402


def _write_copies(root, name, src_op="max", cm_op="max"):
    """Write the rule-pack source + configmap copy of one pack."""
    (root / "rule-packs").mkdir(exist_ok=True)
    (root / "k8s" / "03-monitoring").mkdir(parents=True, exist_ok=True)

    def groups(op):
        return [{"name": "g", "interval": "15s", "rules": [
            {"record": "tenant:alert_threshold:x",
             "expr": f"{op} by(tenant) (user_threshold{{metric=\"x\"}})"}]}]

    (root / "rule-packs" / f"rule-pack-{name}.yaml").write_text(
        yaml.dump({"groups": groups(src_op)}), encoding="utf-8")
    cm = {"apiVersion": "v1", "kind": "ConfigMap",
          "metadata": {"name": f"prometheus-rules-{name}"},
          "data": {f"{name}-recording.yml": yaml.dump({"groups": groups(cm_op)})}}
    (root / "k8s" / "03-monitoring" / f"configmap-rules-{name}.yaml").write_text(
        yaml.dump(cm), encoding="utf-8")


def test_check_pack_in_sync(tmp_path):
    """Both copies semantically identical → ok (exercises both parsers)."""
    _write_copies(tmp_path, "t")
    ok, findings = sync.check_pack(tmp_path, "t")
    assert ok and findings == []


def test_check_pack_configmap_drift(tmp_path):
    """A configmap whose op differs from source is flagged."""
    _write_copies(tmp_path, "t", src_op="max", cm_op="sum")
    ok, findings = sync.check_pack(tmp_path, "t")
    assert not ok and any("configmap" in f and "content differs" in f for f in findings)


def test_main_exit_codes(tmp_path, monkeypatch):
    monkeypatch.setattr(sync, "_repo_root", lambda: tmp_path)
    _write_copies(tmp_path, "t")
    monkeypatch.setattr(sys, "argv", ["check_rulepack_sync.py", "--ci"])
    assert sync.main() == 0
    # introduce drift in the configmap copy
    _write_copies(tmp_path, "t", src_op="max", cm_op="sum")
    assert sync.main() == 1


def test_main_checks_a_yml_pack_and_names_an_undeclared_yaml(tmp_path, monkeypatch, capsys):
    """#3471: the packs are the declaration's (rule-pack-*.yaml|yml). A `.yml`
    source pack used to be passed over by this lint's own glob; its copies
    are now compared. A YAML beside the packs that is neither a pack nor
    declared is named, rc 2."""
    monkeypatch.setattr(sync, "_repo_root", lambda: tmp_path)
    _write_copies(tmp_path, "t", src_op="max", cm_op="sum")
    rp = tmp_path / "rule-packs"
    (rp / "rule-pack-t.yaml").rename(rp / "rule-pack-t.yml")
    monkeypatch.setattr(sys, "argv", ["check_rulepack_sync.py", "--ci"])
    assert sync.main() == 1
    assert "content differs" in capsys.readouterr().out
    (rp / "stray.yaml").write_text("groups: []\n", encoding="utf-8")
    assert sync.main() == 2
    assert "stray.yaml" in capsys.readouterr().err


def test_main_outside_a_scripts_tools_tree_is_a_caller_error(monkeypatch, capsys):
    """#2852: no tree root (the recipe-preview image layout) → rc 2, not a crash.

    Before #2852 the root fell back to an ancestor three levels up; now
    ``_repo_root`` returns None there and ``main`` must say so.
    """
    monkeypatch.setattr(sync, "_repo_root", lambda: None)
    monkeypatch.setattr(sys, "argv", ["check_rulepack_sync.py", "--ci"])
    assert sync.main() == 2
    assert "scripts/tools" in capsys.readouterr().err
