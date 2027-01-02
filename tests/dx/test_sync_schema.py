"""Tests for sync_schema.py — the reserved `_` key lists generated from the one
registry, components/threshold-exporter/app/pkg/config/reserved_keys.json
(ADR-205 §2).

`TestCommittedFilesAreGenerated` IS the CI gate: the Python constants, Go's
reserved_keys_gen.go and the two schemas' `_` keys must be exactly what the
registry generates, so a key added in one place only fails CI. (Before the
registry, three hand-kept copies were held together by a Python↔Go parity
test and a Schema↔Go test; generation replaces both.)

Whether the registry says what the readers actually do is measured by
tests/shared/test_reserved_key_probes.py, not here.
"""
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

import sync_schema as ss

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TOOL = os.path.join(_REPO, "scripts", "tools", "dx", "sync_schema.py")
_TARGETS = (ss.PY_REL, ss.GO_REL, ss.MULTILINE_GO_REL, ss.TENANT_SCHEMA_REL, ss.PLATFORM_SCHEMA_REL, ss.PORTAL_REL,
            *ss.DOC_RELS.values())

pytestmark = pytest.mark.skipif(
    not os.path.isfile(os.path.join(_REPO, ss.REGISTRY_REL)),
    reason="the registry is not in this checkout (Python-only tree)")


def _registry():
    with open(os.path.join(_REPO, ss.REGISTRY_REL), encoding="utf-8") as f:
        return json.load(f)


def _copy_tree(tmp_path, registry=None):
    """The registry and the generated files under *tmp_path*."""
    for rel in (ss.REGISTRY_REL, ss.PROFILES_SCHEMA_REL, *_TARGETS):
        dst = tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(os.path.join(_REPO, rel), dst)
    if registry is not None:
        (tmp_path / ss.REGISTRY_REL).write_text(json.dumps(registry), encoding="utf-8")
    return tmp_path


def _cli(*args):
    return subprocess.run([sys.executable, _TOOL, *args], cwd=_REPO, capture_output=True,
                          text=True, encoding="utf-8", timeout=120)


def _read(root, rel):
    return (root / rel).read_text(encoding="utf-8")


class TestCommittedFilesAreGenerated:
    def test_nothing_is_stale(self):
        assert ss.run(_REPO, os.path.join(_REPO, ss.REGISTRY_REL), update=False) == []

    def test_check_passes_on_the_repo(self):
        p = _cli("--check")
        assert p.returncode == 0, p.stdout + p.stderr

    def test_the_imported_constants_are_the_registry_s(self):
        import _lib_constants as c
        d = ss.derive(ss.load_registry(os.path.join(_REPO, ss.REGISTRY_REL)))
        assert sorted(c.VALID_RESERVED_KEYS) == d["reserved_keys"]
        assert list(c.VALID_RESERVED_PREFIXES) == d["reserved_prefixes"]
        assert sorted(c.TENANT_ROUTING_KEYS) == d["tenant_routing_keys"]
        assert sorted(c.PLATFORM_ROUTING_KEYS) == d["platform_routing_keys"]
        assert sorted(c.TOP_LEVEL_READ_ELSEWHERE) == d["top_level_read_elsewhere"]
        assert c.RETIRED_RESERVED_KEYS == d["retired"]


class TestMultilineMarks:
    """#4682: Go's list of fields that may hold more than one line follows the schema's
    `x-multiline` marks."""

    def test_a_removed_mark_is_stale_then_gone_from_go(self, tmp_path):
        root = _copy_tree(tmp_path)
        schema = root / ss.TENANT_SCHEMA_REL
        text = schema.read_text(encoding="utf-8")
        assert text.count('"cert": { "x-multiline": true, ') == 1
        schema.write_text(text.replace('"cert": { "x-multiline": true, ', '"cert": { '), encoding="utf-8")
        check = _cli("--root", str(root), "--check")
        assert check.returncode == 1 and check.stdout == f"STALE: {ss.MULTILINE_GO_REL}\n", check.stdout
        assert _cli("--root", str(root), "--update").returncode == 0
        go = _read(root, ss.MULTILINE_GO_REL)
        assert "tls_config/cert" not in go and "tls_config/ca" in go

    def test_a_mark_no_document_reaches_is_an_error(self, tmp_path):
        root = _copy_tree(tmp_path)
        schema = root / ss.TENANT_SCHEMA_REL
        doc = json.loads(schema.read_text(encoding="utf-8"))
        doc["definitions"]["orphan"] = {"properties": {"x": {"x-multiline": True}}}
        schema.write_text(json.dumps(doc, indent=2), encoding="utf-8")
        p = _cli("--root", str(root), "--check")
        assert p.returncode == 2 and "no conf.d document path reaches" in p.stderr, p.stderr


class TestCheckAndUpdate:
    # A hand edit --update can undo byte for byte. (Renaming a schema
    # property cannot be undone: the stub that replaces it has no body.)
    @pytest.mark.parametrize("rel,old,new", [
        (ss.PY_REL, '"_silent_mode",', '"_silent_mod",'),
        (ss.GO_REL, '"_silent_mode",', '"_silent_mod",'),
        (ss.TENANT_SCHEMA_REL, "_routing_profile|_severity_dedup", "_routing_profile"),
        (ss.PLATFORM_SCHEMA_REL, '"^_state_"', '"^_stat_"'),
        (ss.PORTAL_REL, '"_silent_mode"', '"_silent_mod"'),
        (ss.DOC_RELS["zh"], "| `_silent_mode` |", "| `_silent_mod` |"),
        (ss.DOC_RELS["en"], "| `_silent_mode` |", "| `_silent_mod` |"),
    ])
    def test_a_hand_edit_is_stale_and_update_restores_it(self, tmp_path, rel, old, new):
        root = _copy_tree(tmp_path)
        good = _read(root, rel)
        bad = good.replace(old, new, 1)
        assert bad != good, rel
        (root / rel).write_text(bad, encoding="utf-8")
        check = _cli("--root", str(root), "--check")
        assert check.returncode == 1 and f"STALE: {rel}" in check.stdout, check.stdout
        upd = _cli("--root", str(root), "--update")
        assert upd.returncode == 0 and f"UPDATED: {rel}" in upd.stdout, upd.stdout + upd.stderr
        assert _read(root, rel) == good
        assert _cli("--root", str(root), "--check").returncode == 0

    @pytest.mark.parametrize("rel", [ss.GO_REL, ss.PORTAL_REL])
    def test_a_missing_whole_file_target_is_written(self, tmp_path, rel):
        root = _copy_tree(tmp_path)
        (root / rel).unlink()
        assert _cli("--root", str(root), "--check").returncode == 1
        assert _cli("--root", str(root), "--update").returncode == 0
        assert _read(root, rel) == open(os.path.join(_REPO, rel), encoding="utf-8").read()

    def test_without_check_stale_is_reported_but_rc_0(self, tmp_path):
        root = _copy_tree(tmp_path)
        (root / ss.GO_REL).write_text("package config\n", encoding="utf-8")
        p = _cli("--root", str(root))
        assert p.returncode == 0 and f"STALE: {ss.GO_REL}" in p.stdout

    # #3981: the target is compared as it is on disk. A CRLF copy is not
    # what the generator writes; read through newline translation it looked
    # identical, so `--check` passed and `--update` left it CRLF.
    # A bare-CR copy too: the renderer is handed the text universal-newline
    # reading gave it, not a splice that finds no "\n" (a ValueError).
    @pytest.mark.parametrize("ending", [b"\r\n", b"\r"], ids=["crlf", "cr"])
    @pytest.mark.parametrize("rel", _TARGETS)
    def test_a_crlf_copy_is_stale_and_update_writes_it_lf(self, tmp_path, rel, ending):
        root = _copy_tree(tmp_path)
        lf = (root / rel).read_bytes()
        assert b"\r" not in lf and b"\n" in lf, rel
        (root / rel).write_bytes(lf.replace(b"\n", ending))
        check = _cli("--root", str(root), "--check")
        assert check.returncode == 1 and f"STALE: {rel}" in check.stdout, check.stdout
        assert _cli("--root", str(root), "--update").returncode == 0
        assert (root / rel).read_bytes() == lf, rel
        assert _cli("--root", str(root), "--check").returncode == 0

    @pytest.mark.parametrize("rel", _TARGETS)
    def test_one_update_settles_a_cr_cr_lf_ending(self, tmp_path, rel):
        root = _copy_tree(tmp_path)
        lf = (root / rel).read_bytes()
        (root / rel).write_bytes(lf.replace(b"\n", b"\r\r\n", 1))
        assert _cli("--root", str(root), "--update").returncode == 0
        assert b"\r" not in (root / rel).read_bytes(), rel
        assert _cli("--root", str(root), "--check").returncode == 0


class TestANewKeyReachesEveryCopy:
    """Adding one key to the registry is the whole change: every copy follows."""

    def _with(self, tmp_path, name, entry):
        reg = _registry()
        reg["keys"][name] = entry
        root = _copy_tree(tmp_path, reg)
        assert _cli("--root", str(root), "--update").returncode == 0
        return root

    def test_a_tenant_key(self, tmp_path):
        root = self._with(tmp_path, "_probe_key", {
            "read_by": {"exporter": ["tenant"]}, "description": "probe",
            "value": {"shape": "scalar"}})
        assert '"_probe_key",' in _read(root, ss.PY_REL)
        assert '"_probe_key",' in _read(root, ss.GO_REL)
        tenant = json.loads(_read(root, ss.TENANT_SCHEMA_REL))["definitions"]["tenantConfig"]
        assert tenant["properties"]["_probe_key"] == {"description": "probe"}
        assert re.search(tenant["propertyNames"]["pattern"], "_probe_key")
        platform = json.loads(_read(root, ss.PLATFORM_SCHEMA_REL))
        assert platform["properties"]["_probe_key"] == {"description": "probe"}
        assert "_probe_key" in json.loads(_read(root, ss.PORTAL_REL))["reserved_keys"]
        for lang, rel in ss.DOC_RELS.items():
            assert f"| `_probe_key` | probe | {ss.DOC_WORDS[lang][False]} |" in _read(root, rel)

    def test_a_platform_top_key_is_not_a_tenant_key(self, tmp_path):
        root = self._with(tmp_path, "_probe_top", {
            "read_by": {"generator": ["platform_top"]}, "description": "probe"})
        py = _read(root, ss.PY_REL)
        top = py[py.index("TOP_LEVEL_READ_ELSEWHERE: Final"):py.index("RETIRED_RESERVED_KEYS: Final")]
        assert '"_probe_top"' in top
        tenant_keys = py[py.index("VALID_RESERVED_KEYS: Final"):py.index("VALID_RESERVED_PREFIXES: Final")]
        assert '"_probe_top"' not in tenant_keys  # not a reserved tenant key
        tenant = json.loads(_read(root, ss.TENANT_SCHEMA_REL))["definitions"]["tenantConfig"]
        assert "_probe_top" not in tenant["properties"]
        assert not re.search(tenant["propertyNames"]["pattern"], "_probe_top")
        assert "_probe_top" in json.loads(_read(root, ss.PLATFORM_SCHEMA_REL))["properties"]
        assert "_probe_top" not in json.loads(_read(root, ss.PORTAL_REL))["reserved_keys"]
        for lang, rel in ss.DOC_RELS.items():
            text = _read(root, rel)
            assert text.index("| `_probe_top` | probe |") > text.index(ss.DOC_WORDS[lang]["platform"])

    def test_removing_a_key_removes_it_and_keeps_every_other_byte(self, tmp_path):
        reg = _registry()
        del reg["keys"]["_expected_exporters"]
        root = _copy_tree(tmp_path, reg)
        assert _cli("--root", str(root), "--update").returncode == 0
        for rel in (ss.TENANT_SCHEMA_REL, ss.PLATFORM_SCHEMA_REL):
            before = open(os.path.join(_REPO, rel), encoding="utf-8").read()
            after = _read(root, rel)
            assert "_expected_exporters" not in json.dumps(json.loads(after).get("properties", {})) or \
                rel == ss.TENANT_SCHEMA_REL
            # Only the removed member (and the pattern) changed.
            assert len(before) - len(after) < 2000, rel
        tenant = json.loads(_read(root, ss.TENANT_SCHEMA_REL))["definitions"]["tenantConfig"]
        assert "_expected_exporters" not in tenant["properties"]
        assert not re.search(tenant["propertyNames"]["pattern"], "_expected_exporters")

    def test_update_is_idempotent(self, tmp_path):
        root = self._with(tmp_path, "_probe_key", {
            "read_by": {"exporter": ["tenant"]}, "description": "probe",
            "value": {"shape": "scalar"}})
        snap = {rel: _read(root, rel) for rel in _TARGETS}
        assert _cli("--root", str(root), "--update").stdout.startswith("OK")
        assert {rel: _read(root, rel) for rel in _TARGETS} == snap


class TestThePortalCopy:
    """The portal's reserved-keys.json admits exactly what the tenant schema's
    propertyNames admits (#3227): the portal validator and the schema judge a
    tenant's `_` keys alike."""

    def _admits_portal(self, key):
        doc = json.loads(open(os.path.join(_REPO, ss.PORTAL_REL), encoding="utf-8").read())
        return key in doc["reserved_keys"] or any(key.startswith(p) for p in doc["open_prefixes"])

    def _admits_schema(self, key):
        tc = json.loads(open(os.path.join(_REPO, ss.TENANT_SCHEMA_REL), encoding="utf-8").read())
        return re.search(tc["definitions"]["tenantConfig"]["propertyNames"]["pattern"], key) is not None

    def test_same_verdict_as_the_schema(self):
        reg = _registry()
        probes = (set(reg["keys"]) | set(reg["retired"]) | set(reg["prefixes"])
                  | {p + "x" for p in reg["prefixes"]}
                  | {"_domain_policy", "_instance_mapping", "_routing_x", "_silentmode"})
        for key in sorted(probes):
            assert self._admits_portal(key) == self._admits_schema(key), key


class TestTheClosedUnderscoreNamespace:
    """tenantConfig.propertyNames: a `_` key is one a reader reads, or a typo."""

    def _pattern(self):
        tc = json.loads(open(os.path.join(_REPO, ss.TENANT_SCHEMA_REL), encoding="utf-8").read())
        return tc["definitions"]["tenantConfig"]["propertyNames"]["pattern"]

    @pytest.mark.parametrize("key", [
        "cpu", "mysql_connections", 'redis_db_keys{db="db2"}', "_silent_mode",
        "_routing", "_routing_profile", "_custom_alerts", "_metadata", "_profile",
        "_expected_exporters", "_severity_dedup", "_state_maintenance", "_state_custom_x",
    ])
    def test_accepts_what_a_reader_reads(self, key):
        assert re.search(self._pattern(), key), key

    @pytest.mark.parametrize("key", [
        "_routng", "_silense_mode", "_routing_profle", "_routing_defaults",
        "_routing_enforced", "_policies", "_domain_policy", "_", "_silent_mode_x",
        "_metadata2", "_routing_receiver_type", "_namespaces",
    ])
    def test_rejects_what_nothing_reads_in_a_tenant(self, key):
        assert not re.search(self._pattern(), key), key


class TestRegistryShape:
    """A malformed registry is refused (rc 2), never half-generated."""

    @pytest.mark.parametrize("mutate,needle", [
        (lambda r: r["keys"]["_silent_mode"]["read_by"].update({"exporter": ["tenants"]}),
         "read_by.exporter"),
        (lambda r: r["keys"]["_silent_mode"]["read_by"].update({"exportr": ["tenant"]}),
         "unknown reader"),
        (lambda r: r["keys"]["_silent_mode"].update({"read_by": {}}), "belongs under retired"),
        (lambda r: r["keys"]["_silent_mode"].pop("description"), "description"),
        (lambda r: r["keys"].update({"silent": r["keys"]["_silent_mode"]}), "must start with '_'"),
        (lambda r: r["retired"].update({"_silent_mode": "x"}), "retired._silent_mode"),
        (lambda r: r["keys"]["_silent_mode"].update({"readers": {}}), "allowed fields"),
        (lambda r: r.update({"extra": 1}), "top-level keys"),
        (lambda r: r["layers"].pop("profile"), "layers must be"),
        # value / batch (#3227)
        (lambda r: r["keys"]["_silent_mode"]["value"].update({"shape": "string"}),
         "keys._silent_mode.value.shape"),
        (lambda r: r["keys"]["_silent_mode"]["value"].pop("shape"), "keys._silent_mode.value.shape"),
        (lambda r: r["keys"]["_silent_mode"]["value"].update({"enum": ["all"]}),
         "keys._silent_mode.value: allowed fields"),
        (lambda r: r["keys"]["_silent_mode"].update({"value": "scalar"}),
         "keys._silent_mode.value: allowed fields"),
        (lambda r: r["keys"]["_silent_mode"].pop("value"), "needs value.shape"),
        (lambda r: r["keys"]["_silent_mode"].update({"value": None}),
         "keys._silent_mode.value: allowed fields"),
        (lambda r: r["keys"]["_policies"].update({"batch": None}),
         "keys._policies.batch: allowed fields"),
        (lambda r: r["keys"]["_silent_mode"]["value"].update({"check": ""}),
         "keys._silent_mode.value.check: must be a non-empty string"),
        (lambda r: r["keys"]["_profile"]["value"].update({"refers_to": "profiles"}),
         "keys._profile.value.refers_to"),
        (lambda r: r["keys"]["_routing"]["batch"].update({"set": True}),
         "keys._routing.batch: allowed fields"),
        (lambda r: r["keys"]["_routing"]["batch"].update({"unset": "yes"}),
         "keys._routing.batch.unset: must be true"),
        (lambda r: r["keys"]["_profile"].update({"batch": {"unset": True}}),
         "keys._profile.batch.unset: _profile decides the tenant's scope"),
        (lambda r: r["keys"]["_metadata"].update({"batch": {"unset": True}}),
         "keys._metadata.batch.unset: _metadata decides the tenant's scope"),
        (lambda r: r["prefixes"]["_state_"].update({"batch": {"unset": True}}),
         "prefixes._state_: allowed fields are read_by, description, doc, note, value"),
        # #3620: a prefix's value carries `check` alone, under the keys' rule.
        (lambda r: r["prefixes"]["_state_"].update({"value": {"shape": "scalar"}}),
         "prefixes._state_.value: a prefix's value carries check alone"),
        (lambda r: r["prefixes"]["_state_"].update({"value": {"check": "state_filter", "shape": "scalar"}}),
         "prefixes._state_.value: a prefix's value carries check alone"),
        (lambda r: r["prefixes"]["_state_"].update({"value": None}),
         "prefixes._state_.value: a prefix's value carries check alone"),
        (lambda r: r["prefixes"]["_state_"].update({"value": {"check": ""}}),
         "prefixes._state_.value.check: must be a non-empty string"),
        (lambda r: r["keys"]["_silent_mode"]["doc"].pop("en"),
         "keys._silent_mode.doc: must give exactly zh, en"),
        (lambda r: r["keys"]["_silent_mode"]["doc"].update({"en": "a | b"}),
         "keys._silent_mode.doc.en: must be one non-empty line without '|'"),
        (lambda r: r["keys"]["_silent_mode"]["doc"].update({"en": "a\rb"}),
         "keys._silent_mode.doc.en: must be one non-empty line without '|'"),
        (lambda r: r["keys"]["_silent_mode"]["doc"].update({"en": "a\n"}),
         "keys._silent_mode.doc.en: must be one non-empty line without '|'"),
    ])
    def test_refused(self, tmp_path, mutate, needle):
        reg = _registry()
        mutate(reg)
        root = _copy_tree(tmp_path, reg)
        p = _cli("--root", str(root), "--check")
        assert p.returncode == 2 and needle in p.stderr, p.stderr
        for rel in _TARGETS:
            assert _read(root, rel) == open(os.path.join(_REPO, rel), encoding="utf-8").read()

    def test_unreadable_registry_is_rc_2(self, tmp_path):
        root = _copy_tree(tmp_path)
        (root / ss.REGISTRY_REL).write_text("{", encoding="utf-8")
        p = _cli("--root", str(root), "--check")
        assert p.returncode == 2 and "cannot read" in p.stderr


def test_every_committed_key_has_a_purpose_in_both_languages():
    """Without `doc` the page falls back to the registry's English description,
    so a new key would put an untranslated paragraph into the Chinese table."""
    reg = _registry()
    entries = {**reg["keys"], **{p: e for p, e in reg["prefixes"].items() if e["read_by"]}}
    assert [k for k, e in entries.items() if "doc" not in e] == []


class TestValueAndBatchDerivations:
    """What tenant-api will read from the registry instead of its own lists
    (tenant-api internal/handler/body_validator.go unsetAllowedKeys, internal/handler/batch_common.go
    scopeMetadataKeys): derived, so a registry change moves them."""

    def test_the_committed_registry_gives_today_s_handler_lists(self):
        reg = ss.load_registry(os.path.join(_REPO, ss.REGISTRY_REL))
        assert ss.scope_metadata_keys(reg) == ["_profile"]
        assert ss.batch_unsettable_keys(reg) == ["_namespaces", "_routing", "_routing_receiver_type"]
        d = ss.derive(reg)
        assert d["scope_metadata_keys"] == ["_profile"]
        assert d["batch_unsettable"] == ["_namespaces", "_routing", "_routing_receiver_type"]
        # #3227: `_silent_mode` is judged by the exporter's reader at the
        # write gate (valueChecks in pkg/config/reserved_values.go).
        # #4097: `_expected_exporters` by the reading tenant_expected_exporter
        # is served from.
        # #4358: `_log_projection` by the log projection generator's reading.
        # #4391: `_partition_owners` by the reading da_partition_owner is served from.
        assert d["value_checks"] == {"_expected_exporters": "expected_exporters",
                                     "_log_projection": "log_projection",
                                     "_metadata": "metadata",
                                     "_partition_owners": "partition_owners",
                                     "_severity_dedup": "severity_dedup",
                                     "_silent_mode": "silent_mode"}
        # #3620: every `_state_<filter>` by the exporter's one state-value reading.
        assert d["prefix_value_checks"] == {"_state_": "state_filter"}

    def test_scope_follows_the_layers_the_exporter_reads_metadata_in(self):
        reg = _registry()
        reg["keys"]["_metadata"]["read_by"]["exporter"].remove("profile")
        assert ss.scope_metadata_keys(ss.check_registry(reg)) == []

    def test_a_retired_key_is_unsettable_without_saying_so(self):
        reg = _registry()
        reg["retired"]["_probe_old"] = "gone"
        assert "_probe_old" in ss.batch_unsettable_keys(ss.check_registry(reg))

    def test_the_tables_reach_the_go_file(self, tmp_path):
        reg = _registry()
        reg["keys"]["_custom_alerts"]["value"]["shape"] = "scalar"
        reg["keys"]["_silent_mode"]["value"]["check"] = "silent_mode"
        reg["keys"]["_metadata"]["read_by"]["exporter"].remove("profile")
        root = _copy_tree(tmp_path, reg)
        check = _cli("--root", str(root), "--check")
        assert check.returncode == 1 and f"STALE: {ss.GO_REL}" in check.stdout, check.stdout
        assert _cli("--root", str(root), "--update").returncode == 0
        go = _read(root, ss.GO_REL)
        assert '"_custom_alerts":      "scalar",' in go
        assert ('var reservedValueChecks = map[string]string{\n'
                '\t"_expected_exporters": "expected_exporters",\n\t"_log_projection":     "log_projection",\n'
                '\t"_metadata":           "metadata",\n\t"_partition_owners":   "partition_owners",\n'
                '\t"_severity_dedup":     "severity_dedup",\n\t"_silent_mode":        "silent_mode",\n}') in go
        assert 'var reservedPrefixValueChecks = map[string]string{\n\t"_state_": "state_filter",\n}' in go
        assert "var scopeMetadataKeys = []string{}\n" in go

    def test_a_prefix_check_reaches_the_go_file(self, tmp_path):
        reg = _registry()
        reg["prefixes"]["_state_"].pop("value")
        root = _copy_tree(tmp_path, reg)
        assert _cli("--root", str(root), "--update").returncode == 0
        assert "var reservedPrefixValueChecks = map[string]string{}\n" in _read(root, ss.GO_REL)


@pytest.mark.skipif(shutil.which("gofmt") is None, reason="gofmt not installed")
def test_the_generated_go_is_gofmt_clean(tmp_path):
    reg = _registry()
    reg["keys"]["_probe_key"] = {"read_by": {"exporter": ["tenant"]}, "description": "x",
                                 "value": {"shape": "scalar", "check": "probe"}}
    reg["keys"]["_silent_mode"]["value"]["check"] = "silent_mode"
    reg["retired"]["_probe_old"] = "a hint with `quotes` and \"double\" quotes"
    out = tmp_path / "gen.go"
    out.write_text(ss.render_go(ss.derive(ss.check_registry(reg))), encoding="utf-8")
    p = subprocess.run(["gofmt", "-l", str(out)], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    assert p.returncode == 0 and p.stdout == "", p.stdout + p.stderr
