#!/usr/bin/env python3
"""test_rule_pack_diff.py — tests for da-tools rule-pack-diff (#405 Cat D).

Coverage:
  - load_rule_pack: valid YAML / missing file / invalid YAML / non-dict top-level
  - extract_rules: alert + record indexing, group context, name-only de-dup
  - _label_keys / _label_value_diff: helpers
  - _classify_modification: all change types covered
  - _is_breaking: classification logic for each breaking category
  - diff_packs: added / removed / modified / breaking categorisation
  - render_text: human-readable output emission
  - compute_exit_code: --ci semantics
  - main() end-to-end via argv with file fixtures

Usage:
  pytest tests/ops/test_rule_pack_diff.py -v
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml
from textwrap import dedent

import pytest

import rule_pack_diff as rpd
from _lib_exitcodes import CallerError, emit_result  # noqa: E402  (#3216: in-process main() → exit status)


# ─── Fixtures: minimal valid rule pack snippets ───────────────────────


@pytest.fixture
def empty_pack(tmp_path: Path) -> Path:
    p = tmp_path / "empty.yaml"
    p.write_text("groups: []\n", encoding="utf-8")
    return p


def _write_pack(path: Path, content: str) -> Path:
    """Write a dedented YAML pack snippet to path."""
    path.write_text(dedent(content).lstrip(), encoding="utf-8")
    return path


# ─── load_rule_pack ───────────────────────────────────────────────────


def test_load_rule_pack_valid(tmp_path):
    p = _write_pack(tmp_path / "v.yaml", """
        groups:
          - name: g1
            rules:
              - alert: A1
                expr: up == 0
                labels:
                  severity: warning
    """)
    data = rpd.load_rule_pack(p)
    assert data is not None
    assert data["groups"][0]["name"] == "g1"


def test_load_rule_pack_missing_file(tmp_path, capsys):
    data = rpd.load_rule_pack(tmp_path / "nonexistent.yaml")
    assert data is None
    err = capsys.readouterr().err
    # #3943: refused by _lib_consumer_read itself (CANNOT_OPEN + strerror)
    assert "Prometheus' rule loader refuses" in err and "the file cannot be opened" in err
    assert "no such file" in err.lower()


def test_load_rule_pack_invalid_yaml(tmp_path, capsys):
    p = tmp_path / "broken.yaml"
    p.write_text("groups: [unclosed list\n", encoding="utf-8")
    data = rpd.load_rule_pack(p)
    assert data is None
    err = capsys.readouterr().err
    assert "Prometheus' rule loader refuses" in err and "broken.yaml" in err


def test_load_rule_pack_top_level_not_mapping(tmp_path, capsys):
    """YAML that parses but to a list / string / None must be rejected."""
    p = tmp_path / "list.yaml"
    p.write_text("- just\n- a\n- list\n", encoding="utf-8")
    data = rpd.load_rule_pack(p)
    assert data is None
    err = capsys.readouterr().err
    assert "Prometheus' rule loader refuses" in err and "cannot unmarshal !!seq" in err


def test_load_rule_pack_groups_not_a_list_explicit_error(tmp_path, capsys):
    """If `groups:` is a dict or scalar instead of a list, fail loudly
    rather than silently producing an empty diff. Without this, a typo
    like `groups: {g1: rules}` (intended as a list of group dicts but
    accidentally written as a dict) would parse, produce zero rules,
    and report 'no differences' — masking the real malformed input."""
    p = tmp_path / "broken.yaml"
    p.write_text("groups:\n  g1: rules\n", encoding="utf-8")
    data = rpd.load_rule_pack(p)
    assert data is None
    err = capsys.readouterr().err
    assert "Prometheus' rule loader refuses" in err
    assert "cannot unmarshal !!map into []rulefmt.RuleGroup" in err


# ─── extract_rules ────────────────────────────────────────────────────


def test_extract_rules_indexes_alerts_and_records(tmp_path):
    p = _write_pack(tmp_path / "v.yaml", """
        groups:
          - name: g1
            rules:
              - alert: A1
                expr: up == 0
              - record: r1
                expr: rate(x[5m])
          - name: g2
            rules:
              - alert: A2
                expr: down == 1
    """)
    pack = rpd.load_rule_pack(p)
    index = rpd.extract_rules(pack)
    assert set(index.keys()) == {"A1", "r1", "A2"}
    # Group context preserved
    assert index["A1"][0]["_group"] == "g1"
    assert index["A2"][0]["_group"] == "g2"
    # Kind recorded
    assert index["A1"][0]["_kind"] == "alert"
    assert index["r1"][0]["_kind"] == "record"


def test_extract_rules_empty_groups(empty_pack):
    pack = rpd.load_rule_pack(empty_pack)
    assert rpd.extract_rules(pack) == {}


def test_extract_rules_handles_missing_groups_key(tmp_path):
    p = tmp_path / "v.yaml"
    p.write_text("other_key: stuff\n", encoding="utf-8")
    # #3206: Prometheus' rule loader refuses the unknown key, so the loader
    # answers None; extract_rules itself takes a groups-less mapping.
    assert rpd.load_rule_pack(p) is None
    assert rpd.extract_rules({"other_key": "stuff"}) == {}


def test_extract_rules_handles_null_groups(tmp_path):
    p = tmp_path / "v.yaml"
    p.write_text("groups: null\n", encoding="utf-8")
    pack = rpd.load_rule_pack(p)
    assert rpd.extract_rules(pack) == {}


def test_extract_rules_skips_malformed_entries(tmp_path):
    """Non-dict entries in groups[] or rules[] are skipped, not crashed on."""
    p = _write_pack(tmp_path / "v.yaml", """
        groups:
          - name: g1
            rules:
              - alert: A1
                expr: up == 0
              - "not a dict, just a string"
              - record: r1
                expr: x
          - "junk top-level"
    """)
    # Prometheus refuses such a pack (load_rule_pack answers None, #3206);
    # extract_rules stays robust to it when handed the shape directly.
    assert rpd.load_rule_pack(p) is None
    pack = yaml.safe_load(p.read_text(encoding="utf-8"))
    index = rpd.extract_rules(pack)
    assert set(index.keys()) == {"A1", "r1"}


def test_extract_rules_skips_rules_without_name(tmp_path):
    p = _write_pack(tmp_path / "v.yaml", """
        groups:
          - name: g1
            rules:
              - expr: up == 0
                annotations: {summary: 'has expr but no alert: nor record:'}
              - alert: A1
                expr: x
    """)
    assert rpd.load_rule_pack(p) is None   # Prometheus refuses it (#3206)
    pack = yaml.safe_load(p.read_text(encoding="utf-8"))
    index = rpd.extract_rules(pack)
    assert set(index.keys()) == {"A1"}


# ─── _classify_modification / _is_breaking ────────────────────────────


def test_normalize_expr_strips_trailing_newline():
    """YAML literal block (`expr: |`) appends \\n; quoted scalar doesn't.
    Without normalisation the same PromQL written in two styles would
    compare unequal and trigger a false-positive expr_changed flag."""
    assert rpd._normalize_expr("rate(x[5m])\n") == "rate(x[5m])"
    assert rpd._normalize_expr("rate(x[5m])") == "rate(x[5m])"
    assert rpd._normalize_expr("  rate(x[5m])  ") == "rate(x[5m])"


def test_normalize_expr_none():
    assert rpd._normalize_expr(None) is None


def test_classify_no_expr_change_when_only_yaml_style_differs():
    """A v1 using `expr: |` literal-block and v2 using `expr: "..."`
    quoted scalar with the same PromQL body must NOT produce
    expr_changed — that would noise up every Rule Pack PR that reformats
    YAML scalar style."""
    import yaml as _yaml
    v1_pack = _yaml.safe_load(
        "groups:\n"
        "  - name: g\n"
        "    rules:\n"
        "      - alert: A\n"
        "        expr: |\n"
        "          rate(x[5m])\n"
        "        labels: {severity: warning}\n"
    )
    v2_pack = _yaml.safe_load(
        'groups:\n'
        '  - name: g\n'
        '    rules:\n'
        '      - alert: A\n'
        '        expr: "rate(x[5m])"\n'
        '        labels: {severity: warning}\n'
    )
    r = rpd.diff_packs(v1_pack, v2_pack)
    assert r["modified"] == [], (
        "Same PromQL in different YAML scalar styles should not be reported "
        f"as expr_changed; got: {r['modified']}"
    )
    assert r["counts"]["breaking"] == 0


def test_classify_no_change():
    r = {"expr": "up", "labels": {"severity": "warning"}}
    change = rpd._classify_modification(dict(r, _kind="alert"), dict(r, _kind="alert"))
    assert not any(change.values())
    assert not rpd._is_breaking(change)


@pytest.mark.parametrize("old, new", [
    ({}, {"keep_firing_for": "10m"}),
    ({"keep_firing_for": "10m"}, {}),
    ({"keep_firing_for": "10m"}, {"keep_firing_for": "15m"}),
    ({"for": "5m"}, {"for": "10m"}),
    ({}, {"for": "5m"}),
])
def test_classify_other_rule_fields_are_compared(old, new):
    """#4462: `keep_firing_for` changes when an alert resolves; adding,
    dropping or changing it — like `for:` — is a modification, old and new
    value side by side (None = not set), and not breaking."""
    base = {"alert": "A", "expr": "up", "_kind": "alert"}
    change = rpd._classify_modification(dict(base, **old), dict(base, **new))
    (field,) = set(old) | set(new)
    assert change["fields_changed"] == {field: (old.get(field), new.get(field))}
    assert not rpd._is_breaking(change)


def test_classify_label_added_is_breaking():
    v1 = {"expr": "up", "labels": {"severity": "warning"}, "_kind": "alert"}
    v2 = {
        "expr": "up",
        "labels": {"severity": "warning", "team": "sre"},
        "_kind": "alert",
    }
    change = rpd._classify_modification(v1, v2)
    assert change["labels_added"] == ["team"]
    assert rpd._is_breaking(change), (
        "Adding a label key changes the matcher surface — breaking"
    )


def test_classify_label_removed_is_breaking():
    v1 = {"expr": "up", "labels": {"severity": "warning", "team": "sre"}, "_kind": "alert"}
    v2 = {"expr": "up", "labels": {"severity": "warning"}, "_kind": "alert"}
    change = rpd._classify_modification(v1, v2)
    assert change["labels_removed"] == ["team"]
    assert rpd._is_breaking(change)


def test_classify_label_value_changed_is_breaking():
    v1 = {"expr": "up", "labels": {"severity": "warning"}, "_kind": "alert"}
    v2 = {"expr": "up", "labels": {"severity": "critical"}, "_kind": "alert"}
    change = rpd._classify_modification(v1, v2)
    assert change["label_values_changed"] == {"severity": ("warning", "critical")}
    assert rpd._is_breaking(change), (
        "AM matchers using `severity=\"warning\"` will not match v2's `critical`"
    )


def test_classify_expr_only_change_not_breaking():
    """Expression edits are flagged for review but not auto-breaking
    (semantic equivalence is undecidable)."""
    v1 = {"expr": "up == 0", "labels": {"severity": "warning"}, "_kind": "alert"}
    v2 = {"expr": "absent(up)", "labels": {"severity": "warning"}, "_kind": "alert"}
    change = rpd._classify_modification(v1, v2)
    assert change["expr_changed"]
    assert not rpd._is_breaking(change), (
        "Expression change without label-schema change is informational, not breaking"
    )


def test_classify_annotation_change_not_breaking():
    v1 = {"expr": "up", "labels": {"severity": "warning"}, "annotations": {"summary": "A"}, "_kind": "alert"}
    v2 = {"expr": "up", "labels": {"severity": "warning"}, "annotations": {"summary": "B"}, "_kind": "alert"}
    change = rpd._classify_modification(v1, v2)
    assert change["annotation_changed"]
    assert not rpd._is_breaking(change)


def test_classify_kind_swap_is_breaking():
    """alert → record (or vice versa) is breaking: silencer matchers don't
    apply to recording rules at all."""
    v1 = {"expr": "up", "labels": {"severity": "warning"}, "_kind": "alert"}
    v2 = {"expr": "up", "labels": {"severity": "warning"}, "_kind": "record"}
    change = rpd._classify_modification(v1, v2)
    assert change["kind_changed"]
    assert rpd._is_breaking(change)


# ─── diff_packs end-to-end ────────────────────────────────────────────


def _pack_from(yaml_text: str) -> dict:
    """Helper: parse inline YAML string to dict for diff_packs input."""
    import yaml
    return yaml.safe_load(dedent(yaml_text).lstrip())


def test_diff_no_changes():
    pack = _pack_from("""
        groups:
          - name: g
            rules:
              - alert: A
                expr: up
                labels: {severity: warning}
    """)
    r = rpd.diff_packs(pack, pack)
    assert r["added"] == []
    assert r["removed"] == []
    assert r["modified"] == []
    assert r["breaking_modifications"] == []


def test_diff_added_alert():
    v1 = _pack_from("""
        groups:
          - {name: g, rules: [{alert: A1, expr: up, labels: {severity: warning}}]}
    """)
    v2 = _pack_from("""
        groups:
          - {name: g, rules: [
              {alert: A1, expr: up, labels: {severity: warning}},
              {alert: A2, expr: down, labels: {severity: critical}}
          ]}
    """)
    r = rpd.diff_packs(v1, v2)
    assert r["added"] == ["A2"]
    assert r["added_alert_names"] == ["A2"]
    assert r["removed"] == []


def test_diff_removed_alert():
    v1 = _pack_from("""
        groups:
          - {name: g, rules: [
              {alert: A1, expr: up, labels: {severity: warning}},
              {alert: A2, expr: down, labels: {severity: critical}}
          ]}
    """)
    v2 = _pack_from("""
        groups:
          - {name: g, rules: [{alert: A1, expr: up, labels: {severity: warning}}]}
    """)
    r = rpd.diff_packs(v1, v2)
    assert r["removed"] == ["A2"]
    assert r["removed_alert_names"] == ["A2"]


def test_diff_breaking_label_schema_change():
    v1 = _pack_from("""
        groups:
          - {name: g, rules: [{alert: A1, expr: up, labels: {severity: warning}}]}
    """)
    v2 = _pack_from("""
        groups:
          - {name: g, rules: [{alert: A1, expr: up, labels: {severity: warning, team: sre}}]}
    """)
    r = rpd.diff_packs(v1, v2)
    assert len(r["modified"]) == 1
    assert len(r["breaking_modifications"]) == 1
    assert r["counts"]["breaking"] == 1


def test_diff_record_rules_not_in_alert_subsets():
    """Recording rules tracked separately from alerts: appear in
    added_record_names (not added_alert_names) so customers can see
    both classes — silencer impact (alerts) vs downstream-expr-break
    impact (records) — without merging them."""
    v1 = _pack_from("""
        groups:
          - name: g
            rules:
              - record: r1
                expr: rate(x[5m])
    """)
    v2 = _pack_from("""
        groups:
          - name: g
            rules:
              - record: r1
                expr: rate(x[5m])
              - record: r2
                expr: rate(y[5m])
    """)
    r = rpd.diff_packs(v1, v2)
    assert r["added"] == ["r2"]
    assert r["added_alert_names"] == [], (
        "Recording rule additions should not appear in added_alert_names"
    )
    assert r["added_record_names"] == ["r2"], (
        "Recording rule additions should appear in added_record_names"
    )


def test_diff_empty_pack_pair_cold_start():
    """Both inputs are empty rule packs (groups: []) — the cold-start
    scenario for a brand-new pack being first-staged. Tool must handle
    gracefully without crashing."""
    empty1 = _pack_from("groups: []\n")
    empty2 = _pack_from("groups: []\n")
    r = rpd.diff_packs(empty1, empty2)
    assert r["added"] == []
    assert r["removed"] == []
    assert r["modified"] == []
    assert r["breaking_modifications"] == []
    assert r["added_alert_names"] == []
    assert r["removed_alert_names"] == []
    assert r["added_record_names"] == []
    assert r["removed_record_names"] == []
    assert r["counts"]["v1_total_rules"] == 0
    assert r["counts"]["v2_total_rules"] == 0


def test_diff_removed_recording_rule_in_record_subset():
    """Removed recording rule must appear in removed_record_names so
    customers see it in the upgrade audit — without this, removed
    records are invisible to text-output users and CI gate alike."""
    v1 = _pack_from("""
        groups:
          - name: g
            rules:
              - record: tenant:foo:rate5m
                expr: rate(x[5m])
              - alert: A
                expr: up
                labels: {severity: warning}
    """)
    v2 = _pack_from("""
        groups:
          - name: g
            rules:
              - alert: A
                expr: up
                labels: {severity: warning}
    """)
    r = rpd.diff_packs(v1, v2)
    assert "tenant:foo:rate5m" in r["removed"]
    assert r["removed_alert_names"] == []
    assert r["removed_record_names"] == ["tenant:foo:rate5m"]


def test_main_text_output_lists_removed_records(tmp_path, capsys):
    """Regression guard: removed recording rules must appear in text
    output. Previously they were silently invisible (only alerts were
    listed), so customers reading the report would think v2 was safer
    than it is."""
    v1 = _write_pack(tmp_path / "v1.yaml", """
        groups:
          - name: g
            rules:
              - record: tenant:dropped:rate5m
                expr: rate(x[5m])
    """)
    v2 = _write_pack(tmp_path / "v2.yaml", """
        groups:
          - name: g
            rules: []
    """)
    rc = emit_result(rpd.main(["--from", str(v1), "--to", str(v2)]))
    out = capsys.readouterr().out
    assert "Removed recording rules" in out
    assert "tenant:dropped:rate5m" in out
    assert "downstream alerts referencing these expressions will break" in out


def test_diff_counts_summary():
    v1 = _pack_from("""
        groups:
          - {name: g, rules: [
              {alert: A1, expr: up, labels: {severity: warning}},
              {alert: A2, expr: down}
          ]}
    """)
    v2 = _pack_from("""
        groups:
          - {name: g, rules: [
              {alert: A1, expr: up, labels: {severity: critical}},
              {alert: A3, expr: stuck}
          ]}
    """)
    r = rpd.diff_packs(v1, v2)
    c = r["counts"]
    assert c["v1_total_rules"] == 2
    assert c["v2_total_rules"] == 2
    assert c["added"] == 1  # A3
    assert c["removed"] == 1  # A2
    assert c["modified"] == 1  # A1 (label value changed)
    assert c["breaking"] == 1  # A1


# ─── compute_exit_code ────────────────────────────────────────────────


def test_exit_code_default_zero_with_breaking():
    """Without --ci, exit code is 0 even with breaking changes —
    reporting mode for human review."""
    report = {"counts": {"breaking": 3, "removed": 2}}
    assert rpd.compute_exit_code(report, ci=False) == 0


def test_exit_code_ci_breaking_exits_1():
    report = {"counts": {"breaking": 1, "removed": 0}}
    assert rpd.compute_exit_code(report, ci=True) == 1


def test_exit_code_ci_removed_exits_1():
    """Removed alerts are treated as breaking in --ci even without
    label-schema change. Silencer matchers on the alertname will silently
    miss in v2."""
    report = {"counts": {"breaking": 0, "removed": 1}}
    assert rpd.compute_exit_code(report, ci=True) == 1


def test_exit_code_ci_clean_exits_0():
    report = {"counts": {"breaking": 0, "removed": 0}}
    assert rpd.compute_exit_code(report, ci=True) == 0


# ─── #4462: every rule field is visible ───────────────────────────────


_KFF_V1 = """
    groups:
      - name: g
        rules:
          - alert: CrashLoop
            expr: up == 0
            for: 5m
            labels: {severity: warning}
"""


def test_main_reports_keep_firing_for_added(tmp_path, capsys):
    """#4462: the kubernetes pack ships `keep_firing_for`; adding it went
    through the loader and came out "No differences detected"."""
    v1 = _write_pack(tmp_path / "v1.yaml", _KFF_V1)
    v2 = _write_pack(tmp_path / "v2.yaml", _KFF_V1.replace(
        "for: 5m", "for: 5m\n            keep_firing_for: 10m"))
    rc = emit_result(rpd.main(["--from", str(v1), "--to", str(v2)]))
    out = capsys.readouterr().out
    assert rc == 0
    assert "No differences" not in out
    assert "~ CrashLoop  (keep_firing_for: (unset) → 10m)" in out
    rc = emit_result(rpd.main(["--from", str(v1), "--to", str(v2), "--json"]))
    assert rc == 0
    (entry,) = json.loads(capsys.readouterr().out)["modified"]
    assert entry["change"]["fields_changed"] == {"keep_firing_for": [None, "10m"]}


def test_breaking_entry_shows_its_other_changes(tmp_path, capsys):
    """A rule whose labels changed is listed under the breaking heading only;
    its `for:` / `keep_firing_for:` / expr change is printed there too, not
    dropped."""
    v1 = _write_pack(tmp_path / "v1.yaml", _KFF_V1)
    v2 = _write_pack(tmp_path / "v2.yaml", _KFF_V1.replace("for: 5m", "for: 10m").replace(
        "severity: warning", "severity: critical"))
    emit_result(rpd.main(["--from", str(v1), "--to", str(v2)]))
    out = capsys.readouterr().out
    assert "label severity: 'warning' → 'critical'" in out
    assert "        for: 5m → 10m" in out


def test_the_loader_admits_only_fields_it_knows(tmp_path, capsys):
    """The premise that makes `fields_changed` complete: a rule field
    Prometheus' rule format does not have never reaches the diff — the loader
    refuses the pack. If that stops holding, a field compared by nothing
    here could again pass as "no differences"."""
    v1 = _write_pack(tmp_path / "v1.yaml", _KFF_V1)
    v2 = _write_pack(tmp_path / "v2.yaml", _KFF_V1.replace("for: 5m", "for: 5m\n            not_a_field: 1"))
    rc = emit_result(rpd.main(["--from", str(v1), "--to", str(v2)]))
    assert rc == 2
    assert "not_a_field" in capsys.readouterr().err


def test_every_field_a_shipped_rule_sets_is_diffed():
    """Each field any shipped rule sets, taken away, is reported for that
    rule — measured on the packs as the loader reads them, so a field a pack
    starts using is covered without this test naming it."""
    from _tree import repo_files  # noqa: E402

    packs = [p for p in repo_files(".yaml") if p.parent.name == "rule-packs"
             and p.name.startswith("rule-pack-")]
    assert packs, "no rule-packs/rule-pack-*.yaml found"
    loaded = rpd.load_rule_pack_texts([(str(p), p.read_text(encoding="utf-8")) for p in packs])
    seen = set()
    for path, pack in zip(packs, loaded):
        assert pack is not None, path
        for gi, group in enumerate(pack.get("groups") or []):
            for ri, rule in enumerate(group.get("rules") or []):
                name = rule.get("alert") or rule.get("record")
                for field in set(rule) - {"alert", "record"}:
                    seen.add(field)
                    cut = {"groups": [{"name": group["name"], "rules": [
                        {k: v for k, v in rule.items() if k != field}]}]}
                    whole = {"groups": [{"name": group["name"], "rules": [rule]}]}
                    report = rpd.diff_packs(whole, cut)
                    assert [e["name"] for e in report["modified"]] == [name], (
                        f"{path.name}: dropping `{field}` from {name} is not reported")
    assert {"expr", "for", "labels", "annotations"} <= seen, f"read no rules: {seen}"


# ─── main() end-to-end ────────────────────────────────────────────────


@pytest.fixture
def v1_path(tmp_path):
    return _write_pack(tmp_path / "v1.yaml", """
        groups:
          - name: g
            rules:
              - alert: A1
                expr: up
                labels: {severity: warning}
    """)


@pytest.fixture
def v2_path(tmp_path):
    return _write_pack(tmp_path / "v2.yaml", """
        groups:
          - name: g
            rules:
              - alert: A1
                expr: up
                labels: {severity: warning, team: sre}  # breaking: label added
    """)


def test_main_text_output(v1_path, v2_path, capsys):
    rc = emit_result(rpd.main(["--from", str(v1_path), "--to", str(v2_path)]))
    out = capsys.readouterr().out
    assert "Breaking modifications" in out
    assert "A1" in out
    assert rc == 0  # no --ci → exit 0 even with breaking


def test_main_json_output_includes_breaking(v1_path, v2_path, capsys):
    rc = emit_result(rpd.main(["--from", str(v1_path), "--to", str(v2_path), "--json"]))
    report = json.loads(capsys.readouterr().out)
    assert report["counts"]["breaking"] == 1
    assert len(report["breaking_modifications"]) == 1
    assert rc == 0


@pytest.mark.parametrize("extra", [(), ("--json",)])
def test_main_ci_exits_1_on_breaking(v1_path, v2_path, capsys, extra):
    """Under --json too: the document goes out and the exit is the --ci verdict (#3216)."""
    rc = emit_result(rpd.main(["--from", str(v1_path), "--to", str(v2_path), "--ci", *extra]))
    assert rc == 1
    if extra:
        assert json.loads(capsys.readouterr().out)["counts"]["breaking"] == 1


def test_main_missing_input_exits_2(tmp_path):
    """#4040: --from / --to are declared inputs — a missing one is the
    caller error (rc 2 through run()) naming the flag, and both are named in
    one run, not the second only after the first is fixed."""
    with pytest.raises(CallerError) as exc:
        rpd.main(["--from", str(tmp_path / "nope.yaml"), "--to", str(tmp_path / "also.yaml")])
    assert str(exc.value) == (f"--from {tmp_path / 'nope.yaml'}: No such file or directory\n"
                              f"ERROR: --to {tmp_path / 'also.yaml'}: No such file or directory")
    assert exc.value.reason == "file_not_found"


def _da_read_that_breaks(tmp_path, monkeypatch, victim: Path) -> None:
    """DA_READ_BINARY: a wrapper that makes *victim* no rule pack (bytes da-read
    would refuse), then runs the real da-read — whatever the tool hands it."""
    real = rpd._lib_consumer_read.da_read_binary(None)
    if not real:
        pytest.skip("da-read is not built here")
    wrapper = tmp_path / "da-read-wrapper"
    wrapper.write_text(f"#!/bin/sh\nprintf 'groups: [\\n' > '{victim}'\nexec '{real}' \"$@\"\n",
                       encoding="utf-8")
    wrapper.chmod(0o755)
    monkeypatch.setenv("DA_READ_BINARY", str(wrapper))


def test_main_reads_each_pack_once(tmp_path, monkeypatch, capsys):
    """#4040: da-read reads the text _lib_input read — the path given is
    never opened again, so a pack changed while the reader runs is not what
    is compared."""
    v1 = _write_pack(tmp_path / "v1.yaml", """
        groups:
          - name: g1
            rules:
              - alert: A1
                expr: up == 0
    """)
    _da_read_that_breaks(tmp_path, monkeypatch, v1)
    rc = emit_result(rpd.main(["--from", str(v1), "--to", str(v1)]))
    assert rc == 0, capsys.readouterr().err
    assert "No differences detected" in capsys.readouterr().out


def test_main_names_the_flag_of_a_pack_the_loader_refuses(tmp_path, capsys):
    bad = tmp_path / "bad.yaml"
    bad.write_text("groups: [\n", encoding="utf-8")
    good = _write_pack(tmp_path / "good.yaml", "groups: []\n")
    rc = emit_result(rpd.main(["--from", str(good), "--to", str(bad)]))
    assert rc == 2
    err = capsys.readouterr().err
    assert f"Prometheus' rule loader refuses --to {bad}: " in err, err


def test_main_clean_diff_text(v1_path, capsys):
    """Same file vs itself → 'No differences detected'."""
    rc = emit_result(rpd.main(["--from", str(v1_path), "--to", str(v1_path)]))
    out = capsys.readouterr().out
    assert "No differences detected" in out
    assert rc == 0


def test_diff_same_name_count_mismatch_recorded(tmp_path):
    """If the same alertname appears 2× in v1 but 1× in v2 (or vice versa),
    the count mismatch must be captured in count_anomalies — not silently
    swallowed by the zip pairing. Catches pathological rule packs that
    duplicate alertnames (well-formed packs don't, but this defends).
    """
    v1 = _pack_from("""
        groups:
          - name: g1
            rules:
              - alert: FooAlert
                expr: up
                labels: {severity: warning}
          - name: g2
            rules:
              - alert: FooAlert
                expr: down
                labels: {severity: warning}
    """)
    v2 = _pack_from("""
        groups:
          - name: g1
            rules:
              - alert: FooAlert
                expr: up
                labels: {severity: warning}
    """)
    r = rpd.diff_packs(v1, v2)
    assert len(r["count_anomalies"]) == 1
    anomaly = r["count_anomalies"][0]
    assert anomaly["name"] == "FooAlert"
    assert anomaly["v1_count"] == 2
    assert anomaly["v2_count"] == 1
    assert r["counts"]["count_anomalies"] == 1


def test_main_json_includes_input_paths(v1_path, v2_path, capsys):
    """JSON output must include from_path / to_path so automation can
    correlate diff reports with the inputs that produced them."""
    rc = emit_result(rpd.main(["--from", str(v1_path), "--to", str(v2_path), "--json"]))
    assert rc == 0
    report = json.loads(capsys.readouterr().out)
    assert report["from_path"] == str(v1_path)
    assert report["to_path"] == str(v2_path)


def test_main_json_roundtrip_for_label_value_tuple(tmp_path, capsys):
    """JSON output's label_values_changed tuples must round-trip as
    arrays (not blow up serialisation)."""
    v1 = _write_pack(tmp_path / "v1.yaml", """
        groups:
          - {name: g, rules: [{alert: A1, expr: up, labels: {severity: warning}}]}
    """)
    v2 = _write_pack(tmp_path / "v2.yaml", """
        groups:
          - {name: g, rules: [{alert: A1, expr: up, labels: {severity: critical}}]}
    """)
    rc = emit_result(rpd.main(["--from", str(v1), "--to", str(v2), "--json"]))
    assert rc == 0
    report = json.loads(capsys.readouterr().out)
    breaking = report["breaking_modifications"][0]["change"]["label_values_changed"]
    # Tuple round-trips as a 2-element list
    assert breaking == {"severity": ["warning", "critical"]}


def test_a_refused_pack_is_named_as_the_declaration_names_it(tmp_path, monkeypatch, capsys):
    """#4040 review: the loader's refusal names the input as _lib_input's
    refusals do — the value as typed (`./` kept) and through safe_label (a
    newline in a path cannot print a line of its own)."""
    monkeypatch.chdir(tmp_path)
    bad = tmp_path / "b\nERROR: forged.yml"
    bad.write_text("groups: [\n", encoding="utf-8")
    (tmp_path / "good.yml").write_text("groups: []\n", encoding="utf-8")
    rc = emit_result(rpd.main(["--from", "./good.yml", "--to", f"./{bad.name}"]))
    assert rc == 2
    err = capsys.readouterr().err
    assert "\nERROR: forged.yml" not in err, err
    assert "refuses --to ./b" in err, err
