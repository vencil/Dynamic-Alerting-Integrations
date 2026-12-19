"""Rule-pack copy comparison: the normalisation the rule-pack copy guards share.

Every rule pack lives in two committed places that must stay semantically
identical: ``rule-packs/rule-pack-<name>.yaml`` (the source) and
``k8s/03-monitoring/configmap-rules-<name>.yaml`` (its ConfigMap copy). The two
have different serializations (raw ``groups:`` vs rules wrapped in ConfigMap
``data:`` keys), so a byte diff always differs; the copies are compared
SEMANTICALLY instead. ``_extract`` reduces rule groups to a canonical
identity → content map (expr as Prometheus' parser prints it back, #4264; all
other fields YAML-normalized, the group ``interval`` folded in) and
``_diff_maps`` names what differs.

A library, not a lint: it has no command line. Its callers are the copy
guard ``generate_rulepack_configmaps.py --check`` (the ConfigMaps rebuilt
from the packs, compared rule by rule, a missing copy and an orphan
included), ``compile_custom_alerts.py --check`` and
tests/ops/test_operator_generate_rule_copies.py (what ``operator-generate``
writes). The recipe-preview image copies it with compile_custom_alerts.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Dict, List

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))


def canonical_exprs(exprs: "List[str]") -> "List[str]":
    """Per expression of *exprs*, its identity as PromQL: Prometheus' parser
    printing it back (``_lib_consumer_read.promql_canonical``, #4264), in one
    da-read run. Layout, comments, the place of a ``by`` and the spelling of
    a duration or a number fall away; every value stays.

    ⛔ Not a text normalisation. The regex this replaced collapsed whitespace
    around punctuation outside string literals, and had to know PromQL's
    three quote styles and its comment to stay out of label values — while
    ``300s`` against ``5m``, or ``sum(x) by (a)`` against ``sum by (a) (x)``,
    still compared different. Equality of PromQL is the parser's answer.

    Printings are kept for the run (one parser, so they compare): an expr
    printed once is not printed again, and the ones not yet printed go to
    da-read together."""
    exprs = list(exprs)
    new = [e for e in dict.fromkeys(exprs) if e not in _PRINTED]
    if new:
        _PRINTED.update(zip(new, _consumer_read().promql_canonical(new)))
    return [_PRINTED[e] for e in exprs]


_PRINTED: "Dict[str, str]" = {}


def _norm_rules(rules: "List[dict]") -> "List[dict]":
    """Each rule of *rules* for comparison: ``expr`` as ``canonical_exprs``
    prints it, every other field as YAML read it."""
    with_expr = [r for r in rules if "expr" in r]
    printed = dict(zip(map(id, with_expr),
                       canonical_exprs([str(r["expr"]) for r in with_expr])))
    return [{**r, "expr": printed[id(r)]} if "expr" in r else dict(r) for r in rules]


def _rule_identity(group_name: str, rule: dict) -> str:
    if "record" in rule:
        return f"{group_name}::record::{rule['record']}"
    if "alert" in rule:
        return f"{group_name}::alert::{rule['alert']}"
    return f"{group_name}::unknown::{json.dumps(rule, sort_keys=True)[:40]}"


def _extract(groups: List[dict]) -> Dict[str, str]:
    """Reduce a list of rule groups to {rule_identity: canonical_json}.

    The group's `interval` is folded into each rule's content so an interval
    drift between copies is also caught. Every expr is printed in one
    da-read run (``canonical_exprs``).
    """
    flat = [(g.get("name", ""), g.get("interval"), rule)
            for g in groups or [] for rule in g.get("rules", [])]
    normed = _norm_rules([rule for _, _, rule in flat])
    out: Dict[str, str] = {}
    for (gname, interval, rule), norm in zip(flat, normed):
        payload = {"interval": interval, "rule": norm}
        out[_rule_identity(gname, rule)] = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return out


def _consumer_read():
    """`_lib_consumer_read`, imported where a file is read (#3206).

    ⛔ Not at module scope: the recipe-preview image copies this module
    (compile_custom_alerts imports it) without da-read, and calls nothing
    here that reads a file or prints an expr (`_extract` asks da-read,
    #4264)."""
    import _lib_consumer_read  # noqa: PLC0415
    return _lib_consumer_read


def _groups_from_rulepack(path: Path) -> List[dict]:
    """The pack's rule groups as Prometheus' rule loader reads them (#3206,
    ADR-036 §12: `da-read prometheus-rules`). A pack the loader refuses
    raises `RuleFilesRefused`, naming it."""
    cr = _consumer_read()
    return cr.prometheus_rule_files([path])[0].groups


def _diff_maps(canonical: Dict[str, str], other: Dict[str, str]) -> List[str]:
    """Return human-readable divergences of `other` vs the canonical source."""
    findings: List[str] = []
    ck, ok = set(canonical), set(other)
    for missing in sorted(ck - ok):
        findings.append(f"missing in copy: {missing}")
    for extra in sorted(ok - ck):
        findings.append(f"extra in copy (not in source): {extra}")
    for ident in sorted(ck & ok):
        if canonical[ident] != other[ident]:
            findings.append(f"content differs: {ident}")
    return findings
