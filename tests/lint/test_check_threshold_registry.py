"""Tests for scripts/tools/lint/check_threshold_registry.py (TRK-339 WS1a / #1200).

Since D-A PR-3 the registry is the hand-authored SoT and every other copy of
a threshold — scaffold_tenant.RULE_PACKS's threshold half included — is
generated from it. Pins:
  - the live repo is green (schema-valid, a fixed point, every surface fresh)
  - a schema violation fails --ci
  - an authored mistake the extraction forbids fails --ci ("inconsistent:")
  - a registry edit without --regen leaves the RULE_PACKS module stale
  - missing/unparseable registry file is a violation with a --regen hint
  - the CLI exit-code contract (report-only without --ci)
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from _workflow_steps import load_precommit

REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = REPO_ROOT / "scripts" / "tools" / "lint" / "check_threshold_registry.py"

_spec = importlib.util.spec_from_file_location("check_threshold_registry", _SCRIPT)
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)

lib = gate.registry_lib


# ── the live repo ─────────────────────────────────────────────────────────

def test_real_repo_is_green():
    """Committed registry: schema-valid, a fixed point, every surface fresh."""
    result = gate.run_check()
    assert result["errors"] == [], result["errors"]


# ── violations are caught (synthetic artifacts on tmp_path) ───────────────

def _write_registry_variant(tmp_path, mutate):
    """Write the real registry with `mutate(doc)` applied; returns the path.
    The derived `critical_of` the reader adds is taken out first: the file
    never carries it."""
    import yaml
    doc = lib.load_registry()
    for entry in doc["keys"].values():
        entry.pop("critical_of", None)
    mutate(doc)
    p = tmp_path / "threshold-registry.yaml"
    p.write_text(
        yaml.safe_dump(doc, sort_keys=False, allow_unicode=True),
        encoding="utf-8")
    return str(p)


def test_schema_violation_is_an_error(tmp_path):
    def bad_tier(doc):
        key = next(iter(doc["keys"]))
        doc["keys"][key]["tier"] = "not-a-tier"
    path = _write_registry_variant(tmp_path, bad_tier)
    result = gate.run_check(registry_path=path)
    assert any(e.startswith("schema:") for e in result["errors"]), result


def test_missing_metric_class_is_a_schema_error(tmp_path):
    """metric_class is REQUIRED on every key (PR-2 schema promotion)."""
    def drop_class(doc):
        key = next(iter(doc["keys"]))
        doc["keys"][key].pop("metric_class", None)
    path = _write_registry_variant(tmp_path, drop_class)
    result = gate.run_check(registry_path=path)
    assert any(e.startswith("schema:") and "metric_class" in e
               for e in result["errors"]), result


@pytest.mark.parametrize("bad", [["operator"], {"state": "x"}, 3])
def test_a_malformed_arming_is_reported_not_raised(tmp_path, bad):
    """The surfaces are rendered after validation finds problems; a
    non-string arming must come back as a violation, not crash the gate
    on an unhashable lookup (CodeRabbit #3741)."""
    def malform(doc):
        doc["keys"]["redis_memory_used_bytes"]["arming"] = bad
    path = _write_registry_variant(tmp_path, malform)
    result = gate.run_check(registry_path=path)
    assert any("redis_memory_used_bytes" in e for e in result["errors"]), result


def _module_stale(result):
    return any(e.startswith("stale-surface:") and "rule-packs-module" in e
               for e in result["errors"])


@pytest.mark.parametrize("bad", [None, [], {"obi": None}, {"obi": {}},
                                 {"obi": {"metric_prefixes": None}}, {"obi": {"metric_prefixes": [1]}}])
def test_a_malformed_optional_source_is_reported_not_raised(tmp_path, bad):
    path = _write_registry_variant(tmp_path, lambda doc: doc.update(optional_sources=bad))
    assert any("optional_sources" in e for e in gate.run_check(registry_path=path)["errors"])


def test_value_edit_without_regen_leaves_the_module_stale(tmp_path):
    """The registry is authored now, so a changed value is not drift — but
    RULE_PACKS (what scaffold generates configs from) must follow it."""
    def bump_value(doc):
        # A key with no `validation`: a shipped key's value is held to its
        # sources (D-A A2a), so bumping one alone is an inconsistency, not
        # the stale-module case this test is about.
        key = next(k for k, e in doc["keys"].items() if "validation" not in e)
        doc["keys"][key]["value"] = doc["keys"][key]["value"] + 1
    path = _write_registry_variant(tmp_path, bump_value)
    result = gate.run_check(registry_path=path)
    assert _module_stale(result), result
    assert not any(e.startswith("inconsistent:") for e in result["errors"]), result


def test_added_key_without_regen_leaves_the_module_stale(tmp_path):
    def add_key(doc):
        doc["keys"]["ghost_metric"] = {
            "pack": "mariadb", "value": 1,
            "unit": "count", "desc": "ghost", "metric_class": "state"}
    path = _write_registry_variant(tmp_path, add_key)
    assert _module_stale(gate.run_check(registry_path=path))


def test_dropped_key_without_regen_leaves_the_module_stale(tmp_path):
    def drop_one(doc):
        key = next(iter(doc["keys"]))
        del doc["keys"][key]
    path = _write_registry_variant(tmp_path, drop_one)
    assert _module_stale(gate.run_check(registry_path=path))


def test_an_authored_critical_of_is_refused(tmp_path):
    """critical_of is derived on read, so the file never carries it: one
    written there — even the value the reader would derive — is refused
    before anything is generated."""
    def authored(doc):
        doc["keys"]["pg_connections_critical"]["critical_of"] = "pg_connections"
    path = _write_registry_variant(tmp_path, authored)
    result = gate.run_check(registry_path=path)
    assert any("critical_of" in e and "never written" in e
               for e in result["errors"]), result


def test_the_reader_derives_critical_of_where_the_base_is_in_the_pack():
    keys = lib.load_registry()["keys"]
    assert keys["pg_connections_critical"]["critical_of"] == "pg_connections"
    assert "critical_of" not in keys["pg_connections"]
    assert all(e.get("critical_of") == k[: -len("_critical")]
               for k, e in keys.items() if "critical_of" in e)


def test_missing_registry_file_is_a_violation(tmp_path):
    result = gate.run_check(registry_path=str(tmp_path / "nope.yaml"))
    assert any("--regen" in e for e in result["errors"]), result


def test_unparseable_registry_is_a_violation(tmp_path):
    p = tmp_path / "broken.yaml"
    p.write_text("keys: [unclosed", encoding="utf-8")
    result = gate.run_check(registry_path=str(p))
    assert any("unparseable" in e for e in result["errors"]), result


# ── generated-surface freshness (PR-2 rewire) ─────────────────────────────

def _dev_defaults_copy(tmp_path):
    src = Path(lib.DEV_DEFAULTS_PATH)
    dst = tmp_path / "_defaults.yaml"
    dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    return dst


def test_hand_edit_inside_generated_block_bites(tmp_path):
    """Red→green proof: mutate a value INSIDE the dev template's generated
    block → stale-surface hard error; re-splice → green again."""
    dst = _dev_defaults_copy(tmp_path)
    text = dst.read_text(encoding="utf-8")
    assert text.count("  container_cpu: [version]\n") == 1
    dst.write_text(
        text.replace("  container_cpu: [version]\n",
                     "  container_cpu: [version, image]\n"),
        encoding="utf-8")
    result = gate.run_check(surface_paths={"dev-dimensions": str(dst)})
    assert any("stale-surface" in e and "dev-dimensions" in e
               for e in result["errors"]), result

    # green again after a fresh splice (what --regen does)
    doc = lib.load_registry()
    spec = next(s for s in lib.surface_specs(doc) if s["id"] == "dev-dimensions")
    dst.write_text(
        lib.splice_surface(dst.read_text(encoding="utf-8"), spec),
        encoding="utf-8")
    result = gate.run_check(surface_paths={"dev-dimensions": str(dst)})
    assert not any("dev-dimensions" in e for e in result["errors"]), result


def test_deleted_markers_are_a_hard_error(tmp_path):
    dst = _dev_defaults_copy(tmp_path)
    lines = [
        ln for ln in dst.read_text(encoding="utf-8").split("\n")
        if "GENERATED:threshold-registry:dev-dimensions" not in ln
    ]
    dst.write_text("\n".join(lines), encoding="utf-8")
    result = gate.run_check(surface_paths={"dev-dimensions": str(dst)})
    assert any("markers" in e for e in result["errors"]), result


def test_missing_surface_file_is_a_violation(tmp_path):
    result = gate.run_check(
        surface_paths={"dev-dimensions": str(tmp_path / "gone.yaml")})
    assert any("stale-surface" in e and "does not exist" in e
               for e in result["errors"]), result


# ── header-prose key membership (F6) ──────────────────────────────────────

def test_prose_claiming_nonexistent_key_is_a_violation(tmp_path):
    bogus = tmp_path / "rule-pack-bogus.yaml"
    bogus.write_text(
        "# header:\n#   db2_totally_fake_key: 42\ngroups: []\n",
        encoding="utf-8")
    result = gate.run_check(prose_files=[str(bogus)])
    assert any("membership" in e and "db2_totally_fake_key" in e
               for e in result["errors"]), result


def test_prose_known_unwired_and_dimensional_are_allowed(tmp_path):
    """The #1196 pending-line exemption (extra_allowed = KNOWN_UNWIRED on the
    real path) and dimensional tokens stay legal in prose while a repair is
    pending. Uses a SYNTHETIC pending key: after the #1231 B/C/D/E identity
    repairs every remaining KNOWN_UNWIRED key (A-class) is also a registry key
    (optional_overrides tier), so only a synthetic injection still exercises
    the pending-line branch hermetically (db2_lock_wait_time, the old fixture,
    is a shipped defaults key now)."""
    f = tmp_path / "rule-pack-ok.yaml"
    f.write_text(
        "# header:\n"
        "#   zzz_pending_key: 10\n"
        "#   mysql_connection_usage_percent_critical: \"120\"\n"
        "#   \"oracle_tablespace_used_percent{tablespace_name=\\\"TEMP\\\"}\": \"disable\"\n"
        "groups: []\n",
        encoding="utf-8")
    result = gate.run_check(
        prose_files=[str(f)], extra_allowed={"zzz_pending_key"})
    assert not any("membership" in e for e in result["errors"]), result


def test_real_pack_headers_membership_clean():
    """All 16 shipped pack headers pass the membership scan (F6)."""
    result = gate.run_check()
    assert not any(e.startswith("membership") for e in result["errors"]), [
        e for e in result["errors"] if e.startswith("membership")]


# ── the CLI exit-code contract (main), independent of the real artifacts ──

def test_main_without_ci_is_report_only(monkeypatch):
    monkeypatch.setattr(gate, "run_check",
                        lambda: {"errors": ["some drift"]})
    assert gate.main([]) == gate.EXIT_OK


def test_main_ci_fails_on_errors(monkeypatch):
    monkeypatch.setattr(gate, "run_check",
                        lambda: {"errors": ["a breach"]})
    assert gate.main(["--ci"]) == gate.EXIT_VIOLATION


def test_main_ci_passes_when_clean(monkeypatch):
    monkeypatch.setattr(gate, "run_check", lambda: {"errors": []})
    assert gate.main(["--ci"]) == gate.EXIT_OK


def test_regen_writes_registry_and_surfaces(monkeypatch, tmp_path):
    """--regen delegates to the lib's all-or-none `regen` (registry AND
    surfaces); pin the wiring, not the content."""
    calls = {}

    def fake_regen():
        calls["regen"] = True
        return {"path": str(tmp_path / "r.yaml"), "packs": 1, "keys": 2}, []

    monkeypatch.setattr(gate.registry_lib, "regen", fake_regen)
    assert gate.main(["--regen"]) == gate.EXIT_OK
    assert calls.get("regen")


def test_regen_surfaces_rejects_path_escaping_repo_root(tmp_path, monkeypatch):
    """A derived surface path carrying `..` must fail loud, not
    splice a file outside the repo (CodeRabbit review of #1222).

    ⛔ HERMETIC, and that is load-bearing rather than tidy. This test used to
    call `regen_surfaces` on the REAL registry with only one pack's
    rule file path poisoned. `regen_surfaces` then wrote each surface as it
    went and only raised when it reached the bad one (it now splices all in
    memory and writes none on a refusal — this test still keeps the real
    files out of reach rather than lean on that), so the earlier surfaces —
    helm values and the dev `conf.d/_defaults.yaml` — were rewritten to a
    freshly regenerated state BEFORE the expected ValueError. In a whole-suite
    run `tests/lint` goes first, so it silently repaired the working tree and
    any drift a later `tests/ops` test was supposed to catch was already gone
    (measured: the same mutation gave 4 failures scoped, 2 whole-suite).

    Everything the test was written to prove is unchanged: a `..` in a
    registry-derived surface path raises before writing. It now proves it
    against a tmp repo root, so nothing outside tmp_path is touched.

    ⛔ The escape TARGET is derived, not guessed. `surface_specs` joins
    `pack_rule_file(pack)` onto `_REPO_ROOT`, so `../../outside.yaml` climbs two
    levels out of the patched root — an earlier revision asserted about
    `tmp_path/outside.yaml`, a location the code can never reach, so the check
    was vacuous. The fake root is nested one level deeper here (`sandbox/repo`)
    precisely so the real escape target lands back inside `tmp_path` and the
    test keeps its hermeticity.

    ⛔ And the target is PRE-SEEDED with a stale-but-spliceable copy of the
    poisoned pack. Without that, "the file was not written" would hold for the
    wrong reason: an unguarded `regen_surfaces` would die on FileNotFoundError
    before writing anything. With it, dropping the containment check really
    does rewrite the file, so the assertion below has something to catch.
    """
    import pytest
    from _registry_lib import regen_surfaces, surface_specs

    fake_root = tmp_path / "sandbox" / "repo"
    fake_root.mkdir(parents=True)
    dev = fake_root / "_defaults.yaml"
    seed = fake_root / "seed_defaults.yaml"
    # Copies of the real host documents, so the file-level surfaces splice
    # exactly as they do in production (markers, parent keys, indent) — the
    # earlier surfaces must be genuinely spliceable, or reaching the poisoned
    # pack spec would prove nothing about ordering.
    dev.write_text(Path(lib.DEV_DEFAULTS_PATH).read_text(encoding="utf-8"),
                   encoding="utf-8")
    seed.write_text(Path(lib.TRY_LOCAL_DEFAULTS_PATH).read_text(encoding="utf-8"),
                    encoding="utf-8")
    # The platform pack's digest surface sits under the (patched) repo root.
    platform = fake_root / "rule-packs" / "rule-pack-platform.yaml"
    platform.parent.mkdir()
    platform.write_text((REPO_ROOT / "rule-packs" / "rule-pack-platform.yaml").read_text(
        encoding="utf-8"), encoding="utf-8")

    doc = lib.build_registry_doc()
    # Redirect the file-level surfaces and the repo-root containment anchor
    # into tmp_path, so the loop reaches the poisoned pack spec having touched
    # nothing real.
    monkeypatch.setattr(lib, "_REPO_ROOT", str(fake_root))
    monkeypatch.setattr(lib, "DEV_DEFAULTS_PATH", str(dev))
    monkeypatch.setattr(lib, "TRY_LOCAL_DEFAULTS_PATH", str(seed))
    assert len(surface_specs(doc)) > 4, "expected pack surfaces after the files"

    victim = next(iter(doc["packs"]))
    # A STALE copy of the real pack: the markers are intact so `splice_surface`
    # succeeds, and the extra line inside the block makes the render differ, so
    # an unguarded run reaches the write instead of no-op'ing.
    marker = lib.begin_marker(f"pack-{victim}", "")
    original = (REPO_ROOT / lib.pack_rule_file(victim)).read_text(
        encoding="utf-8")
    assert marker in original, f"pack {victim} lost its generated-block marker"
    escape = (fake_root / ".." / ".." / "outside.yaml").resolve()
    escape.write_text(
        original.replace(marker, marker + "\n#   zzz_stale_probe: 1", 1),
        encoding="utf-8")
    seeded = escape.read_text(encoding="utf-8")

    # The pack's file name is derived (`pack_rule_file`), so the poison goes
    # into the derivation, the one place a surface path comes from.
    real_rule_file = lib.pack_rule_file
    monkeypatch.setattr(lib, "pack_rule_file", lambda name: (
        "../../outside.yaml" if name == victim else real_rule_file(name)))
    with pytest.raises(ValueError, match="escapes repo root"):
        regen_surfaces(doc)
    assert escape.read_text(encoding="utf-8") == seeded, (
        f"regen_surfaces spliced {escape}, which is outside the (patched) repo "
        "root — the containment check let a `..`-carrying registry path through")


# ── deprecated_aliases (#1231) — SSOT section ───────────────────────────────

def test_alias_targets_are_active_keys_and_old_spellings_are_retired():
    doc = lib.load_registry()
    aliases = doc.get("deprecated_aliases", {}) or {}
    assert aliases, "expected at least one open alias window (#1231)"
    for old, new in aliases.items():
        assert new in doc["keys"], (old, new)
        assert old not in doc["keys"], old


def test_an_alias_onto_no_key_is_inconsistent(tmp_path):
    """An alias must target a live key. Removing or retargeting an alias onto
    a live key is a legitimate authored edit here; Go's aliases.go follows it
    or pkg/config/aliases_registry_test.go goes red."""
    def retarget_alias(doc):
        aliases = doc.get("deprecated_aliases") or {}
        old = next(iter(aliases))
        aliases[old] = "no_such_key"
    path = _write_registry_variant(tmp_path, retarget_alias)
    result = gate.run_check(registry_path=path)
    assert any(e.startswith("inconsistent:") and "no threshold" in e
               for e in result["errors"]), result


def test_build_rejects_bad_alias_entries():
    """build_registry_doc fail-loud contract: alias old-spelling must not be
    an active key; alias target must be an active key; old != new."""
    import pytest
    packs = {
        "p1": {
            "display": "P1", "exporter": "e", "default_on": True,
            "rule_pack_file": "rule-packs/rule-pack-p1.yaml",
            "thresholds": {
                "aaa_bbb": {"value": 1, "unit": "u", "desc": "d",
                             "metric_class": "state"},
                "aaa_ccc": {"value": 2, "unit": "u", "desc": "d",
                             "metric_class": "state"},
            },
        },
    }
    with pytest.raises(ValueError, match="still an ACTIVE registry key"):
        lib.build_registry_doc(
            packs, deprecated_aliases={"aaa_bbb": "aaa_ccc"})
    with pytest.raises(ValueError, match="not a\\s+registry key"):
        lib.build_registry_doc(
            packs, deprecated_aliases={"aaa_zzz": "aaa_gone"})
    with pytest.raises(ValueError, match="maps to itself"):
        lib.build_registry_doc(
            packs, deprecated_aliases={"aaa_zzz": "aaa_zzz"})
    # and the happy path emits the section
    doc = lib.build_registry_doc(
        packs, deprecated_aliases={"aaa_zzz": "aaa_bbb"})
    assert doc["deprecated_aliases"] == {"aaa_zzz": "aaa_bbb"}


# ── retired_keys (#3829) ──────────────────────────────────────────────────

def _retire(entry_for):
    """A registry mutation adding one `retired_keys:` entry, built from the doc."""
    def mutate(doc):
        doc["retired_keys"] = dict(entry_for(doc))
    return mutate


def _live_key(doc):
    return next(iter(doc["keys"]))


_OK_ENTRY = {"tracking": 3829, "hint": "fixture hint"}


@pytest.mark.parametrize("name, entry_for, needle", [
    ("an active key",
     lambda d: {_live_key(d): {"replaced_by": None, **_OK_ENTRY}}, "still an ACTIVE registry key"),
    ("an alias's old spelling",
     lambda d: {next(iter(d["deprecated_aliases"])): {"replaced_by": None, **_OK_ENTRY}},
     "also in deprecated_aliases"),
    ("an alias's target",
     lambda d: {next(iter(d["deprecated_aliases"].values())): {"replaced_by": None, **_OK_ENTRY}},
     "also in deprecated_aliases"),
    ("replaced by no key",
     lambda d: {"fixture_retired": {"replaced_by": "no_such_key", **_OK_ENTRY}},
     "not an active registry key"),
    ("no tracking",
     lambda d: {"fixture_retired": {"replaced_by": None, "hint": "fixture hint"}}, "needs tracking"),
])
def test_an_inconsistent_retired_key_is_reported(tmp_path, name, entry_for, needle):
    """The four consistency rules of `retired_keys:`, one counter-example each."""
    path = _write_registry_variant(tmp_path, _retire(entry_for))
    errors = gate.run_check(registry_path=path)["errors"]
    assert any(e.startswith("inconsistent:") and needle in e for e in errors), (name, errors)


def test_a_retired_base_with_an_active_critical_tier_is_reported():
    """#3829 review: the Go lookup retires `<old>_critical` with `<old>` (as
    an alias canonicalizes it), so retiring a base whose critical tier is
    still an active key is a contradiction."""
    keys = {"aaa_new": {}, "aaa_old_critical": {}}
    problems = lib.retired_key_problems(
        {"aaa_old": {"replaced_by": "aaa_new", **_OK_ENTRY}}, keys, {})
    assert any("still has an ACTIVE critical tier 'aaa_old_critical'" in p for p in problems), problems
    # Without the critical tier the same entry is consistent.
    assert lib.retired_key_problems(
        {"aaa_old": {"replaced_by": "aaa_new", **_OK_ENTRY}},
        {"aaa_new": {}, "aaa_new_critical": {}}, {}) == []


def test_a_derived_critical_replacement_must_be_a_registry_key():
    """#3829 second review: `<old>_critical` is derived to `<repl>_critical`.
    When repl has no critical tier that hint would name no key, so the
    critical spelling needs its own entry — which then wins over the
    derivation."""
    entry = {"replaced_by": "aaa_new", **_OK_ENTRY}
    problems = lib.retired_key_problems({"aaa_old": entry}, {"aaa_new": {}}, {})
    assert any("'aaa_new_critical', not a registry key" in p for p in problems), problems
    own = {"replaced_by": None, **_OK_ENTRY}
    assert lib.retired_key_problems(
        {"aaa_old": entry, "aaa_old_critical": own}, {"aaa_new": {}}, {}) == []
    # A null replacement derives no critical key, so nothing to check.
    assert lib.retired_key_problems(
        {"aaa_old": {"replaced_by": None, **_OK_ENTRY}}, {"aaa_new": {}}, {}) == []


def test_a_missing_tracking_is_also_a_schema_error(tmp_path):
    path = _write_registry_variant(tmp_path, _retire(
        lambda d: {"fixture_retired": {"replaced_by": None, "hint": "fixture hint"}}))
    errors = gate.run_check(registry_path=path)["errors"]
    assert any(e.startswith("schema: retired_keys/fixture_retired") and "tracking" in e for e in errors), errors


def test_a_retired_key_without_regen_leaves_the_go_table_stale(tmp_path):
    """A consistent entry is no violation of the contract — but the Go table the
    key verdict reads must follow it (--regen), or --ci is red."""
    path = _write_registry_variant(tmp_path, _retire(
        lambda d: {"fixture_retired": {"replaced_by": _live_key(d), **_OK_ENTRY}}))
    errors = gate.run_check(registry_path=path)["errors"]
    assert not [e for e in errors if e.startswith(("inconsistent:", "schema:"))], errors
    assert any(e.startswith("stale-surface:") and lib.RETIRED_KEYS_GO_ID in e for e in errors), errors


def test_the_go_table_renders_every_entry_and_names_the_replacement(tmp_path):
    """The generated Go table for a doc with entries: one line per key, sorted,
    the replacement ("" for null), the issue and the hint; and a fresh copy
    passes the freshness check while a copy missing one entry does not."""
    doc = {"retired_keys": {
        "zz_old": {"replaced_by": None, "tracking": 2, "hint": "gone"},
        "aa_old": {"replaced_by": "aa_new", "tracking": 1, "hint": "use the \"new\" one"},
    }}
    text = lib.render_retired_keys_go(doc)
    assert ('\t{"aa_old", "aa_new", 1, "use the \\"new\\" one"},\n'
            '\t{"zz_old", "", 2, "gone"},\n}\n') in text, text
    go = tmp_path / "gen.go"
    go.write_text(text, encoding="utf-8")
    assert lib.check_retired_keys_go(doc, str(go)) is None
    go.write_text(text.replace('\t{"zz_old", "", 2, "gone"},\n', ""), encoding="utf-8")
    assert lib.RETIRED_KEYS_GO_ID in (lib.check_retired_keys_go(doc, str(go)) or "")


# ── the built-in defaults Go table (#3832) ────────────────────────────────

def _armed_key(doc):
    return sorted(k for k, e in doc["keys"].items() if lib.is_chart_armed(e))[0]


def test_the_committed_builtin_table_is_what_the_registry_generates():
    """Head: the generated Go table is fresh, and it holds every default-armed
    key of the registry (none would make the freshness check pass on an empty
    table)."""
    doc = lib.load_registry()
    assert lib.check_builtin_defaults_go(doc) is None
    table = lib.builtin_defaults(doc)
    assert table and set(table) == {k for k, e in doc["keys"].items() if lib.is_chart_armed(e)}


def test_a_changed_armed_value_without_regen_leaves_the_builtin_table_stale(tmp_path):
    """The values the readers are compiled with follow the registry: changing
    a default-armed key's value without --regen is red in --ci."""
    def bump(doc):
        key = _armed_key(doc)
        doc["keys"][key]["value"] = doc["keys"][key]["value"] + 1
    errors = gate.run_check(registry_path=_write_registry_variant(tmp_path, bump))["errors"]
    assert any(e.startswith("stale-surface:") and lib.BUILTIN_DEFAULTS_GO_ID in e for e in errors), errors


def test_a_missing_builtin_table_is_stale(tmp_path):
    errors = gate.run_check(
        surface_paths={lib.BUILTIN_DEFAULTS_GO_ID: str(tmp_path / "gone.go")})["errors"]
    assert any(e.startswith("stale-surface:") and lib.BUILTIN_DEFAULTS_GO_ID in e
               and "does not exist" in e for e in errors), errors


def test_the_builtin_table_renders_armed_keys_only_sorted(tmp_path):
    """One `{key, value}` line per default-armed key, sorted; an operator key
    is not in it; and a fresh copy passes the freshness check while a copy
    with another value does not."""
    doc = {"keys": {
        "zz_long_key_name": {"arming": "default", "value": 0.5},
        "aa": {"arming": "default", "value": 80},
        "mm_operator": {"arming": "operator", "value": 7},
    }}
    text = lib.render_builtin_defaults_go(doc)
    assert ('var builtinDefaultEntries = []builtinDefaultEntry{\n'
            '\t{"aa", 80},\n'
            '\t{"zz_long_key_name", 0.5},\n}\n') in text, text
    assert "mm_operator" not in text
    # #4163: the digest names the whole layer — the operator key is an
    # `off` line of it, though not an entry of this table.
    digest = lib.builtin_defaults_digest({"aa": "80", "mm_operator": "off", "zz_long_key_name": "0.5"})
    assert f'const builtinDefaultsDigest = "{digest}"\n' in text
    go = tmp_path / "gen.go"
    go.write_text(text, encoding="utf-8")
    assert lib.check_builtin_defaults_go(doc, str(go)) is None
    go.write_text(text.replace("80}", "81}"), encoding="utf-8")
    assert lib.BUILTIN_DEFAULTS_GO_ID in (lib.check_builtin_defaults_go(doc, str(go)) or "")


# ── the platform pack's digest and its promtool test (#3831) ─────────────

def test_the_platform_pack_carries_the_digest_the_components_are_built_with():
    """Head: the platform pack's recording rule names the digest of the
    registry's built-in table, and that is the digest the Go table the
    components are compiled with names — so a pack and a component built
    from one registry compare equal in BuiltinDefaultsDigestMismatch."""
    doc = lib.load_registry()
    digest = lib.builtin_layer_digest(doc)
    spec = next(s for s in lib.surface_specs(doc) if s["id"] == lib.PLATFORM_DIGEST_SURFACE_ID)
    assert f'rulepack_digest: "{digest}"' in spec["block"], spec["block"]
    with open(spec["path"], encoding="utf-8") as fh:
        assert lib.check_surface(fh.read(), spec) is None
    with open(lib.BUILTIN_DEFAULTS_GO_PATH, encoding="utf-8") as fh:
        assert f'const builtinDefaultsDigest = "{digest}"' in fh.read()


def test_a_changed_armed_value_without_regen_leaves_the_pack_digest_stale(tmp_path):
    """A table change moves the pack's digest: without --regen the platform
    pack's recording rule and the promtool test are both red in --ci."""
    def bump(doc):
        key = _armed_key(doc)
        doc["keys"][key]["value"] = doc["keys"][key]["value"] + 1
    errors = gate.run_check(registry_path=_write_registry_variant(tmp_path, bump))["errors"]
    assert any(e.startswith("stale-surface:") and lib.PLATFORM_DIGEST_SURFACE_ID + "'" in e
               for e in errors), errors
    assert any(e.startswith("stale-surface:") and lib.PLATFORM_DIGEST_TEST_ID in e
               for e in errors), errors


def test_the_promtool_test_digest_is_checked_and_rewritten(tmp_path):
    """The promtool test of BuiltinDefaultsDigestMismatch must expect the
    table's digest: --ci names a stale one (or none at all), and the --regen
    rewrite replaces the stale digest everywhere in the file while a made-up
    component digest stays."""
    doc = lib.load_registry()
    digest = lib.builtin_layer_digest(doc)
    test = tmp_path / "t_test.yaml"
    stale = ('rulepack_digest: "aaaaaaaaaaaa"\n'
             "series: 'x{digest=\"aaaaaaaaaaaa\"}'\n"
             "series: 'x{digest=\"0123456789ab\"}'\n")
    test.write_text(stale, encoding="utf-8")
    msg = lib.check_platform_digest_test(doc, str(test)) or ""
    assert lib.PLATFORM_DIGEST_TEST_ID in msg and "aaaaaaaaaaaa" in msg and digest in msg, msg
    fresh = lib.render_platform_digest_test(doc, stale)
    assert "aaaaaaaaaaaa" not in fresh and fresh.count(digest) == 2 and "0123456789ab" in fresh
    test.write_text(fresh, encoding="utf-8")
    assert lib.check_platform_digest_test(doc, str(test)) is None
    test.write_text("no digest here\n", encoding="utf-8")
    assert "nowhere" in (lib.check_platform_digest_test(doc, str(test)) or "")
    errors = gate.run_check(surface_paths={lib.PLATFORM_DIGEST_TEST_ID: str(tmp_path / "gone.yaml")})["errors"]
    assert any(lib.PLATFORM_DIGEST_TEST_ID in e and "does not exist" in e for e in errors), errors


def test_the_committed_unset_keys_table_is_what_the_registry_generates():
    """Head: the generated Go table is fresh and holds exactly the operator
    keys (#1200 D-A A3), with their packs."""
    doc = lib.load_registry()
    assert lib.check_unset_keys_go(doc) is None
    table = lib.unset_notice_keys(doc)
    assert table == {k: e["pack"] for k, e in doc["keys"].items()
                     if e.get("arming") == "operator"}
    assert not any(k.endswith("_critical") for k in table)
    assert "tier" not in next(iter(doc["keys"].values()))  # #4195


def test_an_operator_key_armed_without_regen_leaves_the_unset_table_stale(tmp_path):
    """Promoting an operator key to `default` takes it out of the exporter's
    unset judgement; without --regen that is red in --ci."""
    def promote(doc):
        key = next(k for k, e in sorted(doc["keys"].items()) if e.get("arming") == "operator")
        doc["keys"][key]["arming"] = "default"
    errors = gate.run_check(registry_path=_write_registry_variant(tmp_path, promote))["errors"]
    assert any(e.startswith("stale-surface:") and lib.UNSET_KEYS_GO_ID in e for e in errors), errors


def test_a_missing_unset_keys_table_is_stale(tmp_path):
    errors = gate.run_check(
        surface_paths={lib.UNSET_KEYS_GO_ID: str(tmp_path / "gone.go")})["errors"]
    assert any(e.startswith("stale-surface:") and lib.UNSET_KEYS_GO_ID in e
               and "does not exist" in e for e in errors), errors


def test_the_unset_keys_table_renders_operator_keys_only_sorted(tmp_path):
    doc = {"keys": {
        "zz_op": {"arming": "operator", "pack": "zz"},
        "aa_op": {"arming": "operator", "pack": "aa"},
        "mm_armed": {"arming": "default", "pack": "mm", "value": 1},
        "aa_op_critical": {"critical_of": "aa_op", "pack": "aa"},
    }}
    text = lib.render_unset_keys_go(doc)
    assert ('var unsetThresholdKeys = []unsetThresholdKey{\n'
            '\t{"aa_op", "aa"},\n'
            '\t{"zz_op", "zz"},\n}\n') in text, text
    assert "mm_armed" not in text and "aa_op_critical" not in text
    go = tmp_path / "gen.go"
    go.write_text(text, encoding="utf-8")
    assert lib.check_unset_keys_go(doc, str(go)) is None
    go.write_text(text.replace('"zz"}', '"yy"}'), encoding="utf-8")
    assert lib.UNSET_KEYS_GO_ID in (lib.check_unset_keys_go(doc, str(go)) or "")


def test_an_empty_builtin_table_renders_an_empty_literal():
    text = lib.render_builtin_defaults_go({"keys": {"k": {"arming": "operator", "value": 1}}})
    assert "var builtinDefaultEntries = []builtinDefaultEntry{}\n" in text, text


def test_a_long_integral_value_is_written_as_a_go_float_literal():
    """An integer constant past 512 bits does not compile in Go; the same
    digits with a fraction do. The digest text keeps no fraction."""
    doc = {"keys": {"big": {"arming": "default", "value": 1e300},
                    "small": {"arming": "default", "value": 80}}}
    text = lib.render_builtin_defaults_go(doc)
    assert '{"big", 1' + "0" * 300 + ".0},\n" in text
    assert '{"small", 80},\n' in text
    assert lib.builtin_defaults(doc)["big"] == "1" + "0" * 300


@pytest.mark.parametrize("value, text", [
    (80, "80"), (80.0, "80"), (0.5, "0.5"), (2500.0, "2500"), (0, "0"), (-0.0, "0"),
    (1e-7, "0.0000001"), (1e20, "100000000000000000000"), (-2.5, "-2.5"),
])
def test_a_builtin_number_is_plain_decimal_text(value, text):
    """The text is the Go literal and the digest's input, and is what Go's
    strconv.FormatFloat(v, 'f', -1, 64) writes (the Go side of the digest:
    TestBuiltinDefaultsDigestOf pins the same two fixture digests)."""
    assert lib.builtin_default_number(value) == text


@pytest.mark.parametrize("value", [True, "80", None, float("nan"), float("inf"), [80], 10 ** 400])
def test_a_value_that_is_no_finite_number_has_no_builtin_text(value):
    assert lib.builtin_default_number(value) is None


def test_the_digest_names_the_table_content():
    """Same lines, same digest, whatever the insertion order; another value,
    key or key set moves it. The two literals are the ones the Go test pins."""
    n = lib.builtin_default_number
    base = {"fixture_a": n(80), "fixture_b": n(0.5)}
    assert lib.builtin_defaults_digest(base) == "04515815be57"
    assert lib.builtin_defaults_digest(dict(reversed(list(base.items())))) == "04515815be57"
    assert lib.builtin_defaults_digest(
        {"fixture_small": n(1e-7), "fixture_big": n(1e20)}) == "ff25ac41be7f"
    for other in ({"fixture_a": n(81), "fixture_b": n(0.5)}, {"fixture_a": n(80)},
                  {"fixture_a2": n(80), "fixture_b": n(0.5)}):
        assert lib.builtin_defaults_digest(other) != "04515815be57"
    # #4163: an off key is a `key=off` line, sorted with the rest — the
    # literal the Go test pins for the same layer.
    assert lib.builtin_defaults_digest({**base, "fixture_o": "off"}) == "eebfa434bc86"


# ── value_counterexample (#1176) ──────────────────────────────────────────
#
# The field records that ADR-109's reference library produced a case a shipped
# value gets wrong, so every face that hands the number over can hand over what
# we know about it. It is NOT a verdict — that library is a sampling probe, and
# its README's anti-Goodhart clause forbids treating it as a spec.

_CE_MARK = lib.COUNTEREXAMPLE_MARK


def _ce_keys() -> dict:
    doc = lib.build_registry_doc()
    return {k: e["value_counterexample"]
            for k, e in doc["keys"].items() if "value_counterexample" in e}


def test_real_repo_counterexamples_are_well_formed():
    """Shape is schema-pinned; this also fails loud if the set empties out,
    which would otherwise make every assertion below vacuously true."""
    ce = _ce_keys()
    assert ce, "no key carries value_counterexample — the rest of this file "\
               "would pass vacuously"
    for key, e in ce.items():
        # `observed_zh` is schema-optional and gate-required (the ZH surfaces
        # include the one file a tenant opens; owner decision, #1344), so it is
        # allowed but not part of the minimum shape asserted here — the
        # "everything ships it" assertion lives in
        # tests/lint/test_counterexample_coverage.py, next to the surfaces that
        # would otherwise fall back to English.
        assert set(e) <= {"issue", "direction", "observed", "observed_zh"}, (key, e)
        assert {"issue", "direction", "observed"} <= set(e), (key, e)
        assert isinstance(e["issue"], int) and e["issue"] > 0, (key, e)
        assert e["direction"] in ("over_fire", "under_fire"), (key, e)
        assert e["observed"].strip(), key
        if "observed_zh" in e:
            assert e["observed_zh"].strip(), key


def test_pack_header_renders_exactly_its_own_counterexamples():
    """One ⚠ line per counter-example key IN THAT PACK — and none for a pack
    that has measured none.

    ⛔ The regression this pins: the three cases used to be spelled out as
    prose inside the GENERATED optional-tier warning, so the Oracle and
    ClickHouse headers both asserted DB2's counter-example. ClickHouse has
    never had one measured at all. A pack header must not claim a fact about a
    pack it does not own — re-tuning db2_deadlock_rate would have left two
    other packs quietly citing the old number.
    """
    doc = lib.build_registry_doc()
    ce = _ce_keys()
    packs_with_ce = set()
    for pack_name in doc["packs"]:
        own = {k for k, e in doc["keys"].items() if e["pack"] == pack_name}
        body = "\n".join(lib.render_pack_header_lines(doc, pack_name))
        expected = len(own & set(ce))
        assert body.count(_CE_MARK) == expected, (
            f"{pack_name}: rendered {body.count(_CE_MARK)} counter-example "
            f"lines, registry has {expected}")
        if expected:
            packs_with_ce.add(pack_name)
        foreign = [k for k in ce if k not in own and k in body]
        assert not foreign, (
            f"{pack_name} header names another pack's key: {foreign}")
    assert len(packs_with_ce) >= 2, (
        "fewer than two packs render one — the cross-pack assertion above "
        "would not be exercised")


def test_the_two_directions_do_not_share_wording():
    """`over_fire` and `under_fire` are opposite failures — a single blanket
    caveat ("this value is too low") is FALSE for the under_fire one. That is
    why direction is an enum and the wording is derived from it."""
    over = lib._counterexample_lines(
        {"value_counterexample": {"issue": 1, "direction": "over_fire",
                                  "observed": "X"}})
    under = lib._counterexample_lines(
        {"value_counterexample": {"issue": 1, "direction": "under_fire",
                                  "observed": "X"}})
    assert over and under
    assert "\n".join(over) != "\n".join(under)
    # The repo shipped both until #1320 re-derived the one under_fire key
    # (db2_deadlock_rate, retired); what it ships today must stay inside the enum
    # and must not be empty, or the wording above is exercised by nothing.
    shipped = {e["direction"] for e in _ce_keys().values()}
    assert shipped and shipped <= {"over_fire", "under_fire"}


def test_absence_renders_nothing_at_all():
    """No field ⇒ no line. "Silent" must read as "nothing measured", never as
    "validated" — an unconditional footer would say the opposite."""
    assert lib._counterexample_lines({"value": 1}) == []


def test_prose_may_name_deprecated_alias_spellings(tmp_path):
    """During an open alias window the OLD spelling is still valid conf.d
    input, so pack-header prose may legitimately name it (F6 membership)."""
    f = tmp_path / "rule-pack-alias-prose.yaml"
    f.write_text(
        "# header:\n#   mysql_cpu: \"45\"\n#   mysql_cpu_critical: \"50\"\n"
        "groups: []\n",
        encoding="utf-8")
    result = gate.run_check(prose_files=[str(f)])
    assert not any("membership" in e for e in result["errors"]), result


# ── #3832: a change to the built-in table is announced as breaking ─────────

def _fragment(entry: str, breaking: str = "breaking: true\n") -> str:
    return (f"---\nsection: Changed\ntopic: x\nissues: []\n{breaking}"
            f"created: 2026-12-27T00:00:00+00:00\n---\n{entry}")


def _announce_dirs(tmp_path, fragment: str | None, changelog: str = ""):
    frag = tmp_path / "changelog.d"
    frag.mkdir()
    (frag / "README.md").write_text(
        _fragment("- " + lib.builtin_layer_digest(lib.load_registry())),
        encoding="utf-8")  # the README never counts, whatever it says
    if fragment is not None:
        (frag / "3832-x.md").write_text(fragment, encoding="utf-8")
    cl = tmp_path / "CHANGELOG.md"
    cl.write_text(changelog, encoding="utf-8")
    return str(frag), str(cl)


def _digest(doc=None):
    return lib.builtin_layer_digest(doc or lib.load_registry())


def test_builtin_digest_unannounced_is_an_error(tmp_path):
    paths = _announce_dirs(tmp_path, None)
    result = gate.run_check(changelog_paths=paths)
    assert any(e.startswith("unannounced:") and _digest() in e for e in result["errors"]), result


def test_builtin_digest_needs_the_breaking_key(tmp_path):
    paths = _announce_dirs(tmp_path, _fragment(f"- ⚠️ breaking {_digest()}\n", "breaking: false\n"))
    result = gate.run_check(changelog_paths=paths)
    assert any(e.startswith("unannounced:") for e in result["errors"]), result


def test_builtin_digest_announced_by_a_breaking_fragment(tmp_path):
    paths = _announce_dirs(tmp_path, _fragment(f"- **x** digest `{_digest()}`\n"))
    result = gate.run_check(changelog_paths=paths)
    assert not any(e.startswith("unannounced:") for e in result["errors"]), result


def test_builtin_digest_announced_by_the_released_changelog(tmp_path):
    paths = _announce_dirs(tmp_path, None, changelog=(
        f"<!-- latest-release: v2027.1.0; builtin-thresholds: {_digest()} -->\n"))
    result = gate.run_check(changelog_paths=paths)
    assert not any(e.startswith("unannounced:") for e in result["errors"]), result


def test_builtin_digest_in_the_changelog_text_is_no_announcement(tmp_path):
    paths = _announce_dirs(tmp_path, None, changelog=f"## v2027.1.0\n- table {_digest()}\n")
    result = gate.run_check(changelog_paths=paths)
    assert any(e.startswith("unannounced:") for e in result["errors"]), result


def test_a_new_table_is_not_announced_by_the_old_fragment(tmp_path):
    """The digest binds the fragment to one table: change a default-armed
    value and the fragment naming the old digest no longer counts."""
    old = _digest()
    paths = _announce_dirs(tmp_path, _fragment(f"- **x** {old}\n"))
    doc = lib.load_registry()
    key = next(k for k, e in doc["keys"].items() if lib.is_chart_armed(e))
    doc["keys"][key]["value"] = float(doc["keys"][key]["value"]) + 1
    assert _digest(doc) != old
    assert gate.check_builtin_digest_announced(doc, *paths) is not None
    assert gate.check_builtin_digest_announced(lib.load_registry(), *paths) is None


def test_live_repo_announces_its_builtin_digest():
    assert gate.check_builtin_digest_announced(lib.load_registry()) is None


# ── no key waits for a ratio form (#1320) ──────────────────────────────────

def test_ratio_pending_is_not_a_portability_state(tmp_path):
    """`ratio_pending` meant "the fix is a ratio form, not written yet". #1320
    settled every key that held it: the share of a limit the server reports
    is its own alert that needs no value (OracleHighSessionUtilization,
    MongoDBConnectionSaturation, RedisConnectionSaturation,
    RedisMemoryNearMaxmemory), or the exporter serves no limit
    (clickhouse_active_connections, rabbitmq_connections), and the absolute
    key is `site_specific`. A registry entry still spelling it is refused by
    the gate (the state list here and the schema's enum both reject it)."""
    assert lib.PORTABILITY_STATES == ("portable", "site_specific")

    def relabel(doc):
        doc["keys"]["redis_memory_used_bytes"]["portability"] = "ratio_pending"
    result = gate.run_check(registry_path=_write_registry_variant(tmp_path, relabel))
    assert any("ratio_pending" in e for e in result["errors"]), result


# ── the pre-commit hook fires on every file --regen writes (#4346) ─────────

def _hook_files_regex():
    import re
    cfg = load_precommit(REPO_ROOT / ".pre-commit-config.yaml")
    hooks = [h for repo in cfg["repos"] for h in repo["hooks"]
             if h["id"] == "threshold-registry-check"]
    assert len(hooks) == 1, hooks
    return re.compile(hooks[0]["files"])


def test_the_hook_files_pattern_matches_every_file_regen_writes():
    """`files:` of the threshold-registry-check hook is a second, hand-written
    list. It is read against the one list of what `--regen` writes — `GENERATED_FILES` and the spliced `surface_specs` —
    so a generated table added there and not to `files:` turns this red
    (two Go tables and the digest promtool test were missing before #4346)."""
    import os
    rx = _hook_files_regex()
    paths = lib.generated_file_paths()
    paths += [spec["path"] for spec in lib.surface_specs(lib.load_registry())]
    assert len(lib.generated_file_paths()) == len(lib.GENERATED_FILES) >= 7
    rels = {os.path.relpath(p, REPO_ROOT).replace(os.sep, "/") for p in paths}
    missing = sorted(r for r in rels if not rx.match(r))
    assert not missing, (
        "the threshold-registry-check hook does not fire when these files change; "
        f"add them to its `files:` in .pre-commit-config.yaml: {missing}")


# ── 5. the pack catalog against the shipped packs and the registry ───────────

def _catalog_variant(tmp_path, mutate):
    import yaml
    real = REPO_ROOT / "rule-packs" / "pack-catalog.yaml"
    doc = yaml.safe_load(real.read_text(encoding="utf-8"))
    mutate(doc)
    p = tmp_path / "pack-catalog.yaml"
    p.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return str(p)


def test_the_committed_catalog_holds():
    assert gate.pack_catalog_problems(lib.load_registry()) == []


def test_a_shipped_pack_missing_from_the_catalog_is_named(tmp_path):
    path = _catalog_variant(tmp_path, lambda d: d["packs"].pop("redis"))
    problems = gate.pack_catalog_problems(lib.load_registry(), catalog_path=path)
    assert any("'redis' ships but has no entry" in p for p in problems), problems
    assert any("registry's pack 'redis' is not in the catalog" in p for p in problems), problems


def test_a_catalog_pack_with_no_rule_file_is_named(tmp_path):
    def add(d):
        d["packs"]["ghost"] = {"label": "Ghost", "category": "database",
                               "exporter_short": "ghost_exporter",
                               "exporter_docs": {"ghost_exporter": "https://example.com/ghost"}}
    problems = gate.pack_catalog_problems(
        lib.load_registry(), catalog_path=_catalog_variant(tmp_path, add))
    assert problems == ["pack-catalog: 'ghost' has an entry but no shipped rule pack "
                        "file (rule-pack-ghost.yaml)"]


def test_an_unknown_field_fails_the_schema(tmp_path):
    path = _catalog_variant(tmp_path, lambda d: d["packs"]["redis"].update(colour="red"))
    problems = gate.pack_catalog_problems(lib.load_registry(), catalog_path=path)
    assert any(p.startswith("pack-catalog: schema: packs/redis:") for p in problems), problems


def test_a_suggestion_of_no_pack_is_refused(tmp_path):
    path = _catalog_variant(tmp_path, lambda d: d["packs"]["jvm"].update(
        suggests=["nosuchpack"], suggest_reason={"en": "x", "zh": "x"}))
    problems = gate.pack_catalog_problems(lib.load_registry(), catalog_path=path)
    assert any("nosuchpack" in p for p in problems), problems


def test_a_platform_pack_that_is_not_required_is_named(tmp_path):
    path = _catalog_variant(tmp_path, lambda d: d["packs"]["platform"].pop("required"))
    problems = gate.pack_catalog_problems(lib.load_registry(), catalog_path=path)
    assert "pack-catalog: the platform pack 'platform' must be `required: true`" in problems


def test_a_pack_name_no_file_can_carry_is_named_not_a_crash(tmp_path):
    """A catalog pack whose name holds a path separator is a violation the
    gate lists with the rest, not a ValueError out of RULE_PACKS.file_name."""
    def add(d):
        d["packs"]["bad/name"] = {"label": "Bad", "category": "database",
                                  "exporter_short": "bad_exporter",
                                  "exporter_docs": {"bad_exporter": "https://example.com/bad"}}
    problems = gate.pack_catalog_problems(
        lib.load_registry(), catalog_path=_catalog_variant(tmp_path, add))
    assert any("'bad/name' has an entry but no shipped rule pack file" in p
               for p in problems), problems


def test_a_catalog_that_does_not_parse_is_a_violation_not_a_crash(tmp_path):
    """A key written twice: run_check reports it (rc 1 in --ci), and the
    RULE_PACKS module step that reads the same catalog does not crash it."""
    real = (REPO_ROOT / "rule-packs" / "pack-catalog.yaml").read_text(encoding="utf-8")
    p = tmp_path / "pack-catalog.yaml"
    p.write_text(real + "\ncategories: {}\n", encoding="utf-8")
    errors = gate.run_check(catalog_path=str(p))["errors"]
    assert any(e.startswith("pack-catalog:") and "unparseable" in e for e in errors), errors
    assert any("RULE_PACKS module cannot be rendered" in e for e in errors), errors


def test_unknown_fields_of_mixed_key_types_are_a_value_error():
    import _lib_pack_catalog
    doc = {"categories": {"database": {"en": "D", "zh": "D"}},
           "packs": {"x": {"label": "X", "category": "database",
                           "exporter_short": "x", 1: "v", "typo": True}}}
    with pytest.raises(ValueError, match="unknown fields"):
        _lib_pack_catalog.parse_pack_catalog(doc)


# ── 5b. alert_prefix and job_names (#4989 PR-B2) ─────────────────────────────

def test_a_pack_with_unset_notice_keys_and_no_alert_prefix_is_named(tmp_path):
    """Its <prefix>ThresholdNotConfigured alert is named from alert_prefix:
    without one the alert generator would have no name to write."""
    assert "redis" in set(lib.unset_notice_keys(lib.load_registry()).values())
    path = _catalog_variant(tmp_path, lambda d: d["packs"]["redis"].pop("alert_prefix"))
    problems = gate.pack_catalog_problems(lib.load_registry(), catalog_path=path)
    assert any("'redis' has unset-notice keys" in p and "alert_prefix" in p
               for p in problems), problems


def test_a_job_name_in_two_packs_is_refused(tmp_path):
    """blind_spot_discovery maps a job to ONE kind: a name in two packs'
    job_names would be answered by whichever pack comes first."""
    path = _catalog_variant(tmp_path, lambda d: d["packs"]["redis"]["job_names"].append("mysql"))
    problems = gate.pack_catalog_problems(lib.load_registry(), catalog_path=path)
    assert any("'mysql'" in p and "packs.mariadb.job_names" in p
               and "packs.redis.job_names" in p for p in problems), problems


def test_job_names_on_a_pack_that_is_no_exporter_kind_are_named(tmp_path):
    """kubernetes has no registry presence: a tenant cannot declare it, so a
    job mapped to it could never be a blind spot or covered."""
    path = _catalog_variant(tmp_path, lambda d: d["packs"]["kubernetes"].update(
        job_names=["kube-state-metrics"]))
    problems = gate.pack_catalog_problems(lib.load_registry(), catalog_path=path)
    assert any("'kubernetes' writes `job_names:` but is no exporter kind" in p
               for p in problems), problems


@pytest.mark.parametrize("bad", [["MySQL"], [], ["my sql"], ["mysql", "mysql"]])
def test_a_malformed_job_names_list_is_refused(bad):
    import _lib_pack_catalog
    doc = {"categories": {"database": {"en": "D", "zh": "D"}},
           "packs": {"x": {"label": "X", "category": "database",
                           "exporter_short": "x", "job_names": bad,
                           "exporter_docs": {"x": "https://example.com/x"}}}}
    with pytest.raises(ValueError, match="job_names"):
        _lib_pack_catalog.parse_pack_catalog(doc)


@pytest.mark.parametrize("short, docs", [
    ("x", None), ("x", {}), ("x", ["https://example.com/x"]), ("x", {"x": "http://example.com/x"}),
    ("x", {"": "https://example.com/x"}), ("threshold-exporter", {"x": "https://example.com/x"}),
])
def test_exporter_docs_is_written_where_a_pack_reads_someone_elses_exporter(short, docs):
    """The README's exporter table is generated from it: a pack without one
    would drop out of the table without a word."""
    import _lib_pack_catalog
    entry = {"label": "X", "category": "database", "exporter_short": short}
    if docs is not None:
        entry["exporter_docs"] = docs
    doc = {"categories": {"database": {"en": "D", "zh": "D"}}, "packs": {"x": entry}}
    with pytest.raises(ValueError, match="exporter_docs"):
        _lib_pack_catalog.parse_pack_catalog(doc)


def test_the_job_kind_map_keeps_catalog_order():
    """The generated map is in pack order, then each pack's job_names as
    written, so a reordered catalog regenerates the module deterministically
    (which kind a job maps to does not depend on it: blind_spot_discovery
    takes the job name's first known segment)."""
    import _lib_pack_catalog
    doc = {"categories": {"database": {"en": "D", "zh": "D"}},
           "packs": {"b": {"label": "B", "category": "database", "exporter_short": "b",
                           "exporter_docs": {"b": "https://example.com/b"},
                           "job_names": ["bb", "b"]},
                     "a": {"label": "A", "category": "database", "exporter_short": "a",
                           "exporter_docs": {"a": "https://example.com/a"},
                           "job_names": ["a"]}}}
    catalog = _lib_pack_catalog.parse_pack_catalog(doc)
    assert list(_lib_pack_catalog.job_kind_map(catalog).items()) == [
        ("bb", "b"), ("b", "b"), ("a", "a")]


def test_a_rule_pack_group_change_is_a_stale_module():
    """SHIPPED_METRIC_GROUPS / SHIPPED_RULE_GROUPS are rendered from the rule
    packs: a renamed group leaves the committed module stale."""
    doc = lib.load_registry()
    metric_groups, rule_groups = lib.shipped_rule_groups()
    assert lib.check_rule_packs_module(doc) is None
    assert lib.check_rule_packs_module(
        doc, rule_groups=(metric_groups | {"renamed_group"}, rule_groups)) is not None
    assert lib.check_rule_packs_module(
        doc, rule_groups=(metric_groups, rule_groups - {"tenant-liveness"})) is not None
