"""Tests for _rulepack_sync.py — the rule-pack copy comparison.

Pinned contracts
----------------
1. **Serialization-agnostic**: block-scalar vs `\\n`-escaped vs different
   whitespace/comments around the same PromQL compare EQUAL: an expr is
   Prometheus' parser printing it back (`canonical_exprs`, #4264).
2. **Every value counts**: a label value, a number, a duration, an offset
   that differ make different rules.
3. **Drift detection**: a rule whose expr or group interval differs is
   flagged; a missing/extra rule is flagged.

The copy guard that uses this comparison (``generate_rulepack_configmaps.py
--check``) is pinned in tests/dx/test_generate_rulepack_configmaps.py; what
operator-generate writes, in tests/ops/test_operator_generate_rule_copies.py.
"""
from __future__ import annotations

import pytest


import _rulepack_sync as sync  # noqa: E402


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


def test_missing_and_extra_rules_are_named():
    g = [{"name": "g", "rules": [{"record": "r", "expr": "up"}]}]
    other = [{"name": "g", "rules": [{"record": "s", "expr": "up"}]}]
    findings = sync._diff_maps(sync._extract(g), sync._extract(other))
    assert findings == ["missing in copy: g::record::r",
                        "extra in copy (not in source): g::record::s"]


def test_an_interval_drift_is_content_drift():
    g = [{"name": "g", "interval": "15s", "rules": [{"record": "r", "expr": "up"}]}]
    other = [{"name": "g", "interval": "30s", "rules": [{"record": "r", "expr": "up"}]}]
    assert sync._diff_maps(sync._extract(g), sync._extract(other)) == [
        "content differs: g::record::r"]
