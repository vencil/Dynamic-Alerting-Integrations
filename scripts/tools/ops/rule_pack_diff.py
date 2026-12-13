#!/usr/bin/env python3
"""rule_pack_diff.py — Rule Pack version diff for upgrade audits.

Mechanical comparison between two Rule Pack YAML files (e.g. v1.0.0 and
v2.0.0 of the same pack), reporting added / removed / modified rules
and flagging label-schema-breaking changes that could silently break
customer disable lists and Alertmanager silencer matchers.

Use case (per docs/scenarios/staged-adoption-guide.md §7.3):
    When the platform ships Rule Pack v2, customers with existing
    `custom_*` overrides need to know which v1 alertnames / labels
    changed, so their disable configs + AM silencer matchers still
    point at the right targets and don't silently fail → alert storm
    from v1-silencer-misses-v2-alert double-firing.

What counts as breaking (triggers exit 1 in --ci mode):

  Removal-class (affects v1 names not in v2):
    - Alert removed or renamed      → AM silencer matchers on alertname
                                       silently miss; double-fire risk
    - Recording rule removed        → downstream alert expressions
                                       referencing the metric_name produce
                                       empty/error results

  Modification-class (per `_is_breaking`):
    - Label key added or removed       → matchers checking that key break
    - Label value strict-equality change → equality matchers miss
    - Alert ↔ record kind swap         → silencers don't apply to records

What is reported but NOT flagged breaking:
    - PromQL expression changes (semantic equivalence is undecidable;
      flag for human review but don't auto-classify). Trailing/leading
      whitespace differences are normalised away — `expr: |` (literal
      block; pyyaml appends \\n) and `expr: "..."` (quoted) with the
      same PromQL body compare equal.
    - Annotation changes (informational; no operational impact)
    - Every other rule field — `for:`, `keep_firing_for:` and whatever
      Prometheus' rule format adds next — old and new value side by side
      (`fields_changed`). The set is not listed here: Prometheus' rule
      loader refuses a field it does not know, so every field a loaded
      rule carries is one it acts on, and each is compared (#4462).
    - Same-name count anomalies (informational; pathological packs only)

Known limitations (out of MVP scope, document for follow-up):

    - Group-level fields (`interval`, `partial_response_strategy`,
      group-level `labels:`) are not compared. A v1→v2 upgrade that
      bumps a group's `interval` from 15s to 60s reduces alert
      sensitivity but this tool will report "no diff". Customers
      doing a critical-path upgrade should also `diff` the
      `groups[*]` fields outside of `rules[*]` manually.
    - `expr:` semantic equivalence is not decided. A rewrite from
      `up == 0` to `absent(up)` is reported as `expr_changed` even
      though they mean similar things — left to the human reviewer.

Inputs are file paths to YAML; no assumption about repository layout.
Typical invocation:
    git show v1.0.0:rule-packs/rule-pack-mariadb.yaml > /tmp/v1.yaml
    git show v2.0.0:rule-packs/rule-pack-mariadb.yaml > /tmp/v2.yaml
    da-tools rule-pack-diff --from /tmp/v1.yaml --to /tmp/v2.yaml

Usage:
    da-tools rule-pack-diff --from <v1.yaml> --to <v2.yaml>
    da-tools rule-pack-diff --from <v1> --to <v2> --json
    da-tools rule-pack-diff --from <v1> --to <v2> --ci  # exit 1 on breaking

Exit codes:
    0  no breaking changes (additions / annotation-only edits OK)
    1  breaking changes detected (label schema diff, removed alerts)
       — only when --ci is set; without --ci this still exits 0 and
       just prints the report
    2  caller error (bad arguments, file not found, malformed YAML)
"""
from __future__ import annotations

import argparse
import itertools
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# See _lib_compat.py module docstring for the rationale + sys.path layout.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import add_json_arg  # noqa: E402  (--json, one definition)
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR, Report  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)

import _lib_consumer_read  # noqa: E402  (#3206: rule packs as Prometheus reads them)
import _lib_input  # noqa: E402  (#4040: --from / --to are read once, here)


# ─── Parsing ──────────────────────────────────────────────────────────


def load_rule_pack_texts(texts: "list[tuple[str, str]]") -> "list[dict | None]":
    """Every pack of *texts* — ``(label, text)``, the text read once by
    ``_lib_input`` (#4040) — as Prometheus' rule loader reads it (#3206,
    ADR-036 §12: ``da-read prometheus-rules``, one run for all), in order;
    None for one it refuses (the reason is printed, naming the label: the
    flag and the path). The file is never opened again. Raises
    ``_lib_consumer_read.ConsumerReadError`` when da-read cannot be had."""
    results = _lib_consumer_read.prometheus_rule_text_results(texts)
    return [load_rule_pack(label, rule_file) for (label, _text), rule_file in zip(texts, results)]


def load_rule_pack(path: "Path | str", rule_file=None) -> dict | None:
    """The rule pack at *path* as Prometheus' rule loader reads it (*rule_file*
    from ``load_rule_pack_texts``, *path* then its label; read here when not
    given). Returns the
    top-level dict, or None when the loader refuses it (the reason printed)."""
    if rule_file is None:
        (rule_file,) = _lib_consumer_read.prometheus_rule_file_results([path])
    if rule_file.problem is not None:
        print(f"ERROR: Prometheus' rule loader refuses {path}: {rule_file.problem}",
              file=sys.stderr)
        return None
    data = rule_file.documents[0]
    if not isinstance(data, dict):
        print(
            f"ERROR: {path} did not parse to a YAML mapping at top level",
            file=sys.stderr,
        )
        return None
    # `groups:` must be a list (or absent → treated as []). If a user puts
    # a dict or scalar there, the silent fallback in extract_rules would
    # produce a misleading empty diff. Better to fail loudly.
    groups = data.get("groups")
    if groups is not None and not isinstance(groups, list):
        print(
            f"ERROR: {path} top-level `groups:` must be a list, got "
            f"{type(groups).__name__}",
            file=sys.stderr,
        )
        return None
    return data


def extract_rules(pack: dict) -> dict[str, list[dict]]:
    """Index rules by name. Returns {name: [rule_entry, ...]}.

    A rule_entry is the raw dict with added `_group` field for context.
    Both `alert:` and `record:` rules are indexed; their kind is recorded
    in `_kind`. Names can appear multiple times across groups; the list
    captures all occurrences.
    """
    index: dict[str, list[dict]] = defaultdict(list)
    for group in pack.get("groups", []) or []:
        if not isinstance(group, dict):
            continue
        group_name = group.get("name", "<unnamed>")
        for rule in group.get("rules", []) or []:
            if not isinstance(rule, dict):
                continue
            name = rule.get("alert") or rule.get("record")
            if not name:
                continue
            kind = "alert" if "alert" in rule else "record"
            entry = dict(rule)
            entry["_group"] = group_name
            entry["_kind"] = kind
            index[name].append(entry)
    return dict(index)


# ─── Diff computation ─────────────────────────────────────────────────


def _label_keys(rule: dict) -> set[str]:
    """Return the set of label keys defined on a rule (empty set if none)."""
    labels = rule.get("labels")
    if isinstance(labels, dict):
        return set(labels.keys())
    return set()


def _label_value_diff(v1: dict, v2: dict) -> dict[str, tuple]:
    """Per-key value diff for keys present in both versions.

    Returns {key: (v1_value, v2_value)} only for keys whose values differ.
    """
    out: dict[str, tuple] = {}
    l1 = v1.get("labels") if isinstance(v1.get("labels"), dict) else {}
    l2 = v2.get("labels") if isinstance(v2.get("labels"), dict) else {}
    for key in set(l1) & set(l2):
        if l1[key] != l2[key]:
            out[key] = (l1[key], l2[key])
    return out


def _normalize_expr(value) -> str | None:
    """Strip leading/trailing whitespace from a PromQL expr for comparison.

    Why: YAML's literal block (`expr: |`) appends a trailing `\\n` while
    quoted scalars (`expr: "..."`) don't, so byte-identical PromQL written
    in two different YAML styles compares unequal and triggers a false-
    positive `expr_changed`. Trailing whitespace is semantically irrelevant
    to PromQL — strip it before the equality check.
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip()
    # Non-string expr is a YAML schema violation; pass through for the
    # later equality check to surface as `expr_changed` regardless.
    return value


#: Rule fields with a comparison of their own; every other field a loaded
#: rule carries goes through ``_field_diff``. ``_group`` / ``_kind`` are
#: added by ``extract_rules``.
_COMPARED_APART = frozenset({"alert", "record", "expr", "labels", "annotations",
                             "_group", "_kind"})


def _field_diff(v1: dict, v2: dict) -> dict[str, tuple]:
    """{field: (v1_value, v2_value)} for each rule field outside
    ``_COMPARED_APART`` whose value differs; None stands for "not set".

    Prometheus' rule loader refuses a field it does not know (the packs are
    read through it), so the keys seen here are exactly the fields of its
    rule format — ``for``, ``keep_firing_for`` today — and a field it adds
    later is compared without a change here (#4462).
    """
    fields = (set(v1) | set(v2)) - _COMPARED_APART
    return {f: (v1.get(f), v2.get(f)) for f in sorted(fields)
            if v1.get(f) != v2.get(f)}


def _classify_modification(v1: dict, v2: dict) -> dict:
    """Compare two same-named rules. Return a change descriptor.

    Fields:
        expr_changed: bool       — PromQL `expr:` differs (whitespace-normalised)
        labels_added: set        — keys in v2.labels not in v1.labels
        labels_removed: set      — keys in v1.labels not in v2.labels
        label_values_changed: {key: (v1_val, v2_val)} — value-only changes
        annotation_changed: bool — annotation:` differs (informational)
        fields_changed: {field: (v1_val, v2_val)} — every other rule field
                                   that differs (`for`, `keep_firing_for`, …);
                                   None for a side that does not set it
        kind_changed: bool       — alert vs record (very breaking)

    Every value is falsy when nothing changed, so ``any(change.values())``
    is "this rule changed" — no second list of fields to keep in step.
    """
    l1_keys = _label_keys(v1)
    l2_keys = _label_keys(v2)
    return {
        "expr_changed": _normalize_expr(v1.get("expr"))
        != _normalize_expr(v2.get("expr")),
        "labels_added": sorted(l2_keys - l1_keys),
        "labels_removed": sorted(l1_keys - l2_keys),
        "label_values_changed": _label_value_diff(v1, v2),
        "annotation_changed": v1.get("annotations") != v2.get("annotations"),
        "fields_changed": _field_diff(v1, v2),
        "kind_changed": v1.get("_kind") != v2.get("_kind"),
    }


def _is_breaking(change: dict) -> bool:
    """Decide whether a change descriptor counts as breaking.

    Breaking = something that would cause a customer's existing AM
    silencer matchers / disable list entries to silently mismatch.
    """
    return bool(
        change["labels_added"]
        or change["labels_removed"]
        or change["label_values_changed"]
        or change["kind_changed"]
    )


def diff_packs(v1: dict, v2: dict) -> dict:
    """Compute a diff report between two rule pack YAML dicts.

    Returns a structured report (suitable for JSON output) with these keys:
        added:    list of rule names new in v2
        removed:  list of rule names gone from v1
        modified: list of {name, change_descriptor} entries
        breaking_modifications: subset of `modified` flagged breaking
        added_alert_names: list of *alert* (not record) names added
        removed_alert_names: list of *alert* names removed
        counts: {summary counts}
    """
    v1_index = extract_rules(v1)
    v2_index = extract_rules(v2)

    v1_names = set(v1_index.keys())
    v2_names = set(v2_index.keys())

    added = sorted(v2_names - v1_names)
    removed = sorted(v1_names - v2_names)

    modified: list[dict] = []
    breaking: list[dict] = []
    count_anomalies: list[dict] = []
    for name in sorted(v1_names & v2_names):
        # Same-named rules CAN appear multiple times per group, though
        # this is pathological in well-formed rule packs (canonical packs
        # have unique alertnames). zip_longest preserves visibility into
        # count mismatches — if v1 has 2 instances of "FooAlert" and v2
        # has 1, the second pairing yields (v1_rule, None) and is
        # captured as a missing-counterpart in count_anomalies instead of
        # being silently dropped.
        v1_rules = v1_index[name]
        v2_rules = v2_index[name]
        if len(v1_rules) != len(v2_rules):
            count_anomalies.append(
                {
                    "name": name,
                    "v1_count": len(v1_rules),
                    "v2_count": len(v2_rules),
                    "reason": "same name appears different number of times in v1 vs v2",
                }
            )
        for v1_rule, v2_rule in itertools.zip_longest(v1_rules, v2_rules):
            if v1_rule is None or v2_rule is None:
                # Count mismatch — already recorded above; skip
                # per-field comparison (no counterpart to compare).
                continue
            change = _classify_modification(v1_rule, v2_rule)
            if any(change.values()):
                entry = {
                    "name": name,
                    "group_v1": v1_rule.get("_group"),
                    "group_v2": v2_rule.get("_group"),
                    "kind": v2_rule.get("_kind", v1_rule.get("_kind")),
                    "change": change,
                }
                modified.append(entry)
                if _is_breaking(change):
                    breaking.append(entry)

    # Convenience subsets by kind. Both matter operationally for v1→v2
    # upgrades but the failure modes differ:
    #   - removed alerts → AM silencer matchers on alertname silently miss
    #     (double-fire risk during upgrade)
    #   - removed records → downstream rule expressions referencing the
    #     recording rule's metric_name produce empty/error results
    # Customers (and the --ci CI gate) care about both.
    added_alert_names = sorted(
        n for n in added if any(r["_kind"] == "alert" for r in v2_index[n])
    )
    removed_alert_names = sorted(
        n for n in removed if any(r["_kind"] == "alert" for r in v1_index[n])
    )
    added_record_names = sorted(
        n for n in added if any(r["_kind"] == "record" for r in v2_index[n])
    )
    removed_record_names = sorted(
        n for n in removed if any(r["_kind"] == "record" for r in v1_index[n])
    )

    return {
        "added": added,
        "removed": removed,
        "modified": modified,
        "breaking_modifications": breaking,
        "added_alert_names": added_alert_names,
        "removed_alert_names": removed_alert_names,
        "added_record_names": added_record_names,
        "removed_record_names": removed_record_names,
        "count_anomalies": count_anomalies,
        "counts": {
            "v1_total_rules": sum(len(v) for v in v1_index.values()),
            "v2_total_rules": sum(len(v) for v in v2_index.values()),
            "added": len(added),
            "removed": len(removed),
            "modified": len(modified),
            "breaking": len(breaking),
            "count_anomalies": len(count_anomalies),
        },
    }


# ─── Rendering ────────────────────────────────────────────────────────


def _shown(value) -> str:
    """A rule field's value in the text report; "(unset)" for absent."""
    return "(unset)" if value is None else str(value)


def _informational(change: dict) -> list[str]:
    """The non-breaking parts of *change*, one short note each."""
    notes = []
    if change["expr_changed"]:
        notes.append("expr")
    if change["annotation_changed"]:
        notes.append("annotations")
    for field, (old, new) in change["fields_changed"].items():
        notes.append(f"{field}: {_shown(old)} → {_shown(new)}")
    return notes


def render_text(report: dict, *, from_path: str, to_path: str) -> None:
    """Print human-readable diff."""
    c = report["counts"]
    print(f"Rule Pack Diff")
    print(f"  from: {from_path}  ({c['v1_total_rules']} rule(s))")
    print(f"  to:   {to_path}  ({c['v2_total_rules']} rule(s))")
    print()
    print(
        f"Summary: +{c['added']} added / -{c['removed']} removed / "
        f"~{c['modified']} modified ({c['breaking']} breaking)"
    )
    print()

    if report["removed_alert_names"]:
        print("⚠️  Removed alerts (silencer matchers on alertname will silently miss):")
        for name in report["removed_alert_names"]:
            print(f"    - {name}")
        print()

    if report.get("removed_record_names"):
        print("⚠️  Removed recording rules (downstream alerts referencing these expressions will break):")
        for name in report["removed_record_names"]:
            print(f"    - {name}")
        print()

    if report["added_alert_names"]:
        print("➕ Added alerts:")
        for name in report["added_alert_names"]:
            print(f"    + {name}")
        print()

    if report.get("added_record_names"):
        print("➕ Added recording rules:")
        for name in report["added_record_names"]:
            print(f"    + {name}")
        print()

    if report["breaking_modifications"]:
        print("⚠️  Breaking modifications (label schema changes — matchers may break):")
        for entry in report["breaking_modifications"]:
            change = entry["change"]
            print(f"    ~ {entry['name']} (group: {entry['group_v2']})")
            if change["labels_added"]:
                print(f"        labels added:   {', '.join(change['labels_added'])}")
            if change["labels_removed"]:
                print(f"        labels removed: {', '.join(change['labels_removed'])}")
            if change["label_values_changed"]:
                for k, (v1, v2) in change["label_values_changed"].items():
                    print(f"        label {k}: {v1!r} → {v2!r}")
            if change["kind_changed"]:
                print("        kind: alert ↔ record swap (silencer matchers don't apply to recording rules)")
            # The same rule's other changes are not hidden behind the breaking ones.
            for note in _informational(change):
                print(f"        {note}")
        print()

    non_breaking_mods = [
        e
        for e in report["modified"]
        if e not in report["breaking_modifications"]
    ]
    if non_breaking_mods:
        print(
            f"Modified ({len(non_breaking_mods)} non-breaking — review for semantic changes):"
        )
        for entry in non_breaking_mods:
            print(f"    ~ {entry['name']}  ({', '.join(_informational(entry['change']))})")
        print()

    if report.get("count_anomalies"):
        print(
            f"⚠️  Same-name count anomalies ({len(report['count_anomalies'])} — "
            f"name appears different number of times in v1 vs v2):"
        )
        for a in report["count_anomalies"]:
            print(
                f"    ? {a['name']}: v1={a['v1_count']}× v2={a['v2_count']}×"
            )
        print()

    if (
        not report["added"]
        and not report["removed"]
        and not report["modified"]
        and not report.get("count_anomalies")
    ):
        print("✓ No differences detected.")


def compute_exit_code(report: dict, *, ci: bool) -> int:
    """0 unless --ci AND breaking changes present."""
    if ci and (report["counts"]["breaking"] > 0 or report["counts"]["removed"] > 0):
        # In --ci mode, removed alerts are also treated as breaking (silencer
        # matchers on the removed alertname will silently miss the v2 world).
        return EXIT_VIOLATION
    return EXIT_OK


# ─── Main ─────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> "int | Report":
    try_utf8_stdout()
    ap = ToolArgumentParser(
        description="Mechanical diff between two Rule Pack YAML versions.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  da-tools rule-pack-diff --from v1.yaml --to v2.yaml\n"
            "  da-tools rule-pack-diff --from v1.yaml --to v2.yaml --json\n"
            "  da-tools rule-pack-diff --from v1.yaml --to v2.yaml --ci\n"
            "\n"
            "Typical workflow:\n"
            "  git show v1.0.0:rule-packs/rule-pack-mariadb.yaml > /tmp/v1.yaml\n"
            "  git show v2.0.0:rule-packs/rule-pack-mariadb.yaml > /tmp/v2.yaml\n"
            "  da-tools rule-pack-diff --from /tmp/v1.yaml --to /tmp/v2.yaml\n"
        ),
    )
    # #4040: each file is read once, by _lib_input; da-read reads that text.
    _lib_input.add_input(ap, "--from", decode=_lib_input.Document("text", str), required=True,
                         help="Path to the older rule pack YAML (e.g. v1.0.0).")
    _lib_input.add_input(ap, "--to", decode=_lib_input.Document("text", str), required=True,
                         help="Path to the newer rule pack YAML (e.g. v2.0.0).")
    add_json_arg(ap, "Emit machine-readable JSON report instead of human-readable text.")
    ap.add_argument(
        "--ci",
        action="store_true",
        help=(
            "Exit 1 when breaking changes are present (removed alerts, "
            "label schema changes). Without --ci, the report prints and "
            "the tool exits 0 regardless of diff content."
        ),
    )
    args = ap.parse_args(argv)

    from_path = Path(getattr(args, "from"))
    to_path = Path(args.to)
    # Both judged before either is refused: one run names every bad input.
    old, new = _lib_input.documents(args, ["from", "to"], lang="en")

    try:
        v1, v2 = load_rule_pack_texts([(_lib_input.named(args, "from"), old),
                                       (_lib_input.named(args, "to"), new)])
    except _lib_consumer_read.ConsumerReadError as exc:
        print(f"ERROR: {_lib_consumer_read.error_text(exc)}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    if v1 is None or v2 is None:
        return EXIT_CALLER_ERROR

    report = diff_packs(v1, v2)
    # P1: include input paths in the report so JSON consumers can correlate
    # automation outputs with what was compared.
    report["from_path"] = str(from_path)
    report["to_path"] = str(to_path)

    status = compute_exit_code(report, ci=args.ci)
    if args.json:
        # #3216: run() encodes it. A tuple is a JSON array, so
        # `label_values_changed: {key: (v1, v2)}` reads `{"key": [v1, v2]}`;
        # a date is ISO 8601, and a value JSON cannot carry is the
        # `output_not_serializable` exit, not its str().
        return Report(report, status)
    render_text(report, from_path=str(from_path), to_path=str(to_path))
    return status


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
