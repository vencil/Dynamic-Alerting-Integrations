#!/usr/bin/env python3
"""Rule-pack copy drift guard.

Every rule pack lives in TWO committed places that must stay semantically
identical:

  1. rule-packs/rule-pack-<name>.yaml                 (canonical source)
  2. k8s/03-monitoring/configmap-rules-<name>.yaml    (ConfigMap deploy copy)

⛔ There is no committed third copy any more (#3427). The PrometheusRule CRDs
(`da-rule-pack-<name>.yaml`) used to be committed under `operator-manifests/`
and compared here by rule content only — so they lost the `release` selector
label the generator had started to emit, and this guard stayed green. They are
now generated on demand (`da-tools operator-generate --components rules
--output-dir <dir>`), and what the generator writes — one PrometheusRule per
pack, rules equal to the source by this module's normalisation, both selector
labels — is pinned by tests/ops/test_operator_generate_rule_copies.py.

The two have DIFFERENT serializations (raw `groups:` block scalars vs a
ConfigMap wrapping rules in `data:` keys), so a raw `diff` / `sha256sum`
ALWAYS differs even when the rules are identical — a byte comparison is the
wrong tool here.

This guard instead compares them SEMANTICALLY: each source is parsed, every
rule is reduced to a canonical identity → content map (expr as Prometheus'
parser prints it back, #4264; all other fields YAML-normalized), and the two
maps are compared.
Comparing PARSED structures (not raw text) is what makes the check robust to
serialization / YAML-emitter differences — the fragility that bites a naive
text diff simply does not exist once both sides are valid YAML parsed into
the same shape.

Why this matters: nothing else enforces content parity — the `Rule Pack stats
drift` hook only counts rules, so a hot-fix that edits the source but forgets
the copy would ship behavior-divergent PromQL to production (a copy firing on
stale thresholds) and CI would wave it through. This guard makes any such
divergence a hard CI failure.

Exit codes:
    0  Every pack's two copies are semantically identical
    1  Drift detected (--ci) — details printed
    2  Error (missing file, YAML parse failure)

Usage:
    python scripts/tools/lint/check_rulepack_sync.py            # report
    python scripts/tools/lint/check_rulepack_sync.py --ci       # exit 1 on drift
    python scripts/tools/lint/check_rulepack_sync.py --json
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
try:
    from _lib_compat import try_utf8_stdout  # noqa: E402
except Exception:  # pragma: no cover - compat shim optional
    def try_utf8_stdout() -> None:  # type: ignore
        pass
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR, Report  # noqa: E402
from _lib_exitcodes import add_json_arg  # noqa: E402  (--json, one definition)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_compat import find_project_root  # noqa: E402  (#2852)


def _repo_root() -> "Path | None":
    """This tree's root, never an enclosing project's (#2852).

    The nearest ancestor with a ``.git`` used to decide it, so a copy without
    one (vendored, ``git archive``) compared the OUTER project's rule packs.
    None outside a ``scripts/tools`` tree, e.g. the recipe-preview image, which
    imports this module's helpers but never runs ``main``.
    """
    return find_project_root(_THIS_DIR)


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


def _manifest_groups(path: Path, kind: str) -> List[dict]:
    cr = _consumer_read()
    groups: List[dict] = []
    for rf in cr.require_read(cr.manifest_rule_file_results([path])):
        if rf.kind == kind:
            groups.extend(rf.groups)
    return groups


def _groups_from_configmap(path: Path) -> List[dict]:
    """A ConfigMap wraps rules in `data:` keys; each value is a rule file with
    its own top-level `groups:`. Merge them all. The manifest is read the way
    kubectl reads it, each value the way Prometheus' rule loader does
    (#3206); a value the loader refuses raises `RuleFilesRefused`."""
    return _manifest_groups(path, "ConfigMap")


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


def copy_path(repo: Path, name: str) -> Path:
    """The ConfigMap copy of pack *name* under *repo*: the file name its
    generator writes, derived from the one declaration (#3471:
    `CONFIGMAP_RULES.file_name`)."""
    cr = _consumer_read()
    return repo / cr.CONFIGMAP_RULES.directory / cr.CONFIGMAP_RULES.file_name(name)


def source_path(repo: Path, name: str) -> Path:
    """The rule pack *name* under *repo* by its declared name (``.yaml``) —
    for a caller that has only the name; `main` passes the file it listed."""
    cr = _consumer_read()
    return repo / cr.RULE_PACKS.directory / cr.RULE_PACKS.file_name(name)


def read_copies(repo: Path, packs: List[Path]) -> Dict[str, Tuple[List[dict], List[dict]]]:
    """{pack: (rule-pack groups, configmap groups)} for every rule pack file
    of *packs* whose copy exists, read the way their consumers read them
    (#3206) in two da-read runs for the whole set — not two per pack. Raises
    `RuleFilesRefused` naming any copy Prometheus' rule loader refuses."""
    cr = _consumer_read()
    present = [(cr.RULE_PACKS.member(p), p) for p in packs
               if copy_path(repo, cr.RULE_PACKS.member(p)).exists()]
    rule_packs = cr.prometheus_rule_files([p for _, p in present])
    manifests = cr.require_read(cr.manifest_rule_file_results(
        [copy_path(repo, n) for n, _ in present]))
    out = {}
    for (n, _), rf in zip(present, rule_packs):
        cm = str(copy_path(repo, n))
        out[n] = (rf.groups,
                  [g for m in manifests if m.manifest == cm and m.kind == "ConfigMap"
                   for g in m.groups])
    return out


def check_pack(repo: Path, name: str,
               copies: "Tuple[List[dict], List[dict]] | None" = None,
               source: "Path | None" = None,
               ) -> Tuple[bool, List[str]]:
    """Compare the two copies of one pack (*copies* from `read_copies`;
    read here when not given, the source from *source*, by default the
    declared ``.yaml`` name). Returns (ok, findings)."""
    rp = source if source is not None else source_path(repo, name)
    cm = copy_path(repo, name)

    if not cm.exists():
        return False, [f"configmap copy missing: {cm}"]

    if copies is None:
        copies = (_groups_from_rulepack(rp), _groups_from_configmap(cm))
    findings = [f"[configmap] {f}"
                for f in _diff_maps(_extract(copies[0]), _extract(copies[1]))]
    return (len(findings) == 0), findings


def main() -> "int | Report":
    try_utf8_stdout()
    parser = ToolArgumentParser(description="Rule-pack copy semantic drift guard")
    parser.add_argument("--ci", action="store_true", help="exit 1 on any drift")
    add_json_arg(parser, "machine-readable output")
    args = parser.parse_args()

    repo = _repo_root()
    if repo is None:
        print(f"ERROR: {_THIS_DIR} is not inside a scripts/tools tree, so there "
              f"is no repo whose rule-packs/ to check", file=sys.stderr)
        return EXIT_CALLER_ERROR
    cr = _consumer_read()
    results = {}
    any_drift = False
    try:
        # #3471: the rule packs are the one declaration's (rule-pack-*.yaml|yml;
        # an undeclared YAML beside them is named) — a `.yml` pack is checked
        # too, no longer passed over.
        packs_dir = repo / cr.RULE_PACKS.directory
        pack_files = cr.rule_pack_files(packs_dir) if packs_dir.is_dir() else []
        if not pack_files:
            print(f"ERROR: no rule packs found under {cr.RULE_PACKS.directory}/",
                  file=sys.stderr)
            return EXIT_CALLER_ERROR
        copies = read_copies(repo, pack_files)
        # Every copy's exprs printed in one da-read run (canonical_exprs keeps them).
        canonical_exprs([str(r["expr"]) for both in copies.values() for groups in both
                         for g in groups for r in g.get("rules") or [] if "expr" in r])
        for pf in pack_files:
            name = cr.RULE_PACKS.member(pf)
            ok, findings = check_pack(repo, name, copies.get(name), source=pf)
            results[name] = {"ok": ok, "findings": findings}
            if not ok:
                any_drift = True
    except cr.ConsumerReadError as exc:
        # #3206: a copy Prometheus' rule loader refuses (named, with the
        # loader's reason), or no da-read — the parse-failure exit as before;
        # #3471: an undeclared YAML in rule-packs/ too.
        print(f"ERROR: {cr.error_text(exc)}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    if not args.json:
        for name, r in results.items():
            mark = "✅" if r["ok"] else "❌"
            print(f"  {mark} {name}")
            for f in r["findings"]:
                print(f"       {f}")
        total = len(results)
        bad = sum(1 for r in results.values() if not r["ok"])
        print(f"\nRule-pack sync: {total - bad}/{total} packs in sync"
              + (f" — {bad} with drift" if bad else ""))

    if any_drift and args.ci:
        print("\n❌ Rule-pack copy drift detected. The 2 copies "
              "(rule-packs/ ↔ configmap) must match semantically.",
              file=sys.stderr)
    status = EXIT_VIOLATION if any_drift and args.ci else EXIT_OK
    if args.json:
        return Report(results, status)  # #3216: run() encodes it
    return status


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)  # #3216: run() encodes the --json document
