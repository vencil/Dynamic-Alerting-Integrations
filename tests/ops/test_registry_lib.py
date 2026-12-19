"""Tests for scripts/tools/ops/_registry_lib.py (TRK-339 WS1a / #1200).

Since D-A PR-3 the registry file is the hand-authored SoT and
scaffold_tenant.RULE_PACKS's threshold half is generated from it. Pins:
  - extraction structure (packs / keys / tiers / derived critical_of)
  - loud failure on identity collisions (never silently shadow a contract key)
  - load + schema-validate on the real committed registry
  - the registry is a fixed point of project -> extract, and an authored file
    that breaks an extraction rule is not
  - the generated RULE_PACKS module is fresh, and a stale one is caught
  - the semantic diff catches every field-level divergence, both directions
  - query helpers
"""
from __future__ import annotations

import copy
import importlib.util
import re
from pathlib import Path

import pytest
from _pysource import parse_py

REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = REPO_ROOT / "scripts" / "tools" / "ops" / "_registry_lib.py"

_spec = importlib.util.spec_from_file_location("_registry_lib", _SCRIPT)
lib = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lib)


# A minimal synthetic RULE_PACKS covering every extraction branch.
SYNTH_PACKS = {
    "alpha": {
        "display": "Alpha DB",
        "exporter": "alpha_exporter",
        "default_on": True,
        "rule_pack_file": "rule-packs/rule-pack-alpha.yaml",
        "thresholds": {
            "alpha_conn": {"value": 80, "unit": "count", "desc": "conn warning",
                           "metric_class": "saturation"},
            "alpha_conn_critical": {"value": 120, "unit": "count",
                                    "desc": "conn critical"},
            # no base key in this pack -> no critical_of, no inheritance, so
            # it must be classified explicitly (schema requires metric_class)
            "alpha_orphan_critical": {"value": 9, "unit": "count",
                                      "desc": "no base key in this pack",
                                      "metric_class": "state"},
        },
    },
    "beta": {
        "display": "Beta MQ",
        "exporter": "beta_exporter",
        "default_on": False,
        "rule_pack_file": "rule-packs/rule-pack-beta.yaml",
        "thresholds": {
            "beta_lag": {"value": 0.5, "unit": "seconds", "desc": "lag warning",
                         "metric_class": "replication"},
        },
    },
}


def _vendor(value) -> dict:
    """A `validation` that holds for a key shipping *value*: one vendor source using it."""
    return {"basis": "vendor", "sources": [{
        "org": "Example Vendor", "url": "https://example.com/alerts.yaml",
        "quote": f"expr: metric > {value}", "value": value}]}


def _armed(*default_keys: str, packs: dict | None = None) -> dict:
    """An arming table for *packs* (SYNTH_PACKS by default): `default` on
    *default_keys*, `site_specific` with both reasons on every other key that
    is not a `<base>_critical` — what strict arming demands of a full doc."""
    packs = SYNTH_PACKS if packs is None else packs
    out: dict = {}
    for pack in packs.values():
        tiers = pack.get("thresholds") or {}
        for key in tiers:
            base = key[: -len("_critical")] if key.endswith("_critical") else None
            if base and base in tiers:
                continue
            out[key] = ({"arming": "default", "portability": "portable",
                         "validation": _vendor(tiers[key]["value"])}
                        if key in default_keys else
                        {"arming": "operator", "portability": "site_specific",
                         "portability_reason": f"{key} depends on the site",
                         "portability_reason_zh": f"{key} 依部署而定"})
    return out


# ── extraction ────────────────────────────────────────────────────────────

def test_build_registry_doc_structure():
    doc = lib.build_registry_doc(SYNTH_PACKS)
    assert doc["version"] == 1
    assert set(doc["packs"]) == {"alpha", "beta"}
    # The pack's human face (display, default_on) is the pack catalog's and
    # its file name is derived: neither is extracted into the registry.
    assert doc["packs"]["alpha"] == {"exporter": "alpha_exporter"}
    assert doc["keys"]["alpha_conn"] == {
        "pack": "alpha", "value": 80, "unit": "count",
        "desc": "conn warning", "metric_class": "saturation",
    }
    # float values survive as-is
    assert doc["keys"]["beta_lag"]["value"] == 0.5


def test_critical_of_derived_only_when_base_exists_in_pack():
    doc = lib.build_registry_doc(SYNTH_PACKS)
    assert doc["keys"]["alpha_conn_critical"]["critical_of"] == "alpha_conn"
    # _critical WITHOUT a same-pack base key gets NO critical_of (never guess)
    assert "critical_of" not in doc["keys"]["alpha_orphan_critical"]


# ── metric_class: inheritance / strict completeness ───────────────────────

def test_critical_inherits_base_metric_class():
    doc = lib.build_registry_doc(SYNTH_PACKS)
    assert doc["keys"]["alpha_conn_critical"]["metric_class"] == "saturation"


def test_strict_unclassified_key_fails_loud():
    packs = copy.deepcopy(SYNTH_PACKS)
    del packs["beta"]["thresholds"]["beta_lag"]["metric_class"]
    with pytest.raises(ValueError, match="unclassified threshold keys"):
        lib.build_registry_doc(packs, strict_metric_class=True)


def test_real_registry_every_key_classified():
    """Every key carries a metric_class; the curated saturation set stays
    exactly the 22 bases (+ their _critical) it was before PR-3 folded the
    old backfill table into the file — the fold added NO new saturation."""
    doc = lib.build_registry_doc()
    classes = {k: e["metric_class"] for k, e in doc["keys"].items()}
    assert len(classes) == len(doc["keys"])  # no key unclassified
    saturation_bases = {
        k for k, e in doc["keys"].items()
        if e["metric_class"] == "saturation" and "critical_of" not in e
    }
    assert len(saturation_bases) == 22


def test_same_key_in_two_packs_fails_loud():
    packs = copy.deepcopy(SYNTH_PACKS)
    packs["beta"]["thresholds"]["alpha_conn"] = {
        "value": 1, "unit": "count", "desc": "shadow"}
    with pytest.raises(ValueError, match="ambiguous"):
        lib.build_registry_doc(packs)


# ── the real committed registry ───────────────────────────────────────────

def test_committed_registry_loads_and_validates():
    doc = lib.load_registry()
    assert lib.validate_registry(doc) == []
    assert len(doc["packs"]) >= 13
    assert len(doc["keys"]) >= 60


def test_committed_registry_is_a_fixed_point():
    """The invariant the gate enforces: project -> extract reproduces it."""
    assert lib.fixed_point_problems(lib.load_registry()) == []


def test_synthetic_doc_is_a_fixed_point():
    doc = lib.build_registry_doc(
        SYNTH_PACKS, arming=_armed("alpha_conn"),
        strict_metric_class=True, strict_arming=True)
    assert lib.fixed_point_problems(doc) == []
    assert lib.validate_registry(doc) == []


_BLOCKER = {"kind": "unwired", "tracking": 3770, "reason": "no source",
            "reason_zh": "沒有資料源"}


def _fixed_point_doc():
    return lib.build_registry_doc(
        SYNTH_PACKS, arming=_armed("alpha_conn"),
        deprecated_aliases={"alpha_conns": "alpha_conn"},
        strict_metric_class=True)


@pytest.mark.parametrize("label,mutate,expect", [
    # each one is an authored-file mistake the extraction used to make
    # impossible by construction; the fixed point must still refuse it
    ("critical_of on a key with no base",
     lambda d: d["keys"]["alpha_orphan_critical"].__setitem__("critical_of", "alpha_orphan"),
     "alpha_orphan_critical"),
    ("critical_of dropped where it derives",
     lambda d: d["keys"]["alpha_conn_critical"].pop("critical_of"),
     "alpha_conn_critical"),
    ("critical_of pointing at the wrong base",
     lambda d: d["keys"]["alpha_conn_critical"].__setitem__("critical_of", "beta_lag"),
     "alpha_conn_critical"),
    ("arming authored on a critical tier",
     lambda d: d["keys"]["alpha_conn_critical"].__setitem__("arming", "default"),
     "follows its base"),
    ("a key with no arming or portability",
     lambda d: [d["keys"]["beta_lag"].pop(f) for f in lib.ARMING_FIELDS
                if f in d["keys"]["beta_lag"]],
     "has no arming / portability"),
    ("a key with arming but no portability",
     lambda d: [d["keys"]["beta_lag"].pop(f) for f in
                ("portability", *lib.PORTABILITY_REASON_FIELDS)],
     "has no portability"),
    ("an unknown arming state",
     lambda d: d["keys"]["beta_lag"].__setitem__("arming", "later"),
     "is not one of"),
    ("YAML 1.1 reading an unquoted off as false",
     lambda d: d["keys"]["beta_lag"].__setitem__("arming", False),
     "is not one of"),
    ("an unknown portability",
     lambda d: d["keys"]["beta_lag"].__setitem__("portability", "maybe"),
     "is not one of"),
    ("a non-portable key without its Chinese reason",
     lambda d: d["keys"]["beta_lag"].pop("portability_reason_zh"),
     "needs a non-blank portability_reason_zh"),
    ("a blank reason",
     lambda d: d["keys"]["beta_lag"].__setitem__("portability_reason", "  "),
     "needs a non-blank portability_reason"),
    ("a reason with a trailing newline",
     lambda d: d["keys"]["beta_lag"].__setitem__("portability_reason", "x\n"),
     "one line"),
    ("a reason with an embedded newline",
     lambda d: d["keys"]["beta_lag"].__setitem__("portability_reason_zh", "a\nb"),
     "one line"),
    ("a reason on a portable key",
     lambda d: d["keys"]["alpha_conn"].__setitem__("portability_reason", "why"),
     "remove ['portability_reason']"),
    ("a shipped key that is not portable, with no exception",
     lambda d: d["keys"]["alpha_conn"].update(
         portability="site_specific", portability_reason="r",
         portability_reason_zh="r"),
     "a shipped value must be portable"),
    ("a default_exception on a portable key",
     lambda d: d["keys"]["alpha_conn"].__setitem__(
         "default_exception", {"tracking": 1}),
     "remove default_exception"),
    ("a default_exception on an operator key",
     lambda d: d["keys"]["beta_lag"].__setitem__(
         "default_exception", {"tracking": 1}),
     "only applies to a shipped key"),
    ("a default_exception without an issue number",
     lambda d: d["keys"]["alpha_conn"].update(
         portability="site_specific", portability_reason="r",
         portability_reason_zh="r", default_exception={"tracking": "soon"}),
     "default_exception.tracking must be an issue number"),
    ("a blocker on a shipped key",
     lambda d: d["keys"]["alpha_conn"].__setitem__("blocker", dict(_BLOCKER)),
     "a blocked key cannot ship"),
    ("a blocker with an unknown kind",
     lambda d: d["keys"]["beta_lag"].__setitem__(
         "blocker", {**_BLOCKER, "kind": "later"}),
     "blocker.kind"),
    ("a blocker with a bool issue number",
     lambda d: d["keys"]["beta_lag"].__setitem__(
         "blocker", {**_BLOCKER, "tracking": True}),
     "blocker.tracking must be an issue number"),
    ("an unmeasured blocker on a site_specific key",
     lambda d: d["keys"]["beta_lag"].update(
         portability="site_specific", portability_reason="r",
         portability_reason_zh="r",
         blocker={**_BLOCKER, "kind": "unmeasured"}),
     "cannot lift it"),
    ("a value_disputed blocker on a site_specific key",
     lambda d: d["keys"]["beta_lag"].update(
         portability="site_specific", portability_reason="r",
         portability_reason_zh="r",
         blocker={**_BLOCKER, "kind": "value_disputed"}),
     "cannot lift it"),
    ("a blocker missing its Chinese reason",
     lambda d: d["keys"]["beta_lag"].__setitem__(
         "blocker", {k: v for k, v in _BLOCKER.items() if k != "reason_zh"}),
     "blocker must be exactly"),
    ("key under a pack the registry does not list",
     lambda d: d["keys"]["beta_lag"].__setitem__("pack", "gamma"),
     "not a valid contract"),
    ("alias onto no key",
     lambda d: d["deprecated_aliases"].__setitem__("old_x", "ghost"),
     "no threshold"),
    ("alias whose old spelling is still live",
     lambda d: d["deprecated_aliases"].__setitem__("beta_lag", "alpha_conn"),
     "ACTIVE"),
    ("key with no metric_class",
     lambda d: d["keys"]["beta_lag"].pop("metric_class"),
     "unclassified"),
])
def test_an_authored_mistake_breaks_the_fixed_point(label, mutate, expect):
    doc = _fixed_point_doc()
    assert lib.fixed_point_problems(doc) == [], "baseline must hold"
    mutate(doc)
    problems = lib.fixed_point_problems(doc)
    assert problems, label
    assert any(expect in p for p in problems), (label, problems)


@pytest.mark.parametrize("label,mutate", [
    ("a key entry that is not a mapping",
     lambda d: d["keys"].__setitem__("beta_lag", "oops")),
    ("a pack that is null", lambda d: d["packs"].__setitem__("beta", None)),
])
def test_a_misshapen_entry_is_reported_not_raised(label, mutate):
    """Hand-authored: a shape error is a contract problem reported next to
    the schema errors, never an exception that crashes the gate."""
    doc = _fixed_point_doc()
    mutate(doc)
    problems = lib.fixed_point_problems(doc)
    assert any(p.startswith("not a valid contract") for p in problems), (label, problems)


def test_committed_registry_doc_refuses_a_broken_file(tmp_path):
    doc = _fixed_point_doc()
    for entry in doc["keys"].values():
        entry.pop("critical_of", None)  # derived on read, never in the file
    doc["keys"]["alpha_conn_critical"]["arming"] = "default"
    path = tmp_path / "registry.yaml"
    path.write_text(lib.yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    with pytest.raises(ValueError, match="alpha_conn_critical"):
        lib.committed_registry_doc(str(path))


def test_a_key_written_twice_is_refused_not_last_wins(tmp_path):
    # Hand-authored now: a duplicated mapping key must not silently keep the
    # second entry (the extraction's two-packs check never sees it).
    text = lib.yaml.safe_dump(_fixed_point_doc(), sort_keys=False)
    dup = text.replace("keys:\n", "keys:\n  beta_lag:\n    pack: alpha\n", 1)
    assert dup != text
    path = tmp_path / "registry.yaml"
    path.write_text(dup, encoding="utf-8")
    with pytest.raises(Exception, match="duplicate key"):
        lib.load_registry(str(path))


# ── the generated RULE_PACKS module ───────────────────────────────────────

def test_packaged_doc_is_the_registry_minus_what_rule_packs_does_not_carry():
    committed = lib.load_registry()
    packaged = lib.packaged_registry_doc()
    expected = {k: {f: v for f, v in e.items() if f not in lib.ARMING_FIELDS}
                for k, e in committed["keys"].items()}
    assert packaged["keys"] == expected
    assert packaged["packs"] == committed["packs"]
    assert "deprecated_aliases" not in packaged


def test_a_critical_classed_apart_from_its_base_is_refused():
    doc = _fixed_point_doc()
    doc["keys"]["alpha_conn_critical"]["metric_class"] = "latency"
    problems = lib.fixed_point_problems(doc)
    assert any("critical tier carries its base" in p for p in problems), problems


def test_committed_module_is_fresh():
    assert lib.check_rule_packs_module(lib.load_registry()) is None


def test_a_stale_module_is_caught(tmp_path):
    doc = lib.load_registry()
    path = tmp_path / "_rule_packs_generated.py"
    path.write_text(lib.render_rule_packs_module(doc), encoding="utf-8")
    assert lib.check_rule_packs_module(doc, str(path)) is None
    key = next(iter(doc["keys"]))
    doc["keys"][key]["value"] = doc["keys"][key]["value"] + 1
    assert "not what the registry generates" in lib.check_rule_packs_module(doc, str(path))


def test_module_projects_back_to_the_registry():
    """The generated module IS the projection: executing it and extracting
    again gives the committed registry."""
    doc = lib.load_registry()
    ns: dict = {}
    exec(compile(lib.render_rule_packs_module(doc), "<module>", "exec"), ns)
    assert ns["THRESHOLD_PACKS"] == lib.scaffold_packs(doc)
    # ... which is the projection plus display / default_on / rule_pack_file,
    # the three fields the extraction leaves out.
    assert {n: {f: v for f, v in p.items()
                if f not in ("display", "default_on", "rule_pack_file")}
            for n, p in ns["THRESHOLD_PACKS"].items()} == lib.project_rule_packs(doc)
    assert lib.build_registry_doc(ns["THRESHOLD_PACKS"])["packs"] == {
        n: {f: v for f, v in p.items()} for n, p in doc["packs"].items()}


def test_an_authored_critical_of_is_refused_on_read(tmp_path):
    doc = _fixed_point_doc()  # carries the derived critical_of
    path = tmp_path / "registry.yaml"
    path.write_text(lib.yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    with pytest.raises(ValueError, match="alpha_conn_critical.*derived"):
        lib.load_registry(str(path))
    for entry in doc["keys"].values():
        entry.pop("critical_of", None)
    path.write_text(lib.yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    keys = lib.load_registry(str(path))["keys"]
    assert keys["alpha_conn_critical"]["critical_of"] == "alpha_conn"
    assert "critical_of" not in keys["alpha_orphan_critical"]


def test_scaffold_packs_takes_the_human_face_from_the_catalog():
    catalog = {"packs": {"alpha": {"label": "Alpha DB", "exporter_short": "ax",
                                   "default_on": True}}}
    doc = {"packs": {"alpha": {"exporter": "alpha_exporter"}}, "keys": {}}
    assert lib.scaffold_packs(doc, catalog) == {"alpha": {
        "display": "Alpha DB (ax)", "exporter": "alpha_exporter", "default_on": True,
        "rule_pack_file": "rule-packs/rule-pack-alpha.yaml"}}
    with pytest.raises(ValueError, match="beta"):
        lib.scaffold_packs({"packs": {"beta": {"exporter": "b"}}, "keys": {}}, catalog)


# ── schema validation catches shape violations ────────────────────────────

def _valid_doc():
    return lib.build_registry_doc(SYNTH_PACKS)


def test_schema_rejects_a_tier_field():
    """#4195: the registry has no tier — a leftover `tier:` is an unknown field."""
    doc = _valid_doc()
    doc["keys"]["alpha_conn"]["tier"] = "defaults"
    assert any("tier" in e for e in lib.validate_registry(doc))


def test_schema_rejects_non_numeric_value():
    doc = _valid_doc()
    doc["keys"]["alpha_conn"]["value"] = "80"  # string, not number
    assert any("value" in e for e in lib.validate_registry(doc))


def test_schema_rejects_missing_required_field():
    doc = _valid_doc()
    del doc["keys"]["alpha_conn"]["unit"]
    assert any("unit" in e for e in lib.validate_registry(doc))


def test_schema_rejects_unknown_field():
    doc = _valid_doc()
    doc["keys"]["alpha_conn"]["surprise"] = 1
    assert lib.validate_registry(doc) != []


# ── semantic diff (both directions, per-field) ────────────────────────────

def test_diff_value_change_is_reported():
    committed = _valid_doc()
    committed["keys"]["alpha_conn"]["value"] = 99
    diffs = lib.diff_docs(committed, lib.build_registry_doc(SYNTH_PACKS))
    assert any("alpha_conn" in d and "value" in d for d in diffs)


def test_diff_missing_and_extra_key_are_reported():
    committed = _valid_doc()
    del committed["keys"]["beta_lag"]
    committed["keys"]["ghost_key"] = {
        "pack": "beta", "value": 1, "unit": "x", "desc": "y"}
    diffs = lib.diff_docs(committed, lib.build_registry_doc(SYNTH_PACKS))
    assert any("beta_lag" in d and "missing from registry" in d for d in diffs)
    assert any("ghost_key" in d and "not derived" in d for d in diffs)


def test_diff_pack_metadata_change_is_reported():
    committed = _valid_doc()
    committed["packs"]["beta"]["default_on"] = True
    diffs = lib.diff_docs(committed, lib.build_registry_doc(SYNTH_PACKS))
    assert any("beta" in d and "default_on" in d for d in diffs)


def test_diff_equal_docs_is_empty():
    assert lib.diff_docs(_valid_doc(), lib.build_registry_doc(SYNTH_PACKS)) == []


# ── query helpers ─────────────────────────────────────────────────────────

def test_query_helpers():
    doc = _valid_doc()
    assert lib.default_value(doc, "alpha_conn") == 80
    assert lib.default_value(doc, "nope") is None
    assert set(lib.keys_by_pack(doc)) == {"alpha", "beta"}


# ── arming / portability / blocker (D-A A1, #3773) ─────────────────────────

def test_synthetic_extraction_stays_pure():
    """Injected packs get NO enrichment unless the caller passes a table."""
    doc = lib.build_registry_doc(SYNTH_PACKS)
    assert all(f not in e for e in doc["keys"].values() for f in lib.ARMING_FIELDS)


def test_arming_injected_table():
    doc = lib.build_registry_doc(SYNTH_PACKS, arming=_armed("alpha_conn"))
    assert doc["keys"]["alpha_conn"]["arming"] == "default"
    assert doc["keys"]["beta_lag"]["arming"] == "operator"
    assert "arming" not in doc["keys"]["alpha_conn_critical"]


def test_arming_unknown_key_fails_loud():
    with pytest.raises(ValueError, match="not found in the packs"):
        lib.build_registry_doc(SYNTH_PACKS, arming={"ghost": {"arming": "default"}})


def test_arming_unknown_field_fails_loud():
    with pytest.raises(ValueError, match="only .* are arming fields"):
        lib.build_registry_doc(
            SYNTH_PACKS, arming={"alpha_conn": {"arming": "default", "why": "x"}})


def test_strict_arming_names_every_unarmed_key():
    with pytest.raises(ValueError) as exc:
        lib.build_registry_doc(SYNTH_PACKS, strict_arming=True)
    for key in ("alpha_conn", "beta_lag", "alpha_orphan_critical"):
        assert f"{key!r} has no arming / portability" in str(exc.value)
    # a <base>_critical is never asked for one
    assert "'alpha_conn_critical' has no" not in str(exc.value)


def test_a_blocked_key_is_not_a_validation_candidate():
    """Portable + operator is the A2 input only while nothing blocks it
    (#4195: no tier gates it any more)."""
    entry = {"arming": "operator", "portability": "portable"}
    assert lib.is_validation_candidate(entry)
    assert not lib.is_validation_candidate({**entry, "blocker": dict(_BLOCKER)})
    assert not lib.is_validation_candidate({**entry, "arming": "default"})
    assert not lib.is_validation_candidate({**entry, "portability": "site_specific"})
    assert not lib.is_validation_candidate({**entry, "critical_of": "x"})


def test_notes_say_why_and_render_nothing_for_a_clean_default():
    blocked = {"arming": "operator", "portability": "portable",
               "blocker": dict(_BLOCKER)}
    assert lib.arming_notes_zh(blocked) == ["未啟用（沒有資料源，#3770）：沒有資料源"]
    cand = {"arming": "operator", "portability": "portable"}
    assert lib.arming_notes_zh(cand) == [
        f"未啟用（{lib.CANDIDATE_LABEL_ZH}）：{lib.CANDIDATE_NOTE_ZH}"]
    # A registered basis that holds says so; one that does not hold says
    # nothing is registered yet (#3979 review). Neither promises shipping
    # once something passes: arming by default is its own decision (#3979).
    for note in (lib.CANDIDATE_NOTE_ZH, lib.CANDIDATE_BASED_NOTE_ZH):
        assert note.endswith("是否預設出貨另行決定")
        assert "通過後" not in note
    basis = {"basis": "consensus", "sources": [
        {"org": "A", "url": "https://a.example/x", "quote": "warn at 10", "value": 10},
        {"org": "B", "url": "https://b.example/y", "quote": "warn at 30", "value": 30}]}
    assert lib.arming_notes_zh({**cand, "value": 10, "validation": basis}) == [
        f"未啟用（{lib.CANDIDATE_LABEL_ZH}）：{lib.CANDIDATE_BASED_NOTE_ZH}"]
    assert lib.arming_notes_zh({**cand, "value": 5, "validation": basis}) == [
        f"未啟用（{lib.CANDIDATE_LABEL_ZH}）：{lib.CANDIDATE_NOTE_ZH}"]
    exc = {"arming": "default", "portability": "site_specific",
           "portability_reason_zh": "絕對值", "default_exception": {"tracking": 1320}}
    assert lib.arming_notes_zh(exc) == ["出貨例外（依部署而定，#1320）：絕對值"]
    assert lib.arming_notes_zh({"arming": "default", "portability": "portable"}) == []


def test_notes_are_total_over_malformed_fields():
    """The renderers run after validation fails; a malformed field renders
    nothing rather than raising and hiding the violation (CodeRabbit #3741)."""
    for bad in ({"arming": ["operator"], "portability": "portable"},
                {"arming": "operator", "portability": {"x": 1}},
                {"arming": "operator", "portability": "portable", "blocker": "x"},
                {"arming": "operator", "portability": "site_specific",
                 "portability_reason_zh": 3}):
        lib.arming_notes_zh(bad)


def test_real_registry_chart_default_set():
    """The chart set is the behavior-preserving 6-key pre-rewire set plus the
    owner-decided pg_connections / pg_replication_lag promotion (#1200 Q3=C /
    D4 folding, 2026-07-25). A1 / A1.5 changed the fields, not the set.
    #3778 then took mysql_threads_running out (arming: operator — a healthy
    value scales with the host's CPU count) and swapped the absolute
    mysql_connections for mysql_connection_usage_percent: 8 -> 7.
    D-A A2b then promoted the three `%` candidates that carry a validation
    (es_disk_usage_percent, es_heap_usage_percent,
    oracle_tablespace_used_percent): 7 -> 10. jvm_memory stayed operator with
    a blocker (aggregation_bug, #3928 — the rule divided per heap pool, its
    sources measure the whole heap); #3928 fixed the rule and lifted the
    blocker, the key is a candidate again and still operator-supplied.
    #3929 then made the RabbitMQ memory rule
    divide per node, moved rabbitmq_node_mem_percent from 80 to the 90 its
    source uses, and promoted it: 10 -> 11."""
    doc = lib.build_registry_doc()
    tagged = {k for k, e in doc["keys"].items() if lib.is_chart_armed(e)}
    # Pin the DECISION, not just the mechanism: the owner-approved pg
    # promotion (#1232) must not silently vanish via an edit that keeps the
    # count intact (CodeRabbit review of #1232).
    assert {"pg_connections", "pg_replication_lag"} <= tagged
    assert "mysql_connection_usage_percent" in tagged
    assert "mysql_threads_running" not in tagged
    assert {"es_disk_usage_percent", "es_heap_usage_percent",
            "oracle_tablespace_used_percent"} <= tagged
    assert "rabbitmq_node_mem_percent" in tagged
    # #1320: the PROCESSES share rests on awesome-prometheus-alerts' 85 (11 -> 12);
    # the PGA share has no source and stays operator.
    assert "oracle_process_usage_percent" in tagged
    assert "oracle_pga_usage_percent" not in tagged
    assert "jvm_memory" not in tagged
    # #1320: the two DB2 % keys rest on the default warning thresholds of Db2's
    # own health indicators, db.log_util 75 and ts.ts_util 80 (12 -> 14).
    assert {"db2_log_usage_percent", "db2_tablespace_used_percent"} <= tagged
    # #4093: the storage paths' file system, between Db2's own file-system
    # indicator (75) and Zabbix's Linux template (80) (14 -> 15).
    assert "db2_storage_path_used_percent" in tagged
    # #4719: Kafka URP (`> 0`, five organisations) and MongoDB replication lag
    # (10 s, inside the 10-240 s consensus) ship by default; jvm_gc_time_percent
    # stays operator (15 -> 17).
    assert {"kafka_under_replicated_partitions", "mongodb_replication_lag"} <= tagged
    assert "jvm_gc_time_percent" not in tagged
    assert len(tagged) == 17


def test_every_real_key_states_its_arming():
    """Every non-critical key states arming and portability; no
    `<base>_critical` states anything (it follows its base)."""
    doc = lib.build_registry_doc()
    for key, entry in doc["keys"].items():
        if entry.get("critical_of"):
            assert not any(f in entry for f in lib.ARMING_FIELDS), key
        else:
            assert entry.get("arming") in lib.ARMING_STATES, key
            assert entry.get("portability") in lib.PORTABILITY_STATES, key
    assert lib.arming_problems(doc["keys"], strict=True) == []


def test_real_shipped_non_portable_keys_are_the_recorded_exceptions():
    """The owner kept shipping the two absolute MariaDB values (#3773) under
    a recorded exception; #3778 resolved both (the count became a share of
    max_connections, threads_running stopped shipping a value), so no shipped
    key needs an exception any more."""
    doc = lib.build_registry_doc()
    exceptions = {k: e["default_exception"]["tracking"]
                  for k, e in doc["keys"].items() if "default_exception" in e}
    assert exceptions == {}


def test_real_validation_candidates_are_derived():
    """The A2 input set is derived: portable, operator-supplied, unblocked.
    Pinned so a reclassification shows up as a deliberate test edit (#4195
    dropped the tier condition; it admitted no new key). jvm_gc_time_percent
    (#4116) and mongodb_replication_lag (#3979: Zabbix 10s,
    awesome-prometheus-alerts 30s, MongoDB Atlas 240s) have their consensus
    registered. kafka_under_replicated_partitions joined on 2026-12-12: five
    organisations alert on `> 0`; its blocker had waited on how long a real
    deployment keeps a broker down, which differs per deployment and so could
    never be lifted (#3979). Being a candidate does not arm a key: shipping
    one by default is a separate decision: #4719 shipped Kafka URP and MongoDB
    replication lag and kept jvm_gc_time_percent operator (none of the
    monitoring products checked alerts on GC time by default). jvm_memory
    rejoined on 2026-12-13: #3976 lifted its aggregation_bug blocker."""
    doc = lib.build_registry_doc()
    assert lib.validation_candidates(doc) == frozenset(
        {"jvm_gc_time_percent", "jvm_memory"})


def test_the_old_jvm_gc_key_is_retired_not_aliased():
    """#4116: jvm_gc_pause was the SUM over the tenant's JVMs in s/s; its
    successor is the busiest JVM in percent. An alias would hand the old
    number to the new unit, so the old key (and, derived, its critical tier)
    is retired: every layer that still writes it gets an error naming the
    replacement."""
    raw = lib.load_registry()
    assert raw["retired_keys"]["jvm_gc_pause"]["replaced_by"] == "jvm_gc_time_percent"
    assert raw["retired_keys"]["jvm_gc_pause"]["tracking"] == 4116
    old = {"jvm_gc_pause", "jvm_gc_pause_critical"}
    assert not old & set(raw["keys"])
    aliases = raw.get("deprecated_aliases") or {}
    assert not old & (set(aliases) | set(aliases.values()))
    assert raw["keys"]["jvm_gc_time_percent_critical"]["critical_of"] == "jvm_gc_time_percent"


def test_former_candidates_point_at_their_tracking_issue():
    """Each former candidate carries the blocker the owner decided on, so
    removing one returns the key to the candidate set silently only if the
    pin above is also edited — and this one names which issue lifts it."""
    doc = lib.build_registry_doc()
    keys = doc["keys"]
    got = {k: (keys[k]["blocker"]["kind"], keys[k]["blocker"]["tracking"])
           for k in ("redis_replication_lag",)}
    assert got == {"redis_replication_lag": ("unmeasured", 4707)}


def test_jvm_memory_is_a_candidate_again_and_still_operator_supplied():
    """#3976 replaced the summed-pool reading with a per-pool one, which
    reaches 95 before OutOfMemoryError on Parallel GC and OpenJ9 balanced.
    That lifted the aggregation_bug blocker; the owner kept the key
    operator-supplied (2026-12-13), so it is a validation candidate again
    (pinned in test_real_validation_candidates_are_derived), as it was after
    #3928."""
    doc = lib.build_registry_doc()
    entry = doc["keys"]["jvm_memory"]
    assert "blocker" not in entry
    assert entry["arming"] == "operator"


# #3783: the declared danielqsj/kafka_exporter exports neither metric (one is a
# JMX name that varies with the user's jmx_exporter config), so the two alerts
# and their three keys were removed outright — no alias, no shim.
_KAFKA_REMOVED_KEYS = {"kafka_active_controllers", "kafka_request_rate",
                       "kafka_request_rate_critical"}
_KAFKA_UNEXPORTED_METRICS = ("kafka_controller_active_controller_count",
                             "kafka_server_brokertopicmetrics_messagesin_total")


def test_real_kafka_unwired_keys_are_removed_not_blocked():
    doc = lib.build_registry_doc()
    keys = doc["keys"]
    assert _KAFKA_REMOVED_KEYS.isdisjoint(keys)
    assert not any(e.get("critical_of") in _KAFKA_REMOVED_KEYS for e in keys.values())
    # #3783 removed the unwired keys instead of blocking them; a kafka key
    # blocked for another reason (#3979: unmeasured) is not that.
    assert {k for k, e in keys.items()
            if e.get("blocker", {}).get("kind") == "unwired"
            and k.startswith("kafka_")} == set()


def test_real_kafka_pack_reads_no_unexported_metric():
    """Comments may name the metrics; no rule expr may read them (#3783)."""
    import yaml

    pack = yaml.safe_load(
        (REPO_ROOT / "rule-packs" / "rule-pack-kafka.yaml").read_text(encoding="utf-8"))
    rules = [r for g in pack["groups"] for r in g["rules"]]
    exprs = "\n".join(r["expr"] for r in rules)
    for metric in _KAFKA_UNEXPORTED_METRICS:
        assert metric not in exprs, metric
    names = {r.get("alert") or r.get("record") for r in rules}
    assert not names & {"KafkaNoActiveController", "KafkaHighRequestRate",
                        "KafkaHighRequestRateCritical"}
    for key in _KAFKA_REMOVED_KEYS - {"kafka_request_rate_critical"}:
        assert f"tenant:alert_threshold:{key}" not in names, key


# ── generated surfaces: render / splice / freshness ───────────────────────

def _synth_doc_with_chart():
    return lib.build_registry_doc(SYNTH_PACKS, arming=_armed("alpha_conn"))


def test_render_pack_header_thresholds_then_critical_section():
    """#3924: two sections keyed off `arming` / `critical_of`, not `tier` — the
    pack's thresholds (`[chart-default]` where the platform ships the value),
    then its `<base>_critical` keys under one sentence true for all of them; no
    topology warning (chart / dev template) is left."""
    doc = _synth_doc_with_chart()
    text = "\n".join(lib.render_pack_header_lines(doc, "alpha"))
    assert "#   alpha_conn: 80" in text and "[chart-default]" in text
    head, crit = text.split("<base>_critical（critical 層", 1)
    assert "alpha_conn_critical" in crit and "alpha_conn_critical" not in head
    for gone in ("optional_overrides", "dev conf.d", "Helm chart 不出貨", "⛔ 啟用前提"):
        assert gone not in text, gone
    beta = "\n".join(lib.render_pack_header_lines(doc, "beta"))
    if not any(e.get("critical_of") for e in lib.keys_by_pack(doc)["beta"].values()):
        assert "<base>_critical" not in beta


# ── optional_overrides: warning is chosen PER KEY (#1310) ─────────────────
# PR-C (#1314) made the single legacy warning ("永久無法啟用") false for FLAT
# keys. A two-way split then replaced it — and was ALSO false, for the other
# direction: it told postgresql / mariadb readers their `_critical` keys emit
# nothing, when `resolveCriticalRows` only needs `defaults[base]` and those
# bases are shipped chart defaults. So the split is THREE-way and each heading
# is derived from what the resolver actually requires.
#
# ⛔ The three marks are mutually non-substring on purpose: two of the three
# headings share the phrase "不在出貨清單裡", and a substring probe would have
# reported the wrong section as "found" — the exact shape that lets a drift
# hide (the same reason `- alert:` name matching had to become exact).


def _synth_optional_packs():
    packs = copy.deepcopy(SYNTH_PACKS)
    # flat keys without a platform value (the oracle / db2 / clickhouse shape)
    packs["gamma"] = {
        "display": "Gamma Store",
        "exporter": "gamma_exporter",
        "default_on": False,
        "rule_pack_file": "rule-packs/rule-pack-gamma.yaml",
        "thresholds": {
            "gamma_base": {"value": 1, "unit": "count", "desc": "base",
                           "metric_class": "saturation"},
            "gamma_queue": {"value": 50, "unit": "count", "desc": "queue size",
                            "metric_class": "saturation"},
            # base is itself optional-tier (#3778's mysql_threads_running
            # shape) -> no generator writes it under defaults:
            "gamma_queue_critical": {"value": 80, "unit": "count",
                                     "desc": "queue size critical"},
        },
    }
    # MIXED: flat AND _critical in the same pack — no such pack exists in the
    # registry today, which is exactly why the generator must be pinned on it.
    packs["delta"] = {
        "display": "Delta Cache",
        "exporter": "delta_exporter",
        "default_on": False,
        "rule_pack_file": "rule-packs/rule-pack-delta.yaml",
        "thresholds": {
            "delta_conn": {"value": 10, "unit": "count", "desc": "conn",
                           "metric_class": "saturation"},
            "delta_lag": {"value": 7, "unit": "seconds", "desc": "lag",
                          "metric_class": "replication"},
            # base IS a chart default below -> settable by a tenant TODAY
            "delta_conn_critical": {"value": 20, "unit": "count",
                                    "desc": "conn critical"},
            # base is NOT a chart default -> genuinely dormant
            "delta_qsize_critical": {"value": 99, "unit": "count",
                                     "desc": "qsize critical"},
        },
    }
    packs["delta"]["thresholds"]["delta_qsize"] = {
        "value": 40, "unit": "count", "desc": "qsize", "metric_class": "saturation"}
    return packs


def test_pack_header_says_why_a_key_is_not_armed():
    """A non-default key's header line carries its state and Chinese reason;
    a chart default and a `<base>_critical` carry none."""
    doc = _synth_doc_with_chart()
    text = "\n".join(lib.render_pack_header_lines(doc, "beta"))
    assert "未啟用（依部署而定）：beta_lag 依部署而定" in text
    alpha = "\n".join(lib.render_pack_header_lines(doc, "alpha"))
    assert "alpha_conn: 80   [chart-default]" in alpha
    assert "未啟用" in alpha  # alpha_orphan_critical has no base: it states its own
    crit_block = alpha.split("alpha_conn_critical", 1)[1].split("alpha_orphan", 1)[0]
    assert "未啟用" not in crit_block


def test_shipped_optional_predicate_excludes_critical_and_dimensional():
    """#1311: a `<base>_critical` in the list would be pure decoration —
    resolveDeclaredRows skips the suffix and resolveCriticalRows needs
    defaults[base]. Dimensional tokens are excluded for the same reason
    scaffold_tenant excludes them."""
    assert lib.is_flat_key("oracle_pga_usage_percent")
    assert not lib.is_flat_key("pg_connections_critical")
    assert not lib.is_flat_key('oracle_tablespace{name="X"}')


# ── the header CLAIM vs the resolver's real entry condition (#1310 FIX-2) ──

_RESOLVE_GO = (REPO_ROOT / "components" / "threshold-exporter" / "app" / "pkg" /
               "config" / "resolve.go")


def _resolve_critical_rows_body() -> str:
    """The Go source of `resolveCriticalRows`, or a NAMED failure.

    `str.index` here raised a bare `ValueError: substring not found` when the
    function was renamed or moved — which says nothing about which string was
    missing or why anyone cares, while the caller's docstring promises it
    "fails FIRST, naming the reason". Same for the terminator: if
    `resolveCriticalRows` ever becomes the last function in the file there is
    no following `\\nfunc `, and the body simply runs to EOF.
    """
    src = _RESOLVE_GO.read_text(encoding="utf-8")
    sig = "func (c *ThresholdConfig) resolveCriticalRows("
    start = src.find(sig)
    assert start != -1, (
        f"{_RESOLVE_GO} no longer defines {sig!r}. Every three-way pack-header "
        "claim below is derived from that function's entry condition, so a "
        "rename/removal must be repaired here (repoint this reader) before "
        "those claims mean anything")
    # The body ends at the function's closing brace (a `}` in column 0), not
    # at the next `func`: the next function's doc comment is not this body.
    end = src.find("\n}\n", start + 1)
    if end == -1:  # unterminated: run to EOF
        end = len(src)
    return src[start:end]


def test_critical_tier_entry_condition_is_still_defaults_of_the_base():
    """The premise every `_critical` header claim rests on, read from the Go
    source rather than assumed. If `resolveCriticalRows` ever stops keying off
    `defaults[base]`, the three-way split below is measuring the wrong thing and
    this fails FIRST, naming the reason."""
    body = _resolve_critical_rows_body()
    src = _RESOLVE_GO.read_text(encoding="utf-8")

    def helper(sig):
        h_start = src.find(sig)
        assert h_start != -1, (
            f"{_RESOLVE_GO} no longer defines {sig!r}, which "
            "resolveCriticalRows uses for its entry test; repoint this reader")
        h_end = src.find("\nfunc ", h_start + 1)
        return src[h_start:h_end if h_end != -1 else len(src)]

    # #3046: the entry test lives in criticalRowRead, shared with da-guard's
    # "switched off with its base" reading; #2518: the base derivation in
    # criticalRowBase, shared with the build's root-null check.
    assert "baseKey, read := criticalRowRead(key, defaults)" in body
    assert "if !read {" in body
    read = helper("func criticalRowRead(key string, defaults map[string]float64) (base string, ok bool) {")
    assert "criticalRowBase(key)" in read and "_, valued := defaults[base]" in read
    # …and neither consults the declared list, which is why `_critical` keys
    # are deliberately off it (#1311). Code lines only: the helper's slice
    # runs into the next function's doc comment.
    code = "\n".join(ln for ln in (body + read).splitlines() if not ln.strip().startswith("//"))
    assert "OptionalOverrides" not in code and "declared" not in code.lower()
    base = helper("func criticalRowBase(key string) (string, bool) {")
    assert 'return strings.TrimSuffix(key, "_critical"), true' in base


def test_splice_check_roundtrip_and_staleness():
    doc = _synth_doc_with_chart()
    spec = {
        "id": "unit-test",
        "path": "unit-test.yaml",
        "indent": "  ",
        "body": lib.render_dimensions_lines(doc, 2) or ["  some_key: [label]"],
    }
    spec["block"] = lib.render_block(spec["id"], spec["body"], spec["indent"])
    text = "\n".join([
        "defaults:",
        lib.begin_marker("unit-test", "  "),
        "  stale_content: 1",
        lib.end_marker("unit-test", "  "),
        "rest: true",
    ])
    assert lib.check_surface(text, spec) is not None  # stale
    fresh = lib.splice_surface(text, spec)
    assert lib.check_surface(fresh, spec) is None
    # idempotent
    assert lib.splice_surface(fresh, spec) == fresh
    # hand-written lines outside the block survive
    assert fresh.startswith("defaults:") and fresh.endswith("rest: true")


def test_missing_markers_is_reported_not_silent():
    doc = _synth_doc_with_chart()
    spec = lib.surface_specs(doc)[0]
    assert "markers" in (lib.check_surface("no markers here", spec) or "")
    with pytest.raises(ValueError, match="markers"):
        lib.splice_surface("no markers here", spec)


def test_surface_specs_cover_dev_seed_and_threshold_packs():
    doc = lib.build_registry_doc()
    specs = lib.surface_specs(doc)
    ids = [s["id"] for s in specs]
    # #3924: no surface carries a threshold key's value or name — only the
    # `dimensions:` blocks (#3475), one per conf.d carrier (the chart renders
    # no conf.d since ADR-042), then the platform pack's digest (#3831), then
    # one header per threshold pack.
    assert ids[:2] == ["dev-dimensions", "try-local-dimensions"]
    assert ids[2] == "platform-builtin-digest"
    assert "pack-mariadb" in ids and "pack-kubernetes" in ids
    assert len(ids) == 2 + 1 + 13  # 13 threshold packs, non-threshold packs none
    for gone in ("helm-dimensions", "helm-defaults", "helm-unarmed", "helm-optional",
                 "dev-example-defaults",
                 "dev-optional", "try-local-optional"):
        assert gone not in ids, gone
    assert len({s["path"] for s in specs[:3]}) == 3


# ── header-prose key membership (F6) ──────────────────────────────────────

HEADER = """# ============================================================
# Rule Pack: demo
#
# 手寫 prose：
#   alpha_conn: 80
#   alpha_conn_critical: "120"
#   totally_bogus_key: 1
#   "alpha_dim_metric{label=\\"x\\"}": "5"
# recording 名 tenant:alert_threshold:alpha_conn 不算 key claim
# >>> GENERATED:threshold-registry:pack-demo — generated block, DO NOT EDIT（改 scaffold_tenant.RULE_PACKS 後跑 check_threshold_registry.py --regen）
#   generated_only_key: 9
# <<< GENERATED:threshold-registry:pack-demo
# ============================================================
groups:
  - name: below-header
    rules: []
#   after_groups_token: 1
"""


def test_prose_key_tokens_extraction_rules():
    tokens = {t for _, t in lib.prose_key_tokens(HEADER)}
    assert "alpha_conn" in tokens
    assert "alpha_conn_critical" in tokens
    assert "totally_bogus_key" in tokens
    # dimensional tokens are exempt
    assert "alpha_dim_metric" not in tokens
    # generated block is not prose
    assert "generated_only_key" not in tokens
    # scan stops at the first non-comment line
    assert "after_groups_token" not in tokens
    # recording-rule segments are not key claims
    assert "alert_threshold" not in tokens


def test_membership_universe_composition():
    doc = _valid_doc()
    uni = lib.membership_universe(doc, extra_allowed={"pending_key"})
    assert "alpha_conn" in uni
    assert "alpha_conn_critical" in uni          # explicit registry entry
    assert "beta_lag_critical" in uni            # derived _critical opt-in
    assert "pending_key" in uni and "pending_key_critical" in uni
    assert "state_filters" in uni                # structural prose token
    assert "totally_bogus_key" not in uni


# ── the TENANT-FACING doc's two-group claim (#1310, #4163) ──────────────
#
# `docs/getting-started/for-tenants.md` (+ `.en.md`) tells a CUSTOMER which
# keys need nothing from the platform before they set them, with hard numbers.
# Since #4163 every key the platform ships no value for is in the readers'
# built-in layer (valued off) and every `<base>_critical` is served on its
# own, so there are two groups and both are settable today: the keys with no
# platform value (`arming: operator`, the off table the readers are generated
# from) and the `_critical` keys. The counts are a HAND COPY of the registry;
# they are derived here from the same predicates that generate the readers'
# tables, so the page cannot drift from what the exporter serves.

_TENANT_DOC_RELS = (
    "docs/getting-started/for-tenants.md",
    "docs/getting-started/for-tenants.en.md",
)
_TENANT_DOCS = tuple(REPO_ROOT / rel for rel in _TENANT_DOC_RELS)

_DOC_CRITICAL_NAME_RE = re.compile(r"`([a-z][a-z0-9_]*_critical)`")
# "（目前 35 個）" / "(35 today)" — the ZH SSOT and the EN mirror
_DOC_COUNT_RE = re.compile(r"目前\s*(\d+)\s*個|\((\d+) today")


def _doc_group_bullets(path: Path) -> list[str]:
    """The two `- **…**` bullets after the paragraph that says the platform's
    values are built into the readers. Fails loud rather than returning a short list:
    an empty parse would make every assertion below vacuous."""
    lines = path.read_text(encoding="utf-8").splitlines()
    # #4477: anchored on the readers' built-in layer (the chart values it
    # used to name are gone); one phrase per language.
    anchors = [i for i, ln in enumerate(lines)
               if "由讀取端內建（" in ln or "built into the readers (" in ln]
    assert len(anchors) == 1, (
        f"{path.name}: expected exactly one paragraph saying the values are "
        f"built into the readers to anchor the group bullets, found "
        f"{len(anchors)} at lines {[i + 1 for i in anchors]} — repoint the "
        "anchor, do not delete the check")
    bullets: list[str] = []
    for ln in lines[anchors[0] + 1:]:
        if ln.startswith("- "):
            bullets.append(ln)
        elif bullets:
            break  # first non-bullet line after the block closes it
    assert len(bullets) == 2, (
        f"{path.name}: expected 2 group bullets after the anchor, parsed "
        f"{len(bullets)}. If the doc genuinely describes another number of "
        "groups, update the derivation below too — do not loosen this")
    return bullets


@pytest.mark.parametrize("path", _TENANT_DOCS, ids=lambda p: p.name)
def test_tenant_doc_two_group_claim_matches_the_registry(path):
    """The customer-facing counts in both languages: the keys the platform
    ships no value for (the readers' off table, #4163) and the `_critical`
    keys; neither bullet spells out key names (an unchecked list)."""
    doc = lib.build_registry_doc()
    no_value = set(lib.unset_notice_keys(doc))
    critical = {k for k, e in doc["keys"].items() if e.get("critical_of")}
    assert no_value and critical, "the registry parsed as empty"
    bullets = _doc_group_bullets(path)
    counts = []
    for idx, bullet in enumerate(bullets):
        match = _DOC_COUNT_RE.search(bullet)
        assert match, f"{path.name}: group bullet {idx + 1} states no count: {bullet[:120]!r}"
        counts.append(int(match.group(1) or match.group(2)))
        stray = _DOC_CRITICAL_NAME_RE.findall(bullet)
        assert not stray, (f"{path.name}: group bullet {idx + 1} spells out {stray} — "
                           "pin that list here too, do not ship an unchecked key list")
    assert counts == [len(no_value), len(critical)], (
        f"{path.name}: the doc claims {counts} keys in (no platform value / "
        f"_critical), the registry derives {[len(no_value), len(critical)]}. "
        "The registry is the SSOT — fix the doc, in BOTH languages")

# The `textwrap` entry points that can emit a wrapped line. ⛔ Enumerating THESE
# is legitimate where enumerating spellings was not: the list has an authority
# outside this repo — it is `textwrap`'s public API — and the other two members
# of that API (`dedent`, `indent`) cannot split anything, so admitting them
# would only produce false reports.
_TEXTWRAP_WRAPPING_API = ("wrap", "fill", "shorten", "TextWrapper")


def _textwrap_wrapping_calls(tree) -> list[int]:
    """Line of every call reaching a `textwrap` wrapping entry point, ANY spelling.

    ⛔ IT MATCHES SHAPES; IT DOES NOT RESOLVE ANYTHING, and every previous
    wording of this docstring overstated that. Four rounds of blind review each
    added the spelling it had just walked through — the literal `textwrap.wrap`,
    then `from textwrap import wrap`, then `import textwrap as tw`, then the
    stdlib's own `TextWrapper(...).wrap(...)` — and the wording after each round
    claimed a little more completeness than the round before. The last one
    claimed there was no fifth spelling. There is.

    ⚠️ MEASURED ESCAPES — all six get past THIS guard, each run with both
    keyword arguments removed as well:
      * binding the module to another name (`X = textwrap`, then `X.wrap(...)`)
      * `getattr(textwrap, "wrap")(...)`
      * `from textwrap import *`
      * subclassing `TextWrapper` and calling `.wrap()` on the subclass
      * `functools.partial(textwrap.wrap, ...)`
      * `importlib.import_module("textwrap")`
    They are latent — nothing in this module is written any of those ways — and
    they are listed rather than chased because closing them needs real binding
    analysis, which a test module is the wrong place for. ⇒ Treat this as a
    tripwire for the ordinary spellings, NOT as an invariant.

    ⚠️ ONE SECOND LINE OF DEFENCE, and it covers exactly one call site. Planting
    an escape at each of the six in turn, `check_threshold_registry --ci` stays
    green for five of them and goes RED for `render_chart_defaults_lines` —
    that renderer is the one whose bodies carry a token the escape actually
    splits today, so a changed wrap surfaces there as a stale generated block.
    ⛔ Do NOT read the other five greens as "nothing is watching them"; an
    earlier wording of this paragraph said exactly that and it was measured
    false. Perturbing each call site's width in turn and re-running `--regen`,
    `_entry_lines` rewrites 6 golden-compared blocks and `_counterexample_lines`
    rewrites 5 — including the same two files this paragraph used to hand to
    `render_chart_defaults_lines` alone. Those two sites are green because
    their bodies happen to wrap identically, NOT because a golden comparison
    cannot see them. The three that genuinely reach no golden surface, at 0
    each, are `defaults_counterexample_head`, `_append_wrapped_comment`
    and `stub_counterexample_lines` — and the middle one is the very call site
    whose docstring claims a byte-for-byte revert, so that claim has no golden
    witness behind it either.
    """
    import ast

    module_names = {"textwrap"}
    from_names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            module_names |= {a.asname or a.name
                             for a in node.names if a.name == "textwrap"}
        elif isinstance(node, ast.ImportFrom) and node.module == "textwrap":
            for alias in node.names:
                from_names[alias.asname or alias.name] = alias.name

    def reaches(func) -> bool:
        if isinstance(func, ast.Attribute):
            if isinstance(func.value, ast.Name):
                return (func.value.id in module_names
                        and func.attr in _TEXTWRAP_WRAPPING_API)
            # `TextWrapper(...).wrap(...)` — the receiver is itself a call.
            if isinstance(func.value, ast.Call):
                return reaches(func.value.func)
            return False
        if isinstance(func, ast.Name):
            return from_names.get(func.id) in _TEXTWRAP_WRAPPING_API
        return False

    return [node.lineno for node in ast.walk(tree)
            if isinstance(node, ast.Call) and reaches(node.func)]


def test_no_call_site_wraps_a_comment_on_its_own() -> None:
    """⛔ `_wrap_comment` must stay the ONLY place that calls `textwrap`.

    The two flags it passes are not style: `textwrap` breaks on hyphens AND
    breaks long words by default, so either can cut an identifier or a path in
    half across the two comment lines this module emits — and a reference split
    that way is invisible to `git grep` (#1373 shipped exactly that).

    ⛔ This is a SET assertion, not a spot check, because the defect it guards
    is precisely "one call site did not get the fix". Before #1453 there were
    six call sites: three passed `break_on_hyphens=False`, three did not, and
    NONE passed `break_long_words=False`. Fixing the cited site would have left
    five. Measured at the time: two shipped artifacts carried live hyphen
    splits (`opt-in` and `lag-template` cut in half) — one of them a
    customer-facing `_defaults.yaml`.
    """
    import ast

    tree = parse_py(_SCRIPT)
    raw = _textwrap_wrapping_calls(tree)
    inside = [
        node.lineno
        for fn in ast.walk(tree)
        if isinstance(fn, ast.FunctionDef) and fn.name == "_wrap_comment"
        for node in ast.walk(fn)
        if isinstance(node, ast.Call)
    ]

    assert raw and set(raw) <= set(inside), (
        "every textwrap call in this module must sit inside `_wrap_comment`; "
        f"raw calls at lines {raw}, `_wrap_comment` spans {inside}. ⛔ Route the "
        "new call through the helper — do not copy the two keyword arguments, "
        "which is how three of the six original sites ended up with half the "
        "rule and three with none of it.")


def test_wrap_comment_never_splits_a_token() -> None:
    """⛔ The two keyword arguments themselves, asked as behaviour not spelling.

    `test_no_call_site_wraps_a_comment_on_its_own` proves the DECISION lives in
    one place. It does not prove the decision is still the right one: measured,
    deleting `break_on_hyphens=False` AND `break_long_words=False` together left
    that test — and the whole module — green, BEFORE THIS TEST EXISTED. (Today
    the same edit reds this test, which is the point of it; the sentence
    describes the state it was added to fix.) The centralisation was guarded and
    the thing centralised was not.

    ⚠️ WHAT EACH HALF IS ACTUALLY WORTH, because the first version of this
    docstring claimed both were unpinned and that was wrong. Deleting the hyphen
    flag alone reds `tests/lint/test_check_threshold_registry.py::test_real_repo_is_green`,
    which compares the regenerated artifact — so that half already had a witness,
    just an indirect one in another module. Deleting the long-word flag alone
    reds nothing but this test. The net new coverage here is the long-word half;
    the hyphen case is kept as a direct, local witness for a rule whose only
    other guard is a golden comparison three modules away.

    ⛔ THE WIDTH IS LOAD-BEARING AND WAS WRONG. At 24 the hyphen assertion is
    TAUTOLOGICAL — measured, `textwrap` produces byte-identical output with and
    without the flag at that width, so the case passed for a reason unrelated to
    what it claims to test. Only at 20 or below does the mutant split the token
    while the shipped helper does not. Do not raise it.
    """
    hyphenated = "see negative-db2.yaml for the counterexample and then stop"
    segments = lib._wrap_comment(hyphenated, 20)
    assert len(segments) > 1, "width too generous to exercise wrapping at all"
    assert any("negative-db2.yaml" in seg for seg in segments), (
        "`negative-db2.yaml` came back split across segments: "
        f"{segments}. ⛔ A reference broken that way is invisible to `git grep`, "
        "which is the accident this helper exists to prevent.")

    long_name = "test_the_index_listing_is_a_real_seam_on_both_derivations"
    segments = lib._wrap_comment(f"pinned by {long_name} today", 24)
    assert any(long_name in seg for seg in segments), (
        f"a token longer than the width came back split: {segments}. ⛔ The "
        "default breaks long words; that is the half none of the six original "
        "call sites had.")


# ── D-A A2a: validation (what a shipped value rests on) ─────────────────────

def _entry(value=80, unit="%", **validation):
    return {"arming": "default", "portability": "portable",
            "value": value, "unit": unit, "validation": validation or _vendor(value)}


def _src(org, value, **extra):
    return {"org": org, "url": f"https://example.com/{org}.yaml",
            "quote": f"expr: metric > {value}", "value": value, **extra}


def _problems(entry):
    return lib.arming_problems({"k": entry}, strict=True)


def test_a_shipped_key_states_what_its_value_rests_on():
    assert _problems(_entry()) == []
    bare = _entry()
    del bare["validation"]
    assert any("has no validation" in p for p in _problems(bare))


def test_an_operator_key_may_carry_validation_and_is_held_to_it():
    """升級前可以先登記依據；登記了就照同一套規則檢查。"""
    op = {**_entry(), "arming": "operator"}
    assert _problems(op) == []
    op["validation"]["sources"][0].update(value=81, quote="expr: metric > 81")
    assert any("vendor source uses 81" in p for p in _problems(op))
    plain = {"arming": "operator", "portability": "portable", "value": 80}
    assert _problems(plain) == []


def test_a_vendor_basis_is_the_vendors_own_value():
    """`vendor`：恰好一個來源，值等於 registry 的值——值改了、依據沒跟著改就轉紅。"""
    assert any("ships 85 but its vendor source uses 80" in p
               for p in _problems(_entry(85, basis="vendor", sources=[_src("a", 80)])))
    assert any("takes exactly one source" in p for p in _problems(
        _entry(80, basis="vendor", sources=[_src("a", 80), _src("b", 80)])))


def test_a_consensus_brackets_the_value_with_different_organisations():
    """`consensus`：至少兩個來源、組織與網址都不重複、registry 的值落在來源值的範圍內。"""
    ok = _entry(85, basis="consensus", sources=[_src("a", 80), _src("b", 90)])
    assert _problems(ok) == []
    edge = _entry(80, basis="consensus", sources=[_src("a", 80), _src("b", 80)])
    assert _problems(edge) == []
    assert any("needs two or more sources" in p for p in _problems(
        _entry(80, basis="consensus", sources=[_src("a", 80)])))
    assert any("outside what its consensus sources use (80–90)" in p for p in _problems(
        _entry(95, basis="consensus", sources=[_src("a", 80), _src("b", 90)])))
    assert any("outside what its consensus sources use" in p for p in _problems(
        _entry(70, basis="consensus", sources=[_src("a", 80), _src("b", 90)])))
    same_org = [_src("a", 80), {**_src("A", 90), "url": "https://example.com/other.yaml"}]
    assert any("repeat org" in p for p in _problems(_entry(85, basis="consensus", sources=same_org)))
    same_url = [_src("a", 80), {**_src("b", 90), "url": "https://example.com/a.yaml"}]
    assert any("repeat url" in p for p in _problems(_entry(85, basis="consensus", sources=same_url)))


@pytest.mark.parametrize("validation,needle", [
    ({"basis": "vendor"}, "must be exactly"),
    ({"basis": "vendor", "sources": [], "note": "x"}, "must be exactly"),
    ({"basis": "corpus", "sources": [_src("a", 80)]}, "is not one of"),
    ({"basis": "vendor", "sources": []}, "non-empty list"),
    ({"basis": "vendor", "sources": [{"org": "a", "url": "https://example.com/a", "value": 80}]},
     "must carry"),
    ({"basis": "vendor", "sources": [_src("a", 80, relation="equal")]}, "must carry"),
    ({"basis": "vendor", "sources": [{**_src("a", 80), "url": "http://example.com/a"}]}, "https://"),
    ({"basis": "vendor", "sources": [{**_src("a", 80), "url": "https://example.com/a b"}]}, "https://"),
    ({"basis": "vendor", "sources": [{**_src("a", 80), "quote": "two\nlines"}]}, "one line"),
    ({"basis": "vendor", "sources": [{**_src("a", 80), "quote": "  "}]}, "non-blank"),
    ({"basis": "vendor", "sources": [{**_src("a", 80), "value": "80"}]}, "finite number"),
    ({"basis": "vendor", "sources": [{**_src("a", 80), "value": True}]}, "finite number"),
    ({"basis": "vendor", "sources": [_src("a", 80, tier="page")]}, "tier"),
    ({"basis": "vendor", "sources": [{**_src("a", 80), "url": "https://"}]}, "https://"),
    ({"basis": "vendor", "sources": [{**_src("a", 80), "org": "  "}]}, "non-blank"),
    ({"basis": "vendor", "sources": [{**_src("a", 80), "org": "two\nlines"}]}, "one line"),
    ({"basis": "vendor", "sources": [{**_src("a", 80), "value": float("inf")}]}, "finite number"),
    ({"basis": "vendor", "sources": [{**_src("a", 80), "value": float("nan")}]}, "finite number"),
    ({"basis": "vendor", "sources": [{**_src("a", 80), "quote": "alert: 'HighMemory'"}]},
     "does not carry its value"),
    ({"basis": "vendor", "sources": [{**_src("a", 80), "quote": "expr: metric > 85"}]},
     "does not carry its value"),
], ids=["no-sources", "extra-field", "corpus-basis", "empty-sources", "source-without-quote",
        "authored-relation", "http-url", "url-with-space", "two-line-quote", "blank-quote",
        "string-value", "bool-value", "unknown-tier", "bare-scheme-url", "blank-org",
        "two-line-org", "infinite-value", "nan-value", "quote-without-a-number",
        "quote-with-another-number"])
def test_a_malformed_validation_is_reported(validation, needle):
    problems = _problems(_entry(80, **validation))
    assert any(needle in p for p in problems), problems


def test_a_measured_counterexample_keeps_a_value_from_shipping():
    """語料量到這個值會錯判（`value_counterexample`）的鍵不得預設出貨：語料是否決，不是依據。"""
    ce = {"issue": 1176, "direction": "over_fire", "observed": "x"}
    assert any("measured wrong cannot ship" in p for p in _problems({**_entry(), "value_counterexample": ce}))
    op = {"arming": "operator", "portability": "portable", "value": 80,
          "value_counterexample": ce}
    assert _problems(op) == []


def test_a_critical_tier_carries_no_validation():
    crit = {"critical_of": "k", "value": 90, "validation": _vendor(90)}
    assert any("follows its base" in p for p in lib.arming_problems({"k_critical": crit}, strict=True))


def test_every_real_shipped_key_has_a_validation_and_no_counterexample():
    doc = lib.committed_registry_doc()
    shipped = {k: e for k, e in lib.registry_keys(doc).items() if lib.is_chart_armed(e)}
    assert shipped
    assert all("validation" in e and "value_counterexample" not in e for e in shipped.values())


@pytest.mark.parametrize("quote", ["> 80", "warn: 80,  // percentage", "> 0.8", "> .8",
                                   "> ( 80 / 100 )", "(70) : (80)", '"warning": 0.80'])
def test_a_quote_may_state_a_percentage_as_a_ratio(quote):
    """quote 要帶得出 value：數字本身，或把百分比寫成比值的那個數（`> 0.8` 對 80）。"""
    entry = _entry(80, basis="vendor", sources=[{**_src("a", 80), "quote": quote}])
    assert _problems(entry) == []


def test_two_spellings_of_one_page_are_one_source():
    """同一頁換個寫法（結尾斜線、fragment、大小寫）不算第二個來源。"""
    for other in ("https://example.com/a.yaml/", "https://example.com/a.yaml#L10",
                  "https://EXAMPLE.com/a.yaml"):
        sources = [_src("a", 80), {**_src("b", 90), "url": other}]
        assert any("repeat url" in p for p in _problems(
            _entry(85, basis="consensus", sources=sources))), other


@pytest.mark.parametrize("value", ["85", None, True, float("inf")])
def test_a_value_that_is_no_number_cannot_be_held_against_its_sources(value):
    """registry 的 value 不是有限數時，不能悄悄略過與來源的比較。"""
    entry = _entry(85, basis="consensus", sources=[_src("a", 80), _src("b", 90)])
    entry["value"] = value
    assert any("is not a number to hold the sources against" in p for p in _problems(entry))


_SCHEMA_CASES = [
    ("extra-field", {"basis": "vendor", "sources": [_src("a", 80)], "note": "x"}),
    ("corpus-basis", {"basis": "corpus", "sources": [_src("a", 80)]}),
    ("empty-sources", {"basis": "vendor", "sources": []}),
    ("source-without-quote", {"basis": "vendor", "sources": [
        {"org": "a", "url": "https://example.com/a", "value": 80}]}),
    ("authored-relation", {"basis": "vendor", "sources": [_src("a", 80, relation="equal")]}),
    ("http-url", {"basis": "vendor", "sources": [{**_src("a", 80), "url": "http://example.com/a"}]}),
    ("bare-scheme-url", {"basis": "vendor", "sources": [{**_src("a", 80), "url": "https://"}]}),
    ("two-line-quote", {"basis": "vendor", "sources": [{**_src("a", 80), "quote": "two\nlines"}]}),
    ("string-value", {"basis": "vendor", "sources": [{**_src("a", 80), "value": "80"}]}),
    ("unknown-tier", {"basis": "vendor", "sources": [_src("a", 80, tier="page")]}),
]


@pytest.mark.parametrize("name,validation", _SCHEMA_CASES, ids=[c[0] for c in _SCHEMA_CASES])
def test_the_schema_and_the_gate_refuse_the_same_shapes(name, validation):
    """形狀上的錯，JSON Schema 與 Python 閘門都要擋：只有一邊擋，另一邊的讀者就會收下。"""
    jsonschema = pytest.importorskip("jsonschema")
    import json
    schema = json.loads(Path(lib.SCHEMA_PATH).read_text(encoding="utf-8"))
    doc = copy.deepcopy(lib.committed_registry_doc())
    key = next(k for k, e in doc["keys"].items() if lib.is_chart_armed(e))
    assert not list(jsonschema.Draft7Validator(schema).iter_errors(doc))
    doc["keys"][key]["validation"] = validation
    assert list(jsonschema.Draft7Validator(schema).iter_errors(doc)), name
    assert _problems(_entry(80, **validation)), name


@pytest.mark.parametrize("unit,quote,ok", [
    ("%", "> 0.3", True),
    ("% of max_connections", "> .3", True),
    ("seconds", "lag > 0.3 seconds", False),
    ("count", "> 0.3", False),
    ("seconds", "lag > 30", True),
    ("seconds", "lag > -30", False),
    ("seconds", "lag > 3e1", True),
    ("seconds", "window[5m] - 30", True),
    ("seconds", "(lag)-30 > 0", True),
    ("seconds", "lag > 300", False),
], ids=["percent-ratio", "percent-of-ratio", "seconds-not-a-ratio", "count-not-a-ratio",
        "plain", "negative-is-not-the-value", "exponent", "minus-between-operands",
        "minus-after-paren", "longer-number"])
def test_a_quote_states_the_value_in_the_keys_own_unit(unit, quote, ok):
    """比值（`0.3` 對 30）只在百分比單位成立；帶號與指數是同一個數的一部分。"""
    entry = _entry(30, unit, basis="vendor", sources=[{**_src("a", 30), "quote": quote}])
    assert (_problems(entry) == []) is ok, _problems(entry)
