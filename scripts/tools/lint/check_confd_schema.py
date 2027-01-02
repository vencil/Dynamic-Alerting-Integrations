#!/usr/bin/env python3
"""check_confd_schema.py — validate conf.d tenant YAML + _defaults.yaml + _routing_profiles.yaml against their JSON Schemas (#880).

WHY (the silent-failure this shifts left):
  The threshold-exporter opts a tenant INTO per-tenant exporter liveness only when
  it declares exporter kinds in `_expected_exporters` (collector.go
  collectTenantExpectedExporter, #869, #4097). A mistyped KEY or VALUE (maraidb)
  declares nothing and silently drops the tenant from liveness — the exact
  silent-removal class #869 set out to kill. The exporter judges the value itself
  now (the key verdict's error, in every layer); docs/schemas/tenant-config.schema.json
  models the same thing — the closed `_` namespace, `_expected_exporters` as a list
  of the kind enum, `_metadata` as additionalProperties:false (so the removed
  `db_type` is refused too) — so this lint catches the typo at author/CI time,
  before anything is loaded (#880 Day-3 hardening).

SCOPE:
  Validates every TENANT-shaped conf.d file (filename NOT starting with "_") against
  tenant-config.schema.json. The schema's top-level `required: [tenants]` also flags a
  tenant file that forgot its `tenants:` wrapper. _defaults*.yaml validate against
  platform-defaults.schema.json (top-level-key guard — a typo like `state_flters`
  silently drops the whole platform-default block, the highest-blast-radius config;
  #658 fast-follow / Gemini #911 對抗3). `_routing_profiles.yaml` validates against
  routing-profiles.schema.json, which `$ref`s the tenant `routing` definition (#2245 /
  #2232 item 3) — so a profile is held to the same shape, and the same #2164 quoting
  check, as a tenant's `_routing`. All OTHER meta-files (_domain_policy /
  _rbac ... — basename starts with "_") have their own shapes and
  validators; they are SKIPPED and listed explicitly so coverage is never silently
  capped.
  ROOT PLATFORM `tenants:` (#2743): every `_` file at the conf.d ROOT that the exporter
  reads (`_defaults*`, `_profiles.yaml`, … — da-guard parse-tree's verdict,
  `Entry.root_platform_file`) may carry a `tenants:` block, the platform's per-tenant
  default that the exporter and the route generator merge as the tenant's own values.
  Each `tenants.<id>` entry there is validated against tenant-config.schema.json
  itself — the definition a tenant file is held to — and named
  `<file>: … @ /tenants/<id>/…`. A nested platform file's block is read by no plane
  (#1576) and is not judged.

READ (ADR-203 step 4, #2906): every file is read through `da-guard parse-tree`
  (yaml.v3, the exporter's own reading; `$DA_GUARD_BINARY`, else `da-guard` on
  `$PATH`) — the values the schema judges are yaml.v3's. A file parse-tree
  cannot read (a syntax error, a repeated or null key, several documents, a
  tag it does not take such as `!!binary` or `!!bool yes`, …) is rc 2 with its
  `kind`; a top level that is not a mapping stays a violation (rc 1).

ERROR (#2164): a value in a string-typed field that yaml.v3 reads as
  something else (`channel: 1e3` is a float, `name: 2024-01-02` a timestamp)
  — `<file>: <path>: …`. `channel: yes` is the string "yes" to yaml.v3 and is
  no finding.
WARN (#2509, never changes the exit code): a YAML 1.1 boolean word (`yes` /
  `no` / `on` / `off`, three spellings each), quoted or not, in a field that
  takes a boolean — a string to yaml.v3, which the field refuses. Printed as
  `WARN: <file>: <path>: …`. A root platform file's `tenants:` block is
  held to the tenant schema for this and #2164.

Exit codes (scripts/tools/_lib_exitcodes.py):
  0  all tenant files valid
  1  >=1 schema violation (user fixes the YAML or the schema)
  2  bad invocation / unreadable schema / jsonschema missing / malformed YAML /
     a platform-schema cross-file `$ref` the given --schema cannot resolve (#2232) /
     no usable da-guard (missing, failing)

Usage:
  python3 check_confd_schema.py --config-dir components/threshold-exporter/config/conf.d
  # --config-dir is repeatable — one gate over several shipped conf.d trees:
  python3 check_confd_schema.py --config-dir try-local/seed/conf.d \
                                --config-dir rule-packs/recipes/examples/conf.d
"""
from __future__ import annotations

import json
import os
import sys

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_io import safe_label  # noqa: E402  (#1538 output-layer escaping)
from _lib_io import (  # noqa: E402  (#2164, #2509, #3764)
    find_misread_scalars, find_nondecimal_numbers, find_yaml11_bool_words)
from _lib_multiline import (  # noqa: E402  (#4682)
    MultilineMarkError, find_control_chars, multiline_paths)
from _lib_io import misread_scalar_nodes  # noqa: E402  (#2695)
from _lib_io import (  # noqa: E402  (#3647: one selection, one set of names)
    CONFD_PLATFORM_SCHEMA, CONFD_ROUTING_PROFILES_SCHEMA, CONFD_TENANT_SCHEMA,
    ROOT_PROFILES_DEFINITION, ROUTING_PROFILES_FILE_NAMES, confd_quoting_schemas)
import _lib_parse_cache  # noqa: E402  (ADR-203 step 4: the conf.d reader)
import _lib_parse_tree  # noqa: E402
from _lib_parse_tree import FileUnreadable, ParseTreeError  # noqa: E402

def _default_schema(name: str) -> str:
    """Where *name* is: under this tree's `docs/schemas/`, or beside this
    module when there is no tree (the da-tools image ships the schemas flat
    with the tools: validate_config's SHIPS_WITH). Decided by which layout this
    is, not by counting directories up from `__file__`: the image has no
    repo tree above the module (#2744)."""
    from _lib_compat import find_project_root
    root = find_project_root(_THIS_DIR)
    if root is None:  # not under scripts/tools: the flat image
        return os.path.join(_THIS_DIR, name)
    return os.path.join(str(root), "docs", "schemas", name)


_DEFAULT_SCHEMA = _default_schema(CONFD_TENANT_SCHEMA)
# #658 fast-follow / Gemini #911 對抗3: _defaults.yaml has its own (top-level-key
# strict, nested-loose) schema. Every OTHER `_`-prefixed meta-file keeps its own
# validator and is still skipped here.
_DEFAULT_PLATFORM_SCHEMA = _default_schema(CONFD_PLATFORM_SCHEMA)
# #2245 / #2232 item 3: `_routing_profiles.yaml` — each profile `$ref`s the
# tenant schema's `routing` definition.
_DEFAULT_PROFILES_SCHEMA = _default_schema(CONFD_ROUTING_PROFILES_SCHEMA)

# The file names the route generator reads routing profiles from
# (`_grar_parse._parse_platform_config`), matched the same way: exact.
ROUTING_PROFILES_NAMES = ROUTING_PROFILES_FILE_NAMES


def _unreadable_line(rel: str, kind: str, message: str) -> str:
    """One line for an entry the gate cannot read, by its kind."""
    what = {"not_regular_file": "not a regular file",
            "read_failure": "cannot be read"}.get(kind, "cannot read/parse YAML")
    return f"{rel}: {what} ({kind}): {' '.join(message.split())}"


class _CallerError(Exception):
    """Environment/invocation failure → EXIT_CALLER_ERROR (2)."""


# #2164: platform-defaults.schema.json types `_routing_defaults` /
# `_routing_enforced` by `$ref` into tenant-config.schema.json, so validating
# it needs the sibling document. These are the names the `$ref`s are written
# with — also the keys `find_misread_scalars` looks them up by.
TENANT_SCHEMA_NAME = CONFD_TENANT_SCHEMA
PLATFORM_SCHEMA_NAME = CONFD_PLATFORM_SCHEMA
PROFILES_SCHEMA_NAME = CONFD_ROUTING_PROFILES_SCHEMA


def schema_registry(*schemas: dict):
    """A `referencing.Registry` holding *schemas* under their `$id`, for
    `jsonschema.validate(..., registry=...)`.

    ⛔ Without it the cross-file `$ref` in platform-defaults.schema.json is
    `Unresolvable` (jsonschema does not fetch it — measured), so every
    validator of that schema has to be handed one. Lazy import for the same
    reason `jsonschema` is lazy here: `--help` must work without it.
    """
    from referencing import Registry, Resource
    from referencing.jsonschema import DRAFT7
    return Registry().with_resources(
        (s["$id"], Resource.from_contents(s, default_specification=DRAFT7))
        for s in schemas if isinstance(s, dict) and s.get("$id"))


class UnresolvableSchemaRef(Exception):
    """A cross-file `$ref` in the platform schema that the registry built from
    the given schemas cannot resolve (#2232) — a caller error (rc 2): the
    tenant schema handed in has no `$id`, or a different one."""


def _cross_file_refs(node, path: str = "") -> list[tuple[str, str]]:
    """`(json-pointer, $ref)` for every `$ref` in *node* that points OUTSIDE
    its own document (anything not starting with `#`), recursively."""
    out: list[tuple[str, str]] = []
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and not ref.startswith("#"):
            out.append((path or "/", ref))
        for key, child in node.items():
            out.extend(_cross_file_refs(child, f"{path}/{key}"))
    elif isinstance(node, list):
        for idx, child in enumerate(node):
            out.extend(_cross_file_refs(child, f"{path}/{idx}"))
    return out


def checked_schema_registry(schema: dict, platform_schema: dict,
                            *more_schemas: dict):
    """`schema_registry(schema, platform_schema, *more_schemas)`, after
    proving every cross-file `$ref` in *platform_schema* (and in each of
    *more_schemas*, e.g. the routing-profiles schema, #2245) resolves
    through it (#2232).

    ⛔ Checked up front, not left to validation: jsonschema only follows a
    `$ref` when an instance reaches it, so a tree without `_defaults*` (or
    whose `_defaults` omits `_routing_defaults`) never touched the registry
    and a broken `--schema` passed at rc 0; one that did reach it crashed
    with a traceback at rc 1. Raises `UnresolvableSchemaRef` naming the
    `$ref` and where it sits.
    """
    from jsonschema_specifications import REGISTRY as SPECIFICATIONS
    from referencing.exceptions import Unresolvable
    registry = schema_registry(schema, platform_schema, *more_schemas)
    # Looked up with the standard metaschemas combined in, as jsonschema's
    # validation does — a `$ref` to e.g. the draft-07 metaschema resolves
    # there and must not be a caller error here.
    combined = SPECIFICATIONS.combine(registry)
    referrers = [("platform schema", platform_schema)]
    referrers.extend((f"schema {s.get('$id', '(no $id)')}", s)
                     for s in more_schemas)
    for label, referrer in referrers:
        resolver = combined.resolver(base_uri=referrer.get("$id", ""))
        for where, ref in _cross_file_refs(referrer):
            try:
                resolver.lookup(ref)
            except Unresolvable as exc:
                raise UnresolvableSchemaRef(
                    f"cannot resolve $ref {ref!r} at {where} in the {label} "
                    f"({type(exc).__name__}); the tenant schema must carry the "
                    f"`$id` that $ref resolves to (see docs/schemas/README.md)") from exc
    return registry


def require_root_profiles_definition(platform_schema: dict) -> None:
    """Raise `UnresolvableSchemaRef` (a caller error, rc 2) when
    *platform_schema* has no `definitions.rootPlatformProfiles` — the
    definition a root platform file's `profiles:` block is judged by
    (#3647). A platform schema older than this lint (`--platform-schema`)
    is named here, before the walk, never a KeyError in the middle of it.
    Only the callers that walk conf.d (this lint's `main`, validate-config's
    `json_schema` row) ask: the registry check itself serves other callers."""
    if not isinstance((platform_schema.get("definitions") or {}).get(
            ROOT_PROFILES_DEFINITION), dict):
        raise UnresolvableSchemaRef(
            f"the platform schema has no `definitions.{ROOT_PROFILES_DEFINITION}` "
            f"(a root platform file's `profiles:` block is judged by it, #3647): "
            f"it is older than this lint — use docs/schemas/{PLATFORM_SCHEMA_NAME} "
            f"from the same checkout")


def default_registry():
    """`schema_registry` over the repo's own tenant schema — for a caller
    (`check_threshold_reachability`, `check_md_yaml_drift`) that holds only
    the platform schema."""
    with open(_DEFAULT_SCHEMA, encoding="utf-8") as fh:
        return schema_registry(json.load(fh))


def defaults_doc_violations(rel: str, doc: object, platform_schema: dict,
                            validator, registry=None) -> list[str]:
    """Every platform-defaults violation in ONE parsed `_defaults*` document.

    ⛔ ONE implementation of this judgement, and that is the point of it being a
    function rather than four lines inside `validate_dir`. It has a second
    caller — `check_threshold_reachability.py` runs it over every TRACKED
    defaults artifact, including the trees this lint's `--config-dir` list does
    not reach (#1443). A second copy over there would be a second opinion
    wearing this lint's authority, and would go on answering confidently after
    this one changed shape.

    ⚠️ THAT IS A DESIGN INTENT, NOT AN ENFORCED ONE. No test asserts that the
    caller uses this function rather than a private copy; the trade is recorded
    in the disclosure block at the end of
    `tests/lint/test_check_threshold_reachability.py`.

    `validator` is the jsonschema module, injected for the same reason as in
    `validate_dir`: the import stays lazy so `--help` works without it.

    ⚠️ `doc is None` is LEGAL and returns no violation — an empty, comment-only
    or explicit-`null` `_defaults.yaml` is a placeholder, and `hierarchy.go`'s
    `extractDefaultsBlock` returns nil for a non-map defaults document (no-op).
    Both callers depend on that, so it lives here rather than in either.
    """
    if doc is None:
        return []
    if not isinstance(doc, dict):
        return [f"ERROR: {rel}: top-level YAML document must be a mapping "
                f"(`_defaults` platform file; got {type(doc).__name__})"]
    try:
        validator.validate(doc, platform_schema,
                           registry=registry if registry is not None
                           else default_registry())
    except validator.ValidationError as exc:
        loc = "/".join(str(p) for p in exc.absolute_path)
        return [f"ERROR: {rel}: {_explain(exc, validator)} @ /{loc}"]
    return []


def platform_tenants_violations(rel: str, block: object, tenant_schema: dict,
                                validator) -> list[str]:
    """The violation in a ROOT platform file's `tenants:` block (#2743), as
    `<rel>: … @ /tenants/<id>/…`.

    ⛔ Judged by the tenant schema ITSELF — the document every tenant file is
    validated against, `{"tenants": block}` — not by a copy of its
    `tenants` definition in the platform schema: the exporter
    (platform_overlay.go) and the route generator merge each entry as the
    tenant's own values, so there is one definition of an entry. No key is
    legal in only one of the two places (the overlay is per top-level key;
    `_metadata` / `_profile` / `_custom_alerts` each have a platform layer).

    The platform schema leaves `tenants` loose on purpose: it binds every
    `_defaults*` document, nested ones too (the editor's binding), and below
    the root no plane reads the block (#1576)."""
    try:
        validator.validate({"tenants": block}, tenant_schema)
    except validator.ValidationError as exc:
        loc = "/".join(str(p) for p in exc.absolute_path)
        return [f"ERROR: {rel}: {_explain(exc, validator)} @ /{loc}"]
    return []


def platform_profiles_violations(rel: str, block: object, platform_schema: dict,
                                 validator, registry) -> list[str]:
    """The violation in a ROOT platform file's `profiles:` block (#3647), as
    `<rel>: … @ /profiles/<name>/_custom_alerts/…`.

    ⛔ A profile's `_custom_alerts` is the list a tenant on that profile is
    served (the exporter and the custom-alert compiler take it from the
    profile when the tenant's own entry has none), so it is judged by the
    tenant schema's `customAlertList` — through the `$ref` in
    `rootPlatformProfiles`, never a copy. Before this the whole of
    `_profiles.yaml` was skipped, and a value the same schema refuses in a
    tenant file (`quantile: 95e-2`) passed here.

    Only the root: below it no plane reads a `profiles:` block, the
    precedent of `platform_tenants_violations` (#1576)."""
    wrapper = {"$ref": f"{platform_schema['$id']}#/definitions/{ROOT_PROFILES_DEFINITION}"}
    try:
        validator.validate({"profiles": block}, wrapper, registry=registry)
    except validator.ValidationError as exc:
        loc = "/".join(str(p) for p in exc.absolute_path)
        return [f"ERROR: {rel}: {_explain(exc, validator)} @ /{loc}"]
    return []


_SECRET_REF_ALT = {"$ref": "#/definitions/secretRef"}


def _narrow_secret_ref_alternative(err, validator):
    """#1560: a credential field is `anyOf: [<value>, secretRef]`, so a bad
    value surfaces as "... is not valid under any of the given schemas".
    A value that is not a mapping was meant as the value, not a Secret
    reference: report the value branch's own error (the URL pattern, the
    empty string), as before the field took a reference. A mapping keeps the
    anyOf message — it may be a malformed reference."""
    if (err.validator != "anyOf" or not err.context or isinstance(err.instance, dict)
            or not isinstance(err.schema, dict)):
        return err
    alts = err.schema.get("anyOf", [])
    if len(alts) != 2 or alts.count(_SECRET_REF_ALT) != 1:
        return err
    value_idx = 1 - alts.index(_SECRET_REF_ALT)
    subs = [s for s in err.context if s.relative_schema_path[0] == value_idx]
    if not subs:
        return err
    return subs[0] if len(subs) == 1 else validator.exceptions.best_match(subs)


def _explain(exc, validator) -> str:
    """Message for `exc`, narrowed through a type-discriminated `oneOf` (#2137).

    A receiver is a `oneOf` over per-type definitions, so any receiver mistake
    surfaces as "... is not valid under any of the given schemas" — naming
    neither the type nor the field. When exactly one branch did NOT fail on its
    `type` const, that branch is the one the author meant: report its error
    instead (repeating inward), and for a failing `oneOf` inside it report the
    branch's `description` instead, which states the rule. Anything else keeps
    the original message.
    """
    err = exc
    if (err.validator == "pattern" and isinstance(err.schema, dict)
            and err.schema.get("patternErrorMessage")):
        # jsonschema's own message would print the whole regex, not the rule
        # it encodes: the closed `_` namespace (#3016 R3) or a threshold's
        # number and `:severity` suffix (#3071, #3457, thresholdScalar).
        if "propertyNames" in err.schema_path:
            return f"unknown key '{err.instance}': {err.schema['patternErrorMessage']}"
        return f"{err.instance!r}: {err.schema['patternErrorMessage']}"
    while err.validator == "oneOf" and err.context:
        branches: dict = {}
        for sub in err.context:
            branches.setdefault(sub.relative_schema_path[0], []).append(sub)
        live = [subs for subs in branches.values()
                if not any(s.validator == "const" and list(s.relative_path) == ["type"]
                           for s in subs)]
        if len(live) != 1:
            break
        # Not best_match on a lone error: it would descend into that error's
        # own oneOf context and surface a bare "'' should be non-empty"
        # without saying which rule it belongs to.
        subs = live[0]
        err = subs[0] if len(subs) == 1 else validator.exceptions.best_match(subs)
    err = _narrow_secret_ref_alternative(err, validator)
    if err is not exc and err.validator == "oneOf" and isinstance(err.schema, dict):
        desc = err.schema.get("description")
        if desc:
            rtype = err.instance.get("type") if isinstance(err.instance, dict) else None
            # The rule is the useful part; the raw oneOf message would only
            # restate the branch schemas.
            return f"invalid {rtype} receiver: {desc}" if rtype else desc
    if err.validator == "type" and err.instance is None and err.path:
        # A YAML key with no value (`from:`) — say that, not "None is not of type".
        return f"'{err.path[-1]}' has no value (YAML null); expected {err.validator_value}"
    return err.message


def _iter_yaml_files(config_dir: str, reader=None) -> list:
    """Every path the exporter's walk lists under *config_dir*, as
    `_lib_parse_tree.Entry` objects sorted by path: the config files (Go's
    `role` `config`) and what is no config file — a config-named directory,
    a dangling link, a directory that cannot be listed ("." for the root) —
    which `validate_dir` refuses (exit 2) instead of passing a tree it did
    not read.

    #3206 (ADR-203 step 9): the entries of the tree-mode document
    `validate_dir` reads the content from (*reader*, the run's by default) —
    not a second walk that may see another tree — and every name question
    (hidden, `_`, the `_defaults` document prefix) is da-guard's; until then
    this was an `os.walk` with its own copy of the hidden / extension rules
    (#2360). Raises ParseTreeError."""
    reader = reader or _lib_parse_cache.reader_for(config_dir)
    return list(reader.listing().entries)


def misread_scalar_violations(rel: str, root: object, schema: dict,
                              schemas: dict, schema_name: str) -> list[str]:
    """#2164: one ERROR per value in a string-typed field that yaml.v3 reads
    as non-string (`channel: 1e3` → 1000.0). The judgement is
    `_lib_io.find_misread_scalars` — parse-tree's tag decides what the
    scalar is, *schema* decides which fields are strings; nothing is listed
    here. *root*: the file's parse-tree nodes."""
    return [f"ERROR: {rel}: {hit.message()}"
            for hit in find_misread_scalars(root, schema, schemas, schema_name)]


def nondecimal_number_violations(rel: str, root: object, schema: dict,
                                 schemas: dict, schema_name: str) -> list[str]:
    """#3764: one ERROR per number in a number-typed field written other than
    in plain decimal (`min_events: 0x10`, `010`, `1e1`) — a spelling the
    re-serialisation into the exporter's readers rewrites. The judgement is
    `_lib_io.find_nondecimal_numbers`; nothing is listed here."""
    return [f"ERROR: {rel}: {hit.message()}"
            for hit in find_nondecimal_numbers(root, schema, schemas, schema_name)]


def yaml11_bool_word_warnings(rel: str, root: object, schema: dict,
                              schemas: dict, schema_name: str) -> list[str]:
    """#2509: one WARN per YAML 1.1 boolean word (`yes` / `no` / `on` /
    `off`, three spellings each), quoted or not, in a field that takes a
    boolean. `_lib_io.find_yaml11_bool_words` decides; WARN, not ERROR —
    the schema's own boolean type is what fails the value."""
    return [f"WARN: {rel}: {hit.message()}"
            for hit in find_yaml11_bool_words(root, schema, schemas, schema_name)]


def _to_python_reading_misread_as_quoted(root: object,
                                         quoting: list[tuple[dict, str]],
                                         schemas: dict) -> object:
    """The file's values (`_lib_parse_tree.to_python`), except that each
    scalar `find_misread_scalars` names is read as the string it would be
    QUOTED (#2695) — what a user who took `yaml_quoting`'s advice would have
    written. The schema then judges that document by the usual steps; no
    error is filtered afterwards.

    *quoting*: the (schema, schema name) pairs the #2164 judgement applies
    to this file — the same list `validate_dir` reports misread scalars for
    (#2509 review F3 adds the tenant schema for a root `_defaults*` file),
    so exactly the values `yaml_quoting` names are the ones read as quoted.

    ⛔ Done on the nodes, by node identity (`misread_scalar_nodes`), not by
    filtering jsonschema's errors by path: that was tried and failed (#2695
    round 2) — `best_match` descends into `oneOf` context and can surface the
    misread value over a real violation, and a path prefix of `/x` swallows
    the key `x/y`. The reader's nodes are shared, so each one is put back.
    """
    saved: list[tuple[dict, dict]] = []
    try:
        for q_schema, q_name in quoting:
            for node in misread_scalar_nodes(root, q_schema, schemas, q_name):
                saved.append((node, dict(node)))
                node.update(tag="!!str", value=node["text"])
        return _lib_parse_tree.to_python(root)
    finally:
        for node, was in reversed(saved):
            node.clear()
            node.update(was)


def validate_dir(config_dir: str, schema: dict, validator,
                 platform_schema: dict | None = None,
                 profiles_schema: dict | None = None,
                 warnings: list[str] | None = None, *,
                 quoting_reported_for: frozenset[str] | None = None,
                 not_read: list[str] | None = None,
                 unreadable: list[str] | None = None,
                 tenants_checked: list[str] | None = None,
                 control_chars: bool = True,
                 ) -> tuple[int, list[str], list[str]]:
    """Return (checked_count, violation_messages, skipped_relpaths).

    `unreadable`, when given, collects one line per entry the gate cannot
    read — what Go's `role` says is no config file (a config-named
    directory, a directory symlink, a directory it cannot list, a dangling
    link) and a config file parse-tree cannot open or parse — and the walk
    goes on, so every violation of the rest of the tree is still reported;
    the caller exits 2 for them. Without the list the first such entry
    raises `_CallerError`.

    `not_read`, when given, collects `<rel> (<reason>)` for each file
    parse-tree says no reader reads (its `not_read` list: the `_defaults`
    spelling a directory does not select) — skipped here, not checked: the
    route generator names it (`unselected_defaults_carrier`). Without the
    list such a file is still skipped.

    `tenants_checked`, when given, collects the skipped meta-files whose
    `tenants:` (#2743) or `profiles:` (#3647) block WAS checked (a root
    platform file such as `_profiles.yaml`) — each is in the skipped list for its own shape and
    in `checked_count` for that block, so a caller can say both.

    `control_chars` (#4682): report the keys and values holding a control
    character or a line break their field is not marked `x-multiline` for.
    False for a caller that reports da-guard's `control_character` instead
    (validate-config's `guard_errors`), the same judgement in Go.

    `warnings`, when given, collects the `WARN:` lines (#2509: a YAML 1.1
    boolean word in a boolean field) — findings that do not fail the gate,
    kept out of the violations so a caller counting them is unchanged.

    `validator` is the jsonschema module (injected so the import stays lazy — the
    CI exit-code gate runs `--help` in an env that may not have jsonschema, so a
    module-level import would crash --help and fail the gate).

    Tenant files (no `_` prefix) validate against `schema`; `_defaults*.yaml`
    validate against `platform_schema` (top-level-key guard, #658 fast-follow)
    when provided; `_routing_profiles.y(a)ml` against `profiles_schema` when
    provided (#2245); all other `_*` meta-files are skipped (own validators).

    `quoting_reported_for` (#2695): relative paths (as the messages spell
    them) whose misread scalars the CALLER reports in its own row —
    `validate-config`'s `yaml_quoting`. Those files get no #2164 quoting
    line here, and are validated as if each misread scalar had been quoted
    (`_to_python_reading_misread_as_quoted`), so the value is not reported a
    second time as a type error — while a value that is wrong even quoted
    (`group_wait: 30` → `"30"`, no unit) still is. Every other file is
    judged as without it; `None` (this lint's own run) changes nothing.
    """
    violations: list[str] = []
    skipped: list[str] = []
    checked = 0
    schemas = {TENANT_SCHEMA_NAME: schema}
    if platform_schema is not None:
        schemas[PLATFORM_SCHEMA_NAME] = platform_schema
    if profiles_schema is not None:
        schemas[PROFILES_SCHEMA_NAME] = profiles_schema
    extra = [s for s in (platform_schema, profiles_schema) if s is not None]
    registry = schema_registry(schema, *extra) if extra else None
    reader = _lib_parse_cache.reader_for(config_dir)
    try:
        multiline = multiline_paths(schemas)
    except MultilineMarkError as exc:
        raise _CallerError(f"the schemas: {exc}") from exc

    def _cannot_read(line: str) -> None:
        if unreadable is None:
            raise _CallerError(line)
        unreadable.append(line)

    try:
        listed = _iter_yaml_files(config_dir, reader)
    except ParseTreeError as exc:
        raise _CallerError(f"{config_dir}: cannot read the conf.d through "
                           f"`da-guard parse-tree` (ADR-203): {' '.join(str(exc).split())}")
    for entry in listed:
        rel = entry.path
        path = os.path.join(config_dir, rel)
        basename = entry.name
        if entry.is_dir and entry.problem is None:
            continue  # a directory the walk enters: its files are entries too
        if not entry.config_file:
            # Go's verdict: no config file here (#3206) — named, never skipped:
            # a link not followed, a dangling link, a directory it could not
            # list, a directory with a file's name.
            kind, message = entry.problem or ("not_regular_file", "not a config file")
            _cannot_read(_unreadable_line(rel, kind, message))
            continue
        # `_defaults.yaml` / `_defaults-multidb.yaml` … — the platform
        # default DOCUMENTS (top-level keys guarded by
        # platform-defaults.schema.json): a `_defaults` PREFIX, any case,
        # deliberately not the exact chain carrier — #1588 collapsed the two
        # once and blind review measured the damage. da-guard's answer
        # (`defaults_document`, #3206). Other `_*` files (`_routing_profiles`,
        # `_domain_policy`, `_rbac` …) have their own validators and stay
        # skipped.
        is_defaults = platform_schema is not None and entry.defaults_document
        is_profiles = (profiles_schema is not None
                       and basename in ROUTING_PROFILES_NAMES)
        # #2743 (#2509 review F3 before it, quoting only): a ROOT platform
        # file's `tenants:` block is the tenant's own values to the exporter
        # and the route generator (platform overlay) — held to the tenant
        # schema, the definition a tenant file is held to. Which files is
        # Go's verdict (`root_platform_file`), not a name rule here.
        holds_tenants = entry.root_platform_file
        if entry.reserved and not is_defaults and not is_profiles:
            # Its own shape is another validator's; only a root one's
            # `tenants:` block is read here.
            skipped.append(rel)
            if not holds_tenants:
                continue
            file_schema = None
        elif is_profiles:
            file_schema = profiles_schema
        elif is_defaults:
            file_schema = platform_schema
        else:
            file_schema = schema
        # The selection `validate-config`'s yaml_quoting row makes too — one
        # function (`_lib_io.confd_quoting_schemas`). The tenant schema's only
        # top-level key is `tenants`, `rootPlatformProfiles`' only `profiles`:
        # walking a root platform file with them reads those blocks alone.
        quoting = confd_quoting_schemas(entry, schemas)
        as_quoted = (quoting_reported_for is not None
                     and rel in quoting_reported_for)
        try:
            # #2906 review: parse-tree decides which files are read, not this
            # walk — a file it lists as `not_read` is read by nothing.
            why = reader.not_read(path)
            if why is not None:
                if not_read is not None:
                    not_read.append(f"{rel} ({why})")
                continue
            root = reader.node(path)
        except FileUnreadable as exc:
            if file_schema is None:
                continue  # a meta-file: reading it is its own validator's
            if exc.kind == "top_level_not_mapping":
                # A tenant-shaped or platform file whose top document is a
                # list / scalar is malformed — a violation, not a skip, or it
                # would escape this gate entirely.
                violations.append(
                    f"ERROR: {rel}: top-level YAML document must be a mapping "
                    f"({exc.message})")
                continue
            # Unreadable file or malformed YAML is an environment/caller
            # error, not a schema violation — exit 2, with parse-tree's kind
            # (a repeated key, several documents, a tag yaml.v3 does not
            # take: the exporter does not read that file either), after the
            # rest of the tree is checked (#3206: every finding, not the first).
            _cannot_read(_unreadable_line(rel, exc.kind, exc.message))
            continue
        except ParseTreeError as exc:
            raise _CallerError(f"{rel}: cannot read the conf.d through "
                               f"`da-guard parse-tree` (ADR-203): {' '.join(str(exc).split())}")
        if control_chars:
            violations.extend(f"ERROR: {rel}: {hit.message()}"
                              for hit in find_control_chars(root, multiline))
        # #2164: quoting, judged on parse-tree's tags (yaml.v3's verdict).
        # Tenant files AND `_defaults*` — the latter is where
        # `_routing_defaults` lives.
        for q_schema, q_name in quoting:
            if not as_quoted:
                violations.extend(misread_scalar_violations(
                    rel, root, q_schema, schemas, q_name))
                violations.extend(nondecimal_number_violations(
                    rel, root, q_schema, schemas, q_name))
            if warnings is not None:
                warnings.extend(yaml11_bool_word_warnings(rel, root, q_schema, schemas, q_name))
        try:
            doc = (_to_python_reading_misread_as_quoted(root, quoting, schemas)
                   if as_quoted else _lib_parse_tree.to_python(root))
        except ValueError as exc:
            raise _CallerError(f"{rel}: cannot read the conf.d through "
                               f"`da-guard parse-tree` (ADR-203): {exc}")
        # An empty / comment-only / null document is `{}` in parse-tree. For
        # `_defaults*` and `_routing_profiles` that is a placeholder (nothing
        # read from it), as before; a tenant file is judged by the schema.
        block_checked = False
        if holds_tenants and isinstance(doc, dict) and "tenants" in doc:
            violations.extend(platform_tenants_violations(
                rel, doc["tenants"], schema, validator))
            block_checked = True
        if (holds_tenants and platform_schema is not None
                and isinstance(doc, dict) and "profiles" in doc):
            violations.extend(platform_profiles_violations(
                rel, doc["profiles"], platform_schema, validator,
                registry if registry is not None
                else schema_registry(schema, platform_schema)))
            block_checked = True
        if block_checked and file_schema is None:
            checked += 1
            if tenants_checked is not None:
                tenants_checked.append(rel)
        if file_schema is None:
            continue
        if doc == {} and (is_defaults or is_profiles):
            doc = None
        docs = [doc]
        for doc in docs:
            if is_profiles:
                # #2245: an empty / comment-only `_routing_profiles.yaml` is a
                # placeholder (the generator reads no profile from it), same
                # rule as `_defaults*`; anything else must be the mapping the
                # schema describes.
                if doc is None:
                    continue
                checked += 1
                if not isinstance(doc, dict):
                    violations.append(
                        f"ERROR: {rel}: top-level YAML document must be a "
                        f"mapping (`routing_profiles:`; got {type(doc).__name__})")
                    continue
                try:
                    validator.validate(doc, profiles_schema, registry=registry)
                except validator.ValidationError as exc:
                    loc = "/".join(str(p) for p in exc.absolute_path)
                    violations.append(
                        f"ERROR: {rel}: {_explain(exc, validator)} @ /{loc}")
                continue
            if is_defaults:
                # ⛔ Delegated, not duplicated — `defaults_doc_violations` is the
                # one implementation, and the reachability gate calls the SAME
                # name over the trees this lint's --config-dir list never
                # reaches (#1443). The `None`-is-legal rule and the mapping
                # check moved into it verbatim; only the counting stays here,
                # because `checked` is this function's own bookkeeping.
                violations.extend(
                    defaults_doc_violations(rel, doc, platform_schema, validator,
                                            registry=registry))
                if isinstance(doc, dict):
                    checked += 1
                continue
            if not isinstance(doc, dict):
                # A tenant-shaped file (no `_` prefix) whose top document is a
                # list / scalar / empty (None) is malformed — flag it instead of
                # silently skipping, or it would escape this hardening gate
                # entirely (the schema below is only applied to mappings).
                violations.append(
                    f"ERROR: {rel}: top-level YAML document must be a mapping "
                    "(tenant file with a `tenants:` block; got "
                    f"{type(doc).__name__})")
                continue
            checked += 1
            try:
                validator.validate(doc, schema)
            except validator.ValidationError as exc:
                loc = "/".join(str(p) for p in exc.absolute_path)
                violations.append(f"ERROR: {rel}: {_explain(exc, validator)} @ /{loc}")
    return checked, violations, sorted(set(skipped))


def main() -> int:
    parser = ToolArgumentParser(
        description="Validate conf.d tenant YAML against tenant-config.schema.json (#880)")
    parser.add_argument("--config-dir", required=True, action="append", metavar="DIR",
                        help="conf.d directory to scan (recurses into examples/). "
                             "Repeatable — pass once per tree to cover several shipped "
                             "conf.d trees in a single gate.")
    parser.add_argument("--schema", default=_DEFAULT_SCHEMA,
                        help="Tenant JSON Schema path (default: docs/schemas/tenant-config.schema.json)")
    parser.add_argument("--platform-schema", default=_DEFAULT_PLATFORM_SCHEMA,
                        help="_defaults.yaml JSON Schema path "
                             "(default: docs/schemas/platform-defaults.schema.json)")
    parser.add_argument("--routing-profiles-schema", default=_DEFAULT_PROFILES_SCHEMA,
                        help="_routing_profiles.yaml JSON Schema path "
                             "(default: docs/schemas/routing-profiles.schema.json)")
    parser.add_argument("--ci", action="store_true",
                        help="CI mode (accepted for symmetry with sibling lints; no behaviour change)")
    args = parser.parse_args()

    for config_dir in args.config_dir:
        if not os.path.isdir(config_dir):
            print(f"ERROR: config-dir not found: {safe_label(config_dir)}",
                  file=sys.stderr)
            return EXIT_CALLER_ERROR

    try:
        with open(args.schema, encoding="utf-8") as fh:
            schema = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot load schema {safe_label(args.schema)}: "
              f"{safe_label(exc)}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    try:
        with open(args.platform_schema, encoding="utf-8") as fh:
            platform_schema = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot load platform schema "
              f"{safe_label(args.platform_schema)}: {safe_label(exc)}",
              file=sys.stderr)
        return EXIT_CALLER_ERROR

    try:
        with open(args.routing_profiles_schema, encoding="utf-8") as fh:
            profiles_schema = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot load routing-profiles schema "
              f"{safe_label(args.routing_profiles_schema)}: {safe_label(exc)}",
              file=sys.stderr)
        return EXIT_CALLER_ERROR

    # Lazy import: keep --help / invalid-args (the exit-code gate) working in a
    # jsonschema-less env.
    try:
        import jsonschema
    except ImportError:
        print("ERROR: jsonschema not installed — `pip install jsonschema` "
              "(pre-commit injects it via additional_dependencies).", file=sys.stderr)
        return EXIT_CALLER_ERROR

    # #2232: resolve the platform schema's cross-file `$ref`s BEFORE scanning,
    # so a --schema they cannot reach is rc 2 whether or not any file walks
    # into them.
    try:
        checked_schema_registry(schema, platform_schema, profiles_schema)
        require_root_profiles_definition(platform_schema)
    except UnresolvableSchemaRef as exc:
        # The unresolved $ref can sit in the platform OR the routing-profiles
        # schema (#2245); the exception names which, so the prefix stays
        # neutral and lists every schema argument.
        print(f"ERROR: schemas (--schema {safe_label(args.schema)}, "
              f"--platform-schema {safe_label(args.platform_schema)}, "
              f"--routing-profiles-schema "
              f"{safe_label(args.routing_profiles_schema)}): {safe_label(exc)}",
              file=sys.stderr)
        return EXIT_CALLER_ERROR

    # Aggregate across every --config-dir so ONE gate can cover several shipped
    # conf.d trees. Violations are prefixed with the tree they came from — with
    # more than one dir in play, a bare relpath ("cache-demo.yaml") does not say
    # which tree to go fix.
    checked = 0
    violations: list[str] = []
    warnings: list[str] = []
    skipped: list[str] = []
    not_read_all: list[str] = []
    unreadable_all: list[str] = []
    tenants_checked_all: list[str] = []
    multi = len(args.config_dir) > 1
    for config_dir in args.config_dir:
        # ADR-203 step 4: no usable da-guard is rc 2 on every tree, an empty
        # one too — not a pass because no file asked for a read.
        try:
            _lib_parse_cache.reader_for(config_dir).require()
        except ParseTreeError as exc:
            print(f"ERROR: {safe_label(config_dir)}: cannot read the conf.d through "
                  f"`da-guard parse-tree` (ADR-203): {safe_label(' '.join(str(exc).split()))}",
                  file=sys.stderr)
            return EXIT_CALLER_ERROR
        d_warnings: list[str] = []
        d_not_read: list[str] = []
        d_unreadable: list[str] = []
        d_tenants_checked: list[str] = []
        try:
            d_checked, d_violations, d_skipped = validate_dir(
                config_dir, schema, jsonschema, platform_schema, profiles_schema,
                warnings=d_warnings, not_read=d_not_read, unreadable=d_unreadable,
                tenants_checked=d_tenants_checked)
        except _CallerError as exc:
            print(f"ERROR: {safe_label(exc)}", file=sys.stderr)
            return EXIT_CALLER_ERROR
        prefix = f"{config_dir.replace(os.sep, '/')}/" if multi else ""
        unreadable_all.extend(f"{prefix}{u}" for u in d_unreadable)
        checked += d_checked
        violations.extend(v.replace("ERROR: ", f"ERROR: {prefix}", 1) for v in d_violations)
        warnings.extend(w.replace("WARN: ", f"WARN: {prefix}", 1) for w in d_warnings)
        skipped.extend(f"{prefix}{s}" for s in d_skipped)
        not_read_all.extend(f"{prefix}{s}" for s in d_not_read)
        tenants_checked_all.extend(f"{prefix}{s}" for s in d_tenants_checked)

    if skipped:
        print(f"skipped {len(skipped)} meta-file(s) not modelled by the tenant-config, "
              f"platform-defaults or routing-profiles schema (own shape/validator): "
              f"{safe_label(', '.join(skipped))}")
    if tenants_checked_all:
        # #2743 / #3647: skipped for their own shape, yet their `tenants:` /
        # `profiles:` block (root platform files) was checked and is in the
        # count below.
        print(f"  of which {len(tenants_checked_all)} root platform file(s) had their "
              f"`tenants:` / `profiles:` block checked against tenant-config.schema.json: "
              f"{safe_label(', '.join(tenants_checked_all))}")
    if not_read_all:
        print(f"skipped {len(not_read_all)} file(s) no reader reads (da-guard parse-tree's "
              f"not_read): {safe_label(', '.join(not_read_all))}")
    # #2509: printed whatever the verdict, and never a failure on their own
    # (the hook runs `verbose: true` so pre-commit shows them on a pass).
    for msg in warnings:
        print(safe_label(msg), file=sys.stderr)
    if violations:
        for msg in violations:
            print(safe_label(msg), file=sys.stderr)
        print(f"\n{len(violations)} schema violation(s) across {checked} conf.d file(s). "
              f"Fix the conf.d YAML, or the schema (docs/schemas/tenant-config.schema.json "
              f"/ platform-defaults.schema.json / routing-profiles.schema.json) if the "
              f"schema is wrong.", file=sys.stderr)
    if unreadable_all:
        # #3206: every entry the gate cannot read, all of them, after the
        # violations of the rest of the tree — exit 2: the gate cannot vouch
        # for a tree it could not read whole.
        for msg in unreadable_all:
            print(f"ERROR: {safe_label(msg)}", file=sys.stderr)
        print(f"\n{len(unreadable_all)} conf.d entr(y/ies) could not be read; the tree "
              f"was not checked whole.", file=sys.stderr)
        return EXIT_CALLER_ERROR
    if violations:
        return EXIT_VIOLATION

    tail = f" ({len(warnings)} warning(s) above)" if warnings else ""
    # #2743: the count is every document checked — tenant files, `_defaults*`,
    # `_routing_profiles` and root platform files' `tenants:` blocks — not
    # tenant files alone.
    print(f"OK: {checked} conf.d file(s) valid against the tenant-config / "
          f"platform-defaults / routing-profiles schemas{tail}")
    return EXIT_OK


def _main_in_session() -> int:
    """`main`, with one parse-tree reader per conf.d for the whole run."""
    # A judge (#3206): every entry parse-tree cannot read is its own finding,
    # named after the violations of the rest of the tree, exit 2.
    with _lib_parse_cache.session(), _lib_parse_cache.judging():
        return main()


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(_main_in_session)
