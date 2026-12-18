"""The route generator against tests/shared/routing_policy_parity_matrix.json (#2280).

The route generator is the one judge of how a tenant's routing resolves
(`_routing_defaults` -> routing profile -> tenant `_routing`) and of which
receiver types an ADR-007 domain policy rejects (ADR-036 section 9). The
table began as a cross-language parity matrix: until ADR-036 step 3 (#2905)
two Go readers (`pkg/routingpolicy`, da-guard's routing checks) asserted it
too. Both were deleted with the Go routing code, and with them the gate that
kept a da-guard routing check from going before the generator was pinned
against it (`test_no_routing_check_is_go_only`, over the routing / threshold
planes of internal/guard/findingkind). What is left asserts the generator
only, against rows written for it: a regression table of the generator's
routing and policy verdicts, the Go columns kept as each row's reference.

What this half measures, per tree written to a tmp dir:

* `targets` — `load_tenant_tree(...).routing_configs[t]`: the main receiver,
  then `list_tenant_subroutes` (the generator's render order);
* `rejected_routes` — the `routes` entries `route_entry_matchers` rejects;
* `values_not_string` (#2431) — the strict ERROR lines for a routes match
  value / override alertname / metric_group that PyYAML does not read as a
  string (`_grar_validate.routing_values_not_string`), parsed back to fields;
* `group_by_invalid` (#2503) — the strict ERROR lines for a bad group_by
  element (`_grar_validate.routing_group_by_invalid`), parsed back to
  (field, kind);
* `enforced_group_by_invalid` (#2503, per tree) — the strict ERROR lines for
  a bad group_by element of the rendered `_routing_enforced` route(s)
  (`_grar_routes.enforced_group_by_problems`), parsed back to (field, kind)
  with the line's context (`_routing_enforced` / `_routing_enforced
  (<tenant>)`) in the field; the line names no file, so the file column is
  not compared;
* `policy` — the receiver-type lines `check_domain_policies` (strict) put in
  `schema_warnings`, parsed back to (domain, ref, constraint);
* `unknown_profile` — the `_routing_profile references unknown profile` WARN;
* `refused` (#2341) — the blocking WARN for a `_routing` that is neither a
  mapping nor a disabling string (`routing_not_mapping`) or for a tenant id
  the routing plane refuses (`invalid_tenant_id`; the `tenant_ids` table pins
  `_lib_validation.is_valid_tenant_id` itself);
* `escalation` (#2325) — the `require_critical_escalation` lines
  `check_domain_policies` (strict) put in `schema_warnings` (the non-compliance
  ERROR, one WARN per leaking destination, in render order), for the domains
  the generator's own reader (`_parse_config_files`) says require it (root
  policies only: no row carries the constraint in a subtree policy yet, and
  `_escalation` asserts on any line from a domain not listed here);
* `platform` — the generator's blocking `_routing_defaults.routes` WARN, its
  blocking non-mapping `_routing_defaults` WARN (#2341), its
  non-boolean `require_critical_escalation` line (#2325; since #2906 it
  refuses the whole tree in every mode — `domain_policy_unusable`, kind and
  field only; #3116: so does a `forbidden_receiver_types` /
  `allowed_receiver_types` entry that is not a receiver type), its
  strict "domain policy file could not be used" line (#2659: the whole file
  dropped — field `domain_policies` when that block is not a mapping, `""`
  when the file does not load, as da-guard names them) and
  (#2326) its routing-tree findings, `TenantTree.routing_tree_problems` —
  `routing_in_unread_location` (#2291) and `routing_profiles_unusable`
  included since #2904, when the generator took both over from da-guard;
* `route_findings` (#2904, per tree) — the generator's own findings document
  (`--validate --strict --findings-json`) rows [tenant, kind, field] for the
  `route_finding_kinds` (receiver contract, override matcher, dead
  overrides), against da-guard's findings of the same kinds; a tree's
  `route_findings_python_differs` replaces the Go rows where they disagree,
  with the reason;
* `go_severity` (#2904) — every generator finding of a kind da-guard reported
  as an error is in force under `--validate --strict` (never looser than
  da-guard was).

A cell's `python_differs` replaces the Go value where the YAML readers
disagreed (see the matrix `_comment`): `targets`, `policy`, `rejected_routes`,
`group_by_invalid` and `refused` are asserted against it here. A tree
the generator refuses whole because a tenant file cannot be read
(`tenant_file_errors`, #1460: rc 1, nothing rendered) is one only through
that: every tenant's `python_differs.refused` is `tenant_file_unreadable`.
"""
from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

import jsonschema
import pytest

#: The route generator's reader, called in process: a judge's
#: (`judging_run`, #3206).
pytestmark = pytest.mark.usefixtures("judging_run")

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "tools"))
sys.path.insert(0, str(REPO_ROOT / "scripts" / "tools" / "ops"))
from _grar_merge import FINDING_KINDS  # noqa: E402
from _grar_parse import BLOCKING_TREE_KINDS, _parse_config_files, load_tenant_tree  # noqa: E402
from _grar_validate import list_tenant_subroutes, route_entry_matchers  # noqa: E402
from _lib_validation import is_valid_tenant_id, shown_key  # noqa: E402
import generate_alertmanager_routes as gar  # noqa: E402

MATRIX = json.loads((Path(__file__).parent / "routing_policy_parity_matrix.json")
                    .read_text(encoding="utf-8"))

# Exact key sets: a misspelt key read as absent would turn a row into one
# that tests nothing while staying green.
TOP_KEYS = {"_comment", "blocking_kinds", "route_finding_kinds", "go_severity", "tenant_ids",
            "trees"}
TREE_KEYS = {"name", "files", "platform", "expect", "enforced_group_by_invalid", "route_findings",
             "route_findings_python_differs"}
PLATFORM_KINDS = {"routing_defaults_routes_ignored", "routing_in_unread_location",
                  "domain_policy_unusable",
                  # #2326: the hierarchical routing plane's tree findings.
                  "routing_enforced_below_root", "routing_defaults_null_below_root",
                  "routing_profile_duplicate", "duplicate_tenant",
                  "domain_policy_out_of_scope",
                  # #2341: a `_routing_defaults` that is not a mapping.
                  "routing_defaults_not_mapping",
                  # #2960: a key in a profile / `_routing_defaults` /
                  # `_routing_enforced` the generator does not read.
                  "routing_key_ignored",
                  # #2989: a `_routing_enforced.match` that is not a list.
                  "routing_enforced_match_invalid",
                  # #4368: a matcher of the enforced block in force on
                  # da_migrated (a warning that never blocks).
                  "routing_enforced_match_migrated",
                  # #4927: one on alert_source still written for tenant
                  # alerts without the label (a warning that never blocks).
                  "routing_enforced_match_alert_source",
                  # #2904: a `routing_profiles:` block that is not a mapping.
                  "routing_profiles_unusable",
                  # #2906: a defaults carrier the directory's selection passed
                  # over (no field: the whole file is not read).
                  "unselected_defaults_carrier"}
ROUTE_FINDING_KINDS = set(MATRIX["route_finding_kinds"])
GO_SEVERITY = MATRIX["go_severity"]
EXPECT_KEYS = {"targets", "policy", "rejected_routes", "values_not_string",
               "group_by_invalid", "unknown_profile",
               "python_differs", "escalation", "refused"}
REFUSED_KINDS = {"routing_not_mapping", "invalid_tenant_id"}
GROUP_BY_KINDS = {"not_string", "empty", "duplicate", "wildcard_mixed"}
ESCALATION_KEYS = {"verdict", "leaks"}
ESCALATION_VERDICTS = {"compliant", "violation"}
DIFFERS_KEYS = {"reason", "targets", "policy", "rejected_routes", "group_by_invalid", "refused"}
# The generator's refusals: the Go readers' kinds, and (python_differs only)
# a tenant file it cannot read, which refuses the whole tree.
DIFFERS_REFUSED_KINDS = REFUSED_KINDS | {"tenant_file_unreadable"}
CONSTRAINTS = {"forbidden_receiver_types", "allowed_receiver_types"}

# One receiver-type violation line of check_domain_policies. `ref` is absent
# for the tenant's main route; the parenthesised match text follows a sub-route.
_POLICY_LINE = re.compile(
    r"domain_policy '(?P<domain>[^']*)', tenant '(?P<tenant>[^']*)'"
    r"(?: (?P<ref>(?:override|routes)\[\d+\]) \(.*?\))?"
    r": receiver type '[^']*' (?P<kind>is forbidden|not in allowed types)")
# The blocking WARN _grar_parse records when it drops `_routing_defaults.routes`.
_DEFAULTS_ROUTES = re.compile(
    r"WARN: _routing_defaults in (?P<file>\S+): 'routes' is not supported here")
# #2431: the strict line for a matcher value PyYAML does not read as a string.
_NOT_STRING = re.compile(
    r"ERROR: tenant '(?P<tenant>[^']*)': (?P<field>\S+) must be a string, got ")
# #2503: the strict line for a bad group_by element; the wording after the
# field names the kind (_grar_validate.group_by_problem_text).
_GROUP_BY = re.compile(
    r"ERROR: tenant '(?P<tenant>[^']*)': (?P<field>\S*group_by\[\d+\]) "
    r"(?P<why>is an empty string|repeats label|is '\.\.\.' alongside|is .*?, not a string)")
# #2503: the same refusal for a `_routing_enforced` route; the context is
# `_routing_enforced` or, for the `{{tenant}}` shape, `_routing_enforced (<tenant>)`.
_ENFORCED_GROUP_BY = re.compile(
    r"ERROR: (?P<ctx>_routing_enforced(?: \([^)]*\))?): (?P<field>group_by\[\d+\]) "
    r"(?P<why>is an empty string|repeats label|is '\.\.\.' alongside|is .*?, not a string)")
_GROUP_BY_WHY = {"is an empty string": "empty", "repeats label": "duplicate",
                 "is '...' alongside": "wildcard_mixed"}
# #2341: the blocking lines for routing that cannot be read at all.
_DEFAULTS_NOT_MAPPING = re.compile(
    r"WARN: _routing_defaults in (?P<file>\S+) must be a mapping, got ")
_ROUTING_NOT_MAPPING = re.compile(
    r"WARN: (?P<tenant>\S+): _routing must be a mapping or a disabling string")
_INVALID_TENANT_ID = re.compile(r"WARN: (?:\S+: )?tenant id .* is not a valid tenant id")
_UNKNOWN_PROFILE = re.compile(
    r"WARN: (?P<tenant>\S+): _routing_profile references unknown profile '(?P<name>[^']*)'")
# #2325: the require_critical_escalation lines — the non-compliance line
# (strict: ERROR), and one WARN per leaking destination (a sub-route by ref,
# or the main receiver).
_ESC_MISSING = re.compile(
    r"domain_policy '(?P<domain>[^']*)', tenant '(?P<tenant>[^']*)': "
    r"require_critical_escalation is set but")
_ESC_LEAK = re.compile(
    r"WARN: domain_policy '(?P<domain>[^']*)', tenant '(?P<tenant>[^']*)'"
    r"(?: (?P<ref>(?:override|routes)\[\d+\]) \(.*?\): receiver type '[^']*' catches alerts"
    r"|: severity=critical alerts that no sub-route catches go to the main receiver)")


def test_blocking_kinds_are_the_generators() -> None:
    """#2326 review F5: the table's blocking kinds ARE the generator's."""
    assert set(MATRIX["blocking_kinds"]) == set(BLOCKING_TREE_KINDS)
    assert set(MATRIX["blocking_kinds"]) <= PLATFORM_KINDS


def test_tenant_id_table() -> None:
    """#2341 R8 / ADR-035: the routing plane's tenant-id predicate, both columns."""
    table = MATRIX["tenant_ids"]
    assert set(table) == {"valid", "invalid", "schema_search_accepts"}
    assert table["valid"] and table["invalid"] and table["schema_search_accepts"]
    assert "" in table["invalid"]
    for tid in table["valid"]:
        assert is_valid_tenant_id(tid), repr(tid)
    for tid in table["invalid"] + table["schema_search_accepts"]:
        assert not is_valid_tenant_id(tid), repr(tid)


def _schema_tenant_key_errors(tid: str) -> list:
    """The `propertyNames` errors the tenant schema gives a `tenants` key."""
    schema = json.loads((REPO_ROOT / "docs" / "schemas" / "tenant-config.schema.json")
                        .read_text(encoding="utf-8"))
    errors = jsonschema.Draft7Validator(schema).iter_errors({"tenants": {tid: {}}})
    return [e for e in errors if "propertyNames" in e.schema_path]


def test_schema_property_names_follow_the_table() -> None:
    """ADR-035 §Consequences and known limits: `check_confd_schema` judges tenant keys through the
    schema's `propertyNames` with JSON Schema SEARCH semantics. It agrees with
    the decoded-key readers on both columns, and lets `schema_search_accepts`
    through (Python's `$` matches before a trailing newline) — the gap the ADR
    accepts because every decoded-key reader refuses those ids."""
    table = MATRIX["tenant_ids"]
    for tid in table["valid"]:
        assert not _schema_tenant_key_errors(tid), repr(tid)
    for tid in table["invalid"]:
        if tid.endswith("\n") and is_valid_tenant_id(tid[:-1]):
            continue  # the search gap, as schema_search_accepts pins
        assert _schema_tenant_key_errors(tid), repr(tid)
    for tid in table["schema_search_accepts"]:
        assert not _schema_tenant_key_errors(tid), repr(tid)


def test_matrix_is_not_vacuous() -> None:
    assert MATRIX["trees"] and all(t["expect"] for t in MATRIX["trees"])
    names = {t["name"] for t in MATRIX["trees"]}
    # The owner's step-0 cases and the ADR-007 example are pinned by name:
    # dropping one would narrow the pin silently.
    for required in ("i-routes-entry-unknown-receiver-type", "ii-routes-entry-forbidden-type",
                     "iii-override-unknown-receiver-type", "iv-override-forbidden-type",
                     "adr007-five-tenants", "yaml11-bool-match-value",
                     "require-critical-escalation", "routing-values-yaml11",
                     "group-by-elements", "routing-unset-reenable",
                     # #2904: the checks moved from da-guard.
                     "override-and-receiver-findings-2904",
                     "routing-profiles-not-a-mapping-2904",
                     "routing-in-unread-location-nested-2904",
                     "unread-location-wrapped-non-string-key-2904",
                     "unread-location-non-string-key-elsewhere-2904",
                     "override-not-a-mapping-2904"):
        assert required in names, required


def test_matrix_keys_are_exactly_the_known_ones() -> None:
    assert set(MATRIX) == TOP_KEYS, set(MATRIX) ^ TOP_KEYS
    for tree in MATRIX["trees"]:
        assert set(tree) == TREE_KEYS, (tree.get("name"), set(tree) ^ TREE_KEYS)
        for row in tree["platform"]:
            assert len(row) == 3 and row[0] in PLATFORM_KINDS, (tree["name"], row)
        for row in tree["enforced_group_by_invalid"]:
            assert len(row) == 3 and row[2] in GROUP_BY_KINDS, (tree["name"], row)
        differs = tree["route_findings_python_differs"]
        assert differs is None or (set(differs) == {"reason", "rows"} and str(differs["reason"]).strip()
                                   and differs["rows"] != tree["route_findings"]), tree["name"]
        # A differs row may name the generator's own kind for what da-guard
        # calls one of route_finding_kinds (#2904 N4): any kind of its
        # catalog.
        for rows, kinds in [(tree["route_findings"], ROUTE_FINDING_KINDS)] + (
                [(differs["rows"], set(FINDING_KINDS))] if differs else []):
            assert rows == sorted(rows), tree["name"]
            for row in rows:
                assert (len(row) == 3 and all(isinstance(c, str) for c in row)
                        and row[1] in kinds), (tree["name"], row)
        for tenant, want in tree["expect"].items():
            where = (tree["name"], tenant)
            assert set(want) == EXPECT_KEYS, (where, set(want) ^ EXPECT_KEYS)
            for row in want["policy"]:
                assert len(row) == 3 and row[2] in CONSTRAINTS, (where, row)
            for row in want["group_by_invalid"]:
                assert len(row) == 2 and row[1] in GROUP_BY_KINDS, (where, row)
            differs = want["python_differs"]
            assert differs is None or (set(differs) == DIFFERS_KEYS and differs["reason"]), where
            if differs is not None:
                assert differs["refused"] is None or differs["refused"] in DIFFERS_REFUSED_KINDS, where
                assert differs["refused"] is None or differs["targets"] is None, where
            assert want["refused"] is None or want["refused"] in REFUSED_KINDS, where
            assert want["refused"] is None or want["targets"] is None, where
            esc = want["escalation"]
            assert esc is None or (set(esc) == ESCALATION_KEYS
                                   and esc["verdict"] in ESCALATION_VERDICTS
                                   and (esc["verdict"] == "compliant" or esc["leaks"] == [])), where


def _build(tree: dict, root: Path) -> None:
    for rel, content in tree["files"].items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")


def _type(receiver: object) -> str | None:
    if isinstance(receiver, dict):
        t = receiver.get("type")
        if isinstance(t, str) and t:
            return t
    return None


def _targets(rc: dict | None) -> list[dict] | None:
    if rc is None:
        return None
    if not rc.get("receiver"):
        return []
    out = [{"ref": "receiver", "type": _type(rc["receiver"])}]
    for ref, _match, cfg, _inherited in list_tenant_subroutes(rc):
        # The Python ref spells the overrides list in the singular.
        out.append({"ref": ref.replace("override[", "overrides[", 1),
                    "type": _type(cfg.get("receiver"))})
    return out


def _rejected(tenant: str, rc: dict | None) -> list[str]:
    if rc is None or rc.get("routes") is None:
        return []
    routes = rc["routes"]
    if not isinstance(routes, list):
        return ["routes"]  # the generator renders nothing from it
    return [f"routes[{i}]" for i, entry in enumerate(routes)
            if route_entry_matchers(entry, i, tenant)[0] is None]


def _policy_rows(warnings: list[str]) -> list[tuple[str, str, str, str]]:
    rows = []
    for line in warnings:
        m = _POLICY_LINE.search(line)
        if not m:
            continue
        ref = m["ref"] or "receiver"
        ref = ref.replace("override[", "overrides[", 1)
        constraint = ("forbidden_receiver_types" if m["kind"] == "is forbidden"
                      else "allowed_receiver_types")
        rows.append((m["tenant"], m["domain"], ref, constraint))
    return rows


def _requiring_domains(policies: dict, tenant: str) -> list[str]:
    """Domains (name order, with repeats) whose `require_critical_escalation`
    is True and that list *tenant* — what check_domain_policies judges."""
    out = []
    for name, policy in sorted(policies.items()):
        if not isinstance(policy, dict):
            continue
        constraints = policy.get("constraints")
        tenants = policy.get("tenants")
        if (isinstance(constraints, dict) and isinstance(tenants, list)
                and constraints.get("require_critical_escalation") is True):
            out.extend(name for t in tenants if t == tenant)
    return out


def _escalation(tenant: str, rc: dict | None, domains: list[str],
                warnings: list[str]) -> dict | None:
    """The `escalation` cell, read back from the generator's strict lines."""
    lines: dict[str, dict] = {}
    for line in warnings:
        m = _ESC_MISSING.search(line)
        if m and m["tenant"] == tenant:
            lines.setdefault(m["domain"], {"verdict": "violation", "leaks": []})
            continue
        m = _ESC_LEAK.search(line)
        if m and m["tenant"] == tenant:
            ref = (m["ref"] or "receiver").replace("override[", "overrides[", 1)
            lines.setdefault(m["domain"], {"verdict": "compliant", "leaks": []})["leaks"].append(ref)
    if not domains or not isinstance(rc, dict) or not rc.get("receiver"):
        assert not lines, (tenant, lines)  # judged only under a requiring domain
        return None
    assert set(lines) <= set(domains), (tenant, lines, domains)
    cells = [lines.get(d, {"verdict": "compliant", "leaks": []}) for d in domains]
    assert all(c == cells[0] for c in cells), (tenant, cells)
    return cells[0]


def _want(want: dict, key: str):
    differs = want["python_differs"]
    return differs[key] if differs is not None else want[key]


def generator_findings(config_dir: Path) -> dict:
    """The generator's own verdict on a tree: the findings document of an
    in-process run of its `main()` with the conf.d-only arguments
    `--validate --strict` (as `make validate-routes` runs it) plus
    `--findings-json`. The CLI `--policy` file (a deployment's
    allowed_domains, which .github/workflows/validate.yaml passes) is out
    of scope by owner decision: see issue #2826. Nothing is
    reconstructed from load_tenant_tree — generation-stage findings
    (invalid_route_entry, missing_receiver_field …) and refusals are only
    there."""
    with tempfile.TemporaryDirectory() as out_dir:
        out = Path(out_dir) / "findings.json"
        argv = ["generate_alertmanager_routes.py", "--config-dir", str(config_dir),
                "--validate", "--strict", "--findings-json", str(out)]
        sink = io.StringIO()
        saved = sys.argv
        sys.argv = argv
        try:
            with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                gar.main()
        except SystemExit:
            pass
        finally:
            sys.argv = saved
        return json.loads(out.read_text(encoding="utf-8"))


def _differs_kinds(tree: dict) -> set[str]:
    """The generator-only kinds a tree's route_findings_python_differs names
    (#2904 N4: the generator's name for what da-guard reports under one of
    route_finding_kinds, e.g. invalid_override_entry for an override that
    is not a mapping)."""
    differs = tree["route_findings_python_differs"]
    return {r[1] for r in differs["rows"]} - ROUTE_FINDING_KINDS if differs else set()


def route_rows(doc: dict, extra_kinds: set[str] = frozenset()) -> list[list[str]]:
    """The `route_findings` rows of a findings document: [tenant, kind,
    field] per finding of a `route_finding_kinds` kind, or of *extra_kinds*
    ("" for an absent tenant / field), sorted."""
    kinds = ROUTE_FINDING_KINDS | extra_kinds
    return sorted([f["tenant"] or "", f["kind"], f["field"] or ""]
                  for f in doc["findings"] if f["kind"] in kinds)


def severity_floor_errors(doc: dict, stand_ins: set[str] = frozenset()) -> list[str]:
    """The findings of *doc* whose kind da-guard reports as an error
    (`go_severity`) — or that stand in for one (*stand_ins*: the generator
    kinds a tree's differs rows name in place of an `error` row) — but which
    are not in force in the run (the generator would let pass what da-guard
    blocks). A `warn` kind may be anything: the row comparison already pins
    that it is reported."""
    in_force = gar.in_force_blocks(validate=doc["validate"], strict=doc["strict"])
    return [f"{f['kind']} {f['tenant']} {f['file']} {f['field']}: blocks={f['blocks']}"
            for f in doc["findings"]
            if (GO_SEVERITY.get(f["kind"]) == "error" or f["kind"] in stand_ins)
            and f["blocks"] not in in_force]


def test_route_finding_kinds_are_exercised() -> None:
    """Every kind the gate counts as pinned through `route_findings` /
    `go_severity` occurs in some tree, on both sides — else the row
    comparison would pin "never reported" only."""
    assert ROUTE_FINDING_KINDS <= set(GO_SEVERITY), ROUTE_FINDING_KINDS - set(GO_SEVERITY)
    assert set(GO_SEVERITY.values()) <= {"error", "warn"}
    go_seen = {r[1] for t in MATRIX["trees"] for r in t["route_findings"]}
    go_seen |= {r[0] for t in MATRIX["trees"] for r in t["platform"]}
    py_seen = {r[1] for t in MATRIX["trees"]
               for r in (t["route_findings_python_differs"] or {"rows": t["route_findings"]})["rows"]}
    py_seen |= {r[0] for t in MATRIX["trees"] for r in t["platform"]}
    assert set(GO_SEVERITY) <= go_seen, set(GO_SEVERITY) - go_seen
    assert set(GO_SEVERITY) <= py_seen, set(GO_SEVERITY) - py_seen


@pytest.mark.parametrize("tree", MATRIX["trees"], ids=lambda t: t["name"])
def test_python_reader_matches_the_table(tree, tmp_path: Path) -> None:
    _build(tree, tmp_path)
    got = load_tenant_tree(str(tmp_path), strict_policies=True)
    policies = _parse_config_files(str(tmp_path))["domain_policies"]
    doc = generator_findings(tmp_path)

    rows = _policy_rows(got.schema_warnings)
    unknown = {m["tenant"]: m["name"] for m in map(_UNKNOWN_PROFILE.search, got.schema_warnings) if m}
    refused = {m["tenant"]: "routing_not_mapping"
               for m in map(_ROUTING_NOT_MAPPING.search, got.schema_warnings) if m}
    # #3703: the line names an id through shown_key (not every id is
    # printed), so the ids are read from the tree and the lines counted.
    refused.update(dict.fromkeys(got.invalid_tenant_ids, "invalid_tenant_id"))
    assert (sum(1 for w in got.schema_warnings if _INVALID_TENANT_ID.search(w))
            == len(set(got.invalid_tenant_ids))), (tree["name"], got.schema_warnings)
    assert set(refused) <= set(tree["expect"]), (tree["name"], refused)
    # A tenant file the generator cannot read refuses the whole tree (#1460,
    # rc 1, nothing rendered) — a reader difference (#2713) that only
    # python_differs can carry: every tenant's refusal is that one.
    unreadable = [f for f, _reason in got.tenant_file_errors]
    assert set(unreadable) <= set(tree["files"]), (tree["name"], got.tenant_file_errors)
    if unreadable:
        refused = dict.fromkeys(tree["expect"], "tenant_file_unreadable")
    for tenant, want in tree["expect"].items():
        where = (tree["name"], tenant)
        rc = got.routing_configs.get(tenant)
        assert _targets(rc) == _want(want, "targets"), (where, rc)
        assert _rejected(tenant, rc) == _want(want, "rejected_routes"), (where, rc)
        not_string = sorted(m["field"] for m in map(_NOT_STRING.search, got.schema_warnings)
                            if m and m["tenant"] == tenant)
        assert not_string == sorted(want["values_not_string"]), (where, not_string)
        group_by = [[m["field"], _GROUP_BY_WHY.get(m["why"], "not_string")]
                    for m in map(_GROUP_BY.search, got.schema_warnings)
                    if m and m["tenant"] == tenant]
        assert group_by == _want(want, "group_by_invalid"), (where, group_by)
        mine = sorted((d, r, c) for t, d, r, c in rows if t == tenant)
        assert mine == sorted(tuple(p) for p in _want(want, "policy")), (where, mine)
        # #3703: the line names the profile through shown_key (an empty
        # name is its stand-in); the table holds the name.
        assert unknown.get(tenant) == (None if want["unknown_profile"] is None
                                       else shown_key(want["unknown_profile"])), (where, unknown)
        assert refused.get(tenant) == _want(want, "refused"), (where, refused)
        esc = _escalation(tenant, rc, _requiring_domains(policies, tenant), got.schema_warnings)
        assert esc == want["escalation"], (where, esc)

    # Platform-file findings: the table's rows, and no other.
    got_platform = sorted(
        [["routing_defaults_routes_ignored", m["file"], "_routing_defaults.routes"]
         for m in map(_DEFAULTS_ROUTES.search, got.schema_warnings) if m]
        + [["routing_defaults_not_mapping", m["file"], "_routing_defaults"]
           for m in map(_DEFAULTS_NOT_MAPPING.search, got.schema_warnings) if m]
        # #2960: read off the finding's own fields, never its text.
        + [["routing_key_ignored", w.file, w.field] for w in got.schema_warnings
           if getattr(w, "kind", None) == "routing_key_ignored" and w.tenant is None]
        # #2989: an enforced `match` that is not a list, off the finding's fields.
        + [["routing_enforced_match_invalid", w.file, w.field] for w in got.schema_warnings
           if getattr(w, "kind", None) == "routing_enforced_match_invalid"]
        # #4368: an enforced matcher on da_migrated, off the finding's fields.
        + [["routing_enforced_match_migrated", w.file, w.field] for w in got.schema_warnings
           if getattr(w, "kind", None) == "routing_enforced_match_migrated"]
        # #4927: an enforced matcher on alert_source left from before #1273.
        + [["routing_enforced_match_alert_source", w.file, w.field] for w in got.schema_warnings
           if getattr(w, "kind", None) == "routing_enforced_match_alert_source"]
        # #2906: an unselected defaults carrier, off the finding's fields.
        + [["unselected_defaults_carrier", w.file, w.field or ""] for w in got.schema_warnings
           if getattr(w, "kind", None) == "unselected_defaults_carrier"]
        # #2326: the tree findings travel as data on the tree, not as text.
        + [[kind, fname, fld] for kind, fname, fld, _msg in got.routing_tree_problems])
    # domain_policy_unusable (#2325) is compared on kind and field below.
    want_platform = sorted(r for r in tree["platform"] if r[0] != "domain_policy_unusable")
    assert got_platform == want_platform, (tree["name"], got_platform)
    # #3116: every `domain_policy_unusable` is a field-type error on the tree
    # (refused in every mode), read off its own fields: a policy's
    # `domain_policies.<domain>[.<field>]`, a file's `domain_policies` (that
    # block not a mapping) or "" (the file unusable).
    got_unusable = sorted(
        (f"domain_policies.{e.policy}" + (f".{e.field}" if e.field else ""))
        if e.policy is not None else (e.field or "")
        for e in got.field_type_errors if e.kind == "domain_policy_unusable")
    want_unusable = sorted(r[2] for r in tree["platform"] if r[0] == "domain_policy_unusable")
    assert got_unusable == want_unusable, (tree["name"], got_unusable)

    # #2904: the receiver / override findings, from the generator's own
    # findings document, against da-guard's rows (or the tree's recorded
    # difference); and no finding of a kind da-guard reports as an error is
    # looser in the generator than "in force under --validate --strict".
    stand_ins = _differs_kinds(tree)
    got_route = route_rows(doc, stand_ins)
    differs = tree["route_findings_python_differs"]
    assert got_route == (differs["rows"] if differs else tree["route_findings"]), (
        tree["name"], got_route)
    # A generator kind standing in for a da-guard `error` row is held to the
    # same floor (#2904 N4).
    if not any(GO_SEVERITY[r[1]] == "error" for r in tree["route_findings"]):
        stand_ins = set()
    loose = severity_floor_errors(doc, stand_ins)
    assert not loose, (tree["name"], loose)

    # #2503: the enforced route(s)' group_by, in the generator's order (tenants
    # in name order, element index order). The file column is not compared:
    # the generator's line names no file.
    enforced = [[f"{m['ctx']}.{m['field']}", _GROUP_BY_WHY.get(m["why"], "not_string")]
                for m in map(_ENFORCED_GROUP_BY.search, got.schema_warnings) if m]
    assert enforced == [[f, k] for _file, f, k in tree["enforced_group_by_invalid"]], (
        tree["name"], enforced)

    # Nothing the table does not name: every routed tenant and every policy
    # line belongs to a listed tenant, and the line count is the table's.
    assert set(got.routing_configs) <= set(tree["expect"]), (tree["name"], set(got.routing_configs))
    # #2519: a `{{tenant}}` enforced route expands over every tenant, routed
    # or not, so expect lists every tenant it expands over.
    if got.enforced_routing:
        assert set(got.dedup_configs) <= set(tree["expect"]), (tree["name"], set(got.dedup_configs))
        # And the other way (#2519 F2): every valid tenant of expect is one the
        # generator loads — a null body it skips must not be listed, or the
        # table would claim a route the generator never renders.
        valid = {t for t in tree["expect"] if is_valid_tenant_id(t)}
        assert valid <= set(got.dedup_configs), (tree["name"], valid - set(got.dedup_configs))
    expected_total = sum(len(_want(w, "policy")) for w in tree["expect"].values())
    assert len(rows) == expected_total, (tree["name"], rows)
    assert Counter(t for t, *_ in rows).keys() <= set(tree["expect"]), (tree["name"], rows)
    not_string_tenants = {m["tenant"] for m in map(_NOT_STRING.search, got.schema_warnings) if m}
    assert not_string_tenants <= set(tree["expect"]), (tree["name"], not_string_tenants)
    group_by_tenants = {m["tenant"] for m in map(_GROUP_BY.search, got.schema_warnings) if m}
    assert group_by_tenants <= set(tree["expect"]), (tree["name"], group_by_tenants)
