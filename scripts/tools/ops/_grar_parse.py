"""Configuration loading + parsing for generate_alertmanager_routes.

PR-3a (v2.8.0) extracted these helpers out of generate_alertmanager_routes.py
to bring the main file under the line-count cap. All symbols are re-exported
from generate_alertmanager_routes for backwards-compatible test imports.

Functions:
  _parse_platform_config(...)   → defaults / _routing_defaults / profiles / policies
  _parse_tenant_overrides(...)  → per-tenant _routing / _severity_dedup / _metadata
  _parse_config_files(dir)      → walk YAML files → raw parsed dict
  _merge_tenant_routing(...)    → 4-layer merge (defaults → profile → tenant)
  load_tenant_tree(dir)         → orchestrate the full pipeline (public entry),
                                  with the file accounting (#1460)
  tree_refusal(...)             → (rc, lines) the generator refuses a scanned
                                  tree for, in every mode
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import NamedTuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, '..'))  # Repo subdir layout
from _lib_validation import routing_disabled as _is_disabled  # noqa: E402  (#3141: the generator's own reading)
from _lib_validation import is_valid_tenant_id  # noqa: E402  (#2341 R8)
from _lib_validation import scalar_text, shown_key, shown_value  # noqa: E402  (#1560 ⑤-b: values into messages)
from _lib_validation import key_segment  # noqa: E402  (#3703: ids no rule vouched for)
from _lib_validation import shown_file  # noqa: E402  (#3703: conf.d paths into messages)
from _lib_validation import (  # noqa: E402  (#1560 ⑤-b: the one plaintext judgement)
    NEEDS_REFERENCE, PROXY_CREDENTIAL, URL_USERINFO,
    credential_shape_problems, plaintext_credential_findings, ref_path_text,
)
from _lib_python import RECEIVER_TYPES  # noqa: E402  (#1560 ⑤-b)
from _lib_constants import PLATFORM_ROUTING_KEYS  # noqa: E402  (#2904: a carrier's top-level keys)
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_io import safe_label  # noqa: E402  (#1538 output-layer escaping; #3276)
from _lib_paths import classify_path  # noqa: E402  (#3276)
# ADR-036 step 4 (#2906): every conf.d read on this path is `da-guard
# parse-tree`'s, through one reader per run (and, in the generator container,
# its content-addressed cache).
import _lib_parse_cache  # noqa: E402
# #3621: each tenant's severity dedup is the exporter's reading of it
# (`da-guard served-values --config-facts`, #4535).
import _lib_tenant_values  # noqa: E402
from _lib_parse_tree import (  # noqa: E402
    RESERVED_CLASSES, FileUnreadable, ParseTreeError, classify_names)
from _lib_confd import (  # noqa: E402
    duplicate_declarations,
    list_config_tree,
    tenant_set_unknown_note,
    overlay_platform_tenants,
    tenant_declarations,
    unusable_reason,
)

from _grar_merge import (  # noqa: E402
    ROOT_LEVEL,
    Finding,
    SecretBinding,
    credential_refusal,
    domain_policy_levels,
    merge_routing_with_defaults,
    policy_reaches,
    resolve_routing_defaults,
    skipped_entry_warning,
    visible_routing_profiles,
)
from _grar_validate import (  # noqa: E402
    duplicate_tenant_errors,
    FIELD_TYPE_ERROR_PREFIX,
    POLICY_ERROR_PREFIX,
    ROUTING_TREE_ERROR_PREFIX,
    domain_policy_problems,
    receiver_bool_type_errors,
    routing_block_file_reference_errors,
    routing_block_group_by_type_errors,
    value_type_text,
    _validate_profile_refs,
    check_domain_policies,
    check_policy_scope,
    group_by_problem_text,
    ignored_routing_keys,
    tenant_id_field,
    invalid_tenant_id_text,
    unknown_routing_keys,
    override_redundancies,
    routing_defaults_not_mapping_text,
    routing_group_by_invalid,
    routing_not_mapping_text,
    routing_not_mapping_warning,
    routing_values_not_string,
    value_not_string_message,
)
# #2503: the strict twin of the enforced routes' group_by render.
from _grar_routes import (  # noqa: E402
    enforced_group_by_problems,
    enforced_match_invalid,
    enforced_match_invalid_text,
    enforced_match_migrated_label,
    enforced_match_migrated_label_text,
    enforced_route_tenants,
)

# ADR-007 --strict fail-open closure: filenames whose content carries the
# domain policies. If such a file is unparseable, or a domain_policies
# block sits in a differently named file, the policies silently vanish —
# strict mode must surface that instead of staying green.
_POLICY_FILENAMES = ("_domain_policy.yaml", "_domain_policy.yml")

# ADR-036 step 4 (#2906): the routing reader's conversion of a conf.d file's
# parse-tree content — tenant ids are keys, so source text; a domain policy's
# `tenants:` list as source text too, so `[010]` meets tenant "010". A
# repeated key, a null key, several documents are parse-tree's `unreadable`.
# One mode for every file this reader opens.
ROUTING_READ = _lib_parse_cache.TENANT_LISTS_AS_TEXT

# What to do about a file parse-tree cannot read, by its kind
# (pkg/parsetree Kinds); any other kind gets the generic remedy.
_UNREADABLE_REMEDY = {
    "syntax_error": "repair the YAML syntax in {f}",
    "invalid_utf8": "re-save {f} as UTF-8",
    "duplicate_key": "write each key once per mapping in {f}",
    "multiple_documents": "keep one YAML document in {f} (no `---` after the first)",
    "null_key": "give every key in {f} a name (no `~:`, `null:` or empty key)",
    "top_level_not_mapping": ("{f}'s top level must be a mapping — the keys this reader "
                              "looks for (tenants, defaults, domain_policies, _routing_*) "
                              "all live at its top level"),
}


def unreadable_reason(e: FileUnreadable) -> str:
    """The reason clause of a file parse-tree could not read: its kind (the
    closed-list code, ADR-036 §2) and parse-tree's message."""
    return f"could not be read ({e.kind}): {' '.join(e.message.split())}"


def unreadable_remedy(e: FileUnreadable, fname: str) -> str:
    """What the author does about it, by kind (#3703: the file named
    through ``shown_file``)."""
    return _UNREADABLE_REMEDY.get(
        e.kind, "rewrite {f} so da-guard parse-tree can read it").format(f=shown_file(fname))


def parse_tree_failure_exit(e: ParseTreeError, config_dir: str) -> "None":
    """No usable `da-guard parse-tree` (missing, failing, a document this
    tool cannot read): nothing of the tree was read, so exit 2 — the caller
    error every tool gives a missing or failing da-guard."""
    # #3703: da-guard's line may name a non-UTF-8 entry escaped, repeated
    # here for every caller — the one exception to `shown_file`'s rule (see
    # its docstring).
    print(f"ERROR: {safe_label(config_dir)}: cannot read the conf.d through "
          f"`da-guard parse-tree` (ADR-036): {' '.join(str(e).split())}", file=sys.stderr)
    sys.exit(EXIT_CALLER_ERROR)


# #2981 (ADR-036 §3): the conf.d entries the generator service took from
# git objects whose tree mode is not a regular file's (100644 / 100755) — a
# symlink (120000), a gitlink (160000) or anything else — as {path relative
# to the conf.d root: mode}. The service does not write them into the tree
# it judges and sets them here instead, so each becomes a dropped file named
# for what it is (not_regular_file), never whatever its link text happens to
# parse as. Empty for every read of a real directory: a filesystem reader
# follows a file symlink (a Kubernetes ConfigMap mount is made of them).
_GIT_IRREGULAR: dict[str, str] = {}

_GIT_MODE_NAMES = {"120000": "a symlink", "160000": "a gitlink (submodule)"}


def set_git_irregular_entries(entries: "dict[str, str] | None") -> None:
    """Install (or, with None, clear) the git entries described above."""
    _GIT_IRREGULAR.clear()
    if entries:
        _GIT_IRREGULAR.update(entries)


#: #3354: the number of tenants the latest ``load_tenant_tree`` of this
#: process recognised (``dedup_configs`` holds every one), or None before
#: any. The generator container's judgement reads it after the generator ran,
#: for ``da_generator_tree_tenants`` — the tree size the supported scale
#: (``generator_service.SUPPORTED_TENANTS``) is compared with.
_LAST_TREE_TENANTS: "list[int | None]" = [None]


def last_tree_tenants() -> "int | None":
    """See ``_LAST_TREE_TENANTS``."""
    return _LAST_TREE_TENANTS[0]


def forget_tree_tenants() -> None:
    """Clear ``_LAST_TREE_TENANTS`` (before a run whose count is wanted)."""
    _LAST_TREE_TENANTS[0] = None


def git_irregular_reason(mode: str) -> str:
    """The reason clause of a not-regular git entry (one wording, here)."""
    what = _GIT_MODE_NAMES.get(mode, "not a regular file")
    return (f"is not a regular file (not_regular_file): git tree mode {mode}, "
            f"{what} — read from git objects, conf.d entries must be "
            f"100644 / 100755 files")


def _drop_unusable_policy(fname: str, reason: str, remedy: str, result: dict,
                          warning: str | None = None,
                          field: str | None = None) -> None:
    """Record content this reader had to drop, then warn — in one place.

    ⛔ There is more than one way for the domain policies to fall on the
    floor: the file does not decode, it does not parse, it parses into
    something that is not a mapping, or it is a fine mapping whose
    ``domain_policies:`` value is not one. **Every one of them ends with
    zero policies enforced**, which is precisely what ADR-007 ``--strict``
    exists to refuse to do quietly — so every one of them has to leave a
    record here. Before #1448 only the "does not parse" branch did.
    #3116: the record is a ``domain_policy_unusable`` field-type error, so
    the whole tree is refused in every mode, not under ``--strict`` only.

    Measured on ``generate-routes --validate --strict`` over an otherwise
    clean conf.d, with only ``_domain_policy.yaml`` varying (a routing
    config that the policy would reject; ``cd4dbd05`` is this branch's
    base)::

        _domain_policy.yaml            base rc   this branch
        absent (control)                    0        0   ← rc=0 is reachable
        valid, and violated                 1        1
        syntax error                        1        1   ← the loud sibling
        whole file is a list / scalar   1 (crash)    1
        not UTF-8                       1 (crash)    1
        `domain_policies:` is a list        0 ← !     1
        `domain_policies:` is null          0 ← !     1

    #3116: the null row no longer comes here — the schema allows a null
    ``domain_policies:`` ("no policy configured"), so the reader takes it as
    an empty mapping (rc 0, nothing to enforce).

    ⛔ The two rows marked ← ! printed ``OK: all configs valid``, on the
    base and on every release before it. They are **not** a regression this
    branch introduced; the crash rows are what this branch had to convert,
    and converting a crash into a skip without this bookkeeping is exactly
    how a crash becomes a silent pass. (An abandoned first attempt at
    #1448 did precisely that — it is not in this history, so do not go
    looking for the silent-pass state in ``git log``.)

    ⚠️ One shape is deliberately still not recorded, unchanged from before
    #1448: a policy file that parses to *nothing* — ``None`` (empty file,
    or every entry commented out) or an empty mapping ``{}``. An
    intentionally empty policy file is a legal config today, so closing
    that is a behaviour change rather than a fail-open fix, and it is
    tracked separately — see the follow-up on #1448.

    ⚠️ Two more readers used to disagree with this one; both are closed:

    * **Nested files** — closed by #2326: this loop walks the tree now, so
      ``conf.d/team-a/beta.yaml`` with a list at its top level is booked here
      too (it used to be ``validate-config`` rc=1 against
      ``generate-routes --validate --strict`` rc=0).
    * **The write plane** — closed by #2903: ``tenant-api`` no longer reads
      the policy file itself (its ``internal/policy`` let every write
      through for a null ``domain_policies:``); a write is judged by this
      generator, so this function's ``--strict`` ERROR is its verdict too.

    ⛔ "Nothing" means exactly those two. It did NOT for one round: the
    caller's ``if not data: continue`` ran *before* the shape check, so
    every falsy non-mapping (``[]``, ``0``, ``false``) fell through the gap
    between this ⚠️ and the table above — the table said such a file exits
    1, the ⚠️ said only "nothing" is exempt, and both were wrong for that
    slice. Measured: a body of ``[]`` left ``--strict`` at exit 0 with zero
    policies enforced while ``validate-config`` called the same file a
    non-mapping and exited 1.

    ⛔ *reason* and *remedy* are written by the branch that knows why the
    content dropped, not by the consumer that renders them. The consumer
    used to append one fixed sentence — "fix: repair the YAML syntax" —
    which is the right instruction for exactly one of these causes and
    sends the reader of any other one hunting for a syntax error in a file
    whose syntax is fine.
    """
    # #2326: `fname` is the path relative to the conf.d root (a policy file
    # may sit in a subdirectory), so the NAME is what decides the kind.
    if os.path.basename(fname) in _POLICY_FILENAMES:
        detail = f"{shown_file(fname)}: {reason} — fix: {remedy}"
        # setdefault, matching the sibling below: this helper is also
        # reachable from _parse_platform_config, which tests call with a
        # hand-built result dict.
        result.setdefault("policy_file_errors", []).append(
            detail.replace("\n", " "))
        # #3116: a policy file that cannot be used is `domain_policy_unusable`
        # like any other policy problem — the whole tree is refused in every
        # mode (it used to block under --strict only; a lenient run dropped
        # every policy of the file at rc 0). *field* is `domain_policies`
        # when that block is not a mapping, None when the file is unusable.
        _field_type_error(
            result, "domain_policy_unusable",
            f"domain policy file could not be used, so no policy in it is "
            f"enforced: {detail.replace(chr(10), ' ')}",
            file=fname, field=field)
    # #1538: escape at the PRINT, not in `detail` above — `detail` lands in
    # result["policy_file_errors"] -> schema_warnings -> validate-config
    # --json, whose bytes must not change (json.dumps already escapes).
    print(safe_label(warning or f"  WARN: skip {shown_file(fname)}: {reason}"),
          file=sys.stderr)


def _drop_unreadable_file(fname: str, reason: str, remedy: str, result: dict,
                          warning: str | None = None) -> None:
    """Book a WHOLE FILE this reader could not use, then drop it.

    #1460: ``_drop_unusable_policy`` above records the failure only when the
    file is a policy file — a tenant file that did not parse left one stderr
    WARN and nothing else, so ``--validate`` went on to print
    ``OK: all configs valid`` at rc=0 over a tree that was one tenant
    smaller. Measured: with ``--strict`` too, and inside the shipped
    pre-commit hook (which prints hook output only on failure) not even the
    WARN reached the screen.

    Every branch that drops a whole file — unreadable path, decode error,
    parse error, any other read failure, a top level that is not a mapping —
    goes through here, so ``files_skipped`` is the complete list and
    ``tenant_file_errors`` is its non-policy subset. The consumer in
    ``generate_alertmanager_routes.main`` derives its "read N, skipped M"
    line and its refusal from these records, never from the WARN text.

    Policy files keep their own treatment through the delegate (#3116: a
    ``domain_policy_unusable`` field-type error, refused in every mode);
    they are booked in ``files_skipped`` (a skipped file is a skipped file)
    but NOT in ``tenant_file_errors``.
    """
    result.setdefault("files_skipped", []).append((fname, reason))
    if os.path.basename(fname) not in _POLICY_FILENAMES:
        result.setdefault("tenant_file_errors", []).append(
            (fname, f"{reason} — fix: {remedy}".replace("\n", " ")))
    _drop_unusable_policy(fname, reason, remedy, result, warning=warning)


def _name_class(fname: str) -> str:
    """Go's class of *fname*'s base name (names mode, `classify_names`): for
    a caller that holds a name and no entry of a tree (#3206)."""
    base = os.path.basename(fname)
    return classify_names([base])[base].cls


def _parse_platform_config(data: dict, fname: str, result: dict, *,
                           cls: "str | None" = None) -> None:
    """Extract platform-level config from a _ prefixed YAML file.

    Handles: defaults keys, _routing_defaults, _routing_enforced,
    routing_profiles (ADR-007), domain_policies (ADR-007).
    Mutates *result* in place.

    ⛔ TWO QUESTIONS, as in the exporter's `applyBoundaryRules` since #1676:
    "is this a platform (`_`-prefixed) file" gates the routing keys, and "is
    this the defaults CARRIER" gates `defaults:` / `optional_overrides:`.
    Before, any `_` file (and, for `defaults:`, any file at all) widened the
    key universe recorded here, while the exporter serves those keys only
    from the carrier — so a root `_profiles.yaml` carrying `defaults:` passed
    here and was stripped there. (No key name is judged here any more: that
    is the shared key verdict's, ADR-038 §11; the universe is still recorded,
    with no reader in this tool.)
    Both are Go's class of the file (#3206): *cls* is the entry's (the read
    loop passes it), else the name's in names mode (`classify_names`) — no
    name rule here. Which of SEVERAL carriers is read is the caller's job —
    `_parse_config_files` never hands this function an unselected spelling
    (#1674).
    """
    if cls is None:
        cls = _name_class(fname)
    is_defaults_file = cls in RESERVED_CLASSES   # platform file (routing keys)
    is_carrier = cls == "defaults"
    # #1538: display-only alias. `fname` itself stays raw — it is used for
    # lookups (_POLICY_FILENAMES) and stored into `result`, which feeds --json.
    # #3703: through `shown_file`, the one exit of a conf.d path.
    _f = shown_file(fname)
    if is_defaults_file:
        _record_unknown_routing_keys(result, data, layer="platform", where="top level", file=fname)

    # Collect defaults keys for schema validation — from the carrier only.
    if isinstance(data.get("defaults"), dict):
        if is_carrier:
            result["defaults_keys"].update(data["defaults"].keys())
        elif data["defaults"]:
            print(f"  WARN: defaults in {_f} ignored (not a defaults carrier; "
                  "only _defaults.yaml / _defaults.yml is)", file=sys.stderr)

    # #1189 / TRK-337: keys the platform RECOGNISES but supplies no value for
    # (since #4163 only keys outside the threshold registry need listing). They
    # widen the platform's key surface, which is precisely why they are
    # honoured ONLY from _ prefixed files: a tenant naming its own keys here
    # would be self-authorising; Go strips it from tenant-owned files for the
    # same reason (applyBoundaryRules).
    if "optional_overrides" in data:
        if is_carrier:
            raw = data["optional_overrides"]
            if isinstance(raw, list):
                # ⚠️ Non-string entries are dropped LOUDLY. Go decodes this
                # field straight into []string, so the same bytes that cost
                # Python one list entry cost Go the entire file: a mapping
                # element (a stray trailing colon is enough) is an unmarshal
                # error, and the whole platform block is skipped — taking
                # `defaults:` with it. Dropping quietly here would leave CI
                # green on the config that empties the write plane.
                bad = [k for k in raw if not isinstance(k, str)]
                if bad:
                    print(f"  WARN: optional_overrides in {_f} has "
                          f"{len(bad)} non-string entr{'y' if len(bad) == 1 else 'ies'} "
                          f"({', '.join(scalar_text(k) for k in bad)}) — ignored here, but the Go exporter fails "
                          "the whole file on them", file=sys.stderr)
                result["optional_override_keys"].update(
                    k for k in raw if isinstance(k, str))
            elif raw is not None:
                print(f"  WARN: optional_overrides in {_f} must be a list, "
                      "ignoring", file=sys.stderr)
        elif data["optional_overrides"]:
            print(f"  WARN: optional_overrides in {_f} ignored "
                  "(platform-scoped; only allowed in the defaults carrier, "
                  "_defaults.yaml / _defaults.yml)",
                  file=sys.stderr)

    # Extract _routing_defaults (only from _ prefixed files)
    if "_routing_defaults" in data:
        if is_defaults_file:
            rd = data["_routing_defaults"]
            # #2412: a value that is neither a mapping nor null (a list, a
            # string, a number, a boolean) is named and contributes nothing —
            # the subdirectory reader's verdict (`_parse_nested_config`). It
            # is still stored, as None: a later root file that carries the
            # key replaces an earlier one WHOLE, whatever its value. Before,
            # the value reached `resolve_routing_defaults`' `dict(root)` and
            # the generator died with a traceback at rc 1. Null stays silent.
            # #2341 R5: and that is blocking (`WARN … skipping`; --strict
            # ERROR) — every tenant without its own `_routing` lost its
            # receiver in silence.
            if rd is not None and not isinstance(rd, dict):
                _routing_defaults_not_mapping(fname, rd, result)
                rd = None
            # #2245: ADR-007 `routes` belong to a routing profile or the
            # tenant, never to the platform-wide defaults (every tenant would
            # inherit the escalation). Dropped HERE, before any merge, so
            # neither the generator nor explain_route renders it; recorded
            # as a `WARN … skipping` line (→ schema_warnings, blocking under
            # `--validate`), like a non-boolean `_routing_enforced.enabled`.
            if isinstance(rd, dict) and "routes" in rd:
                _record_file_reference_errors(  # #3257: dropped, still judged
                    result, {"routes": rd["routes"]}, where="_routing_defaults",
                    field_prefix="_routing_defaults.", file=fname)
                rd = {k: v for k, v in rd.items() if k != "routes"}
                result.setdefault("routing_defaults_errors", []).append(
                    skipped_entry_warning(f"  WARN: _routing_defaults in {_f}: 'routes' is not "
                                          "supported here (define it in a routing profile or the "
                                          "tenant's _routing), skipping",
                                          kind="routing_defaults_routes_ignored", file=fname,
                                          field="_routing_defaults.routes"))
            _record_ignored_keys(result, rd, block="routing_defaults",
                                 where="_routing_defaults",
                                 field_prefix="_routing_defaults.", file=fname)
            result["routing_defaults"] = rd
        else:
            print(f"  WARN: _routing_defaults in {_f} ignored "
                  "(only allowed in _ prefixed files)", file=sys.stderr)

    # v1.7.0: Extract _routing_enforced (only from _ prefixed files)
    if "_routing_enforced" in data:
        if is_defaults_file:
            raw = data["_routing_enforced"]
            # ⛔ #2164: `is True`, never truthiness. PyYAML reads an unquoted
            # `n` / `y` as the STRING 'n' / 'y', and `'n'` is truthy, so
            # `enabled: n` used to switch NOC routing ON at rc 0. A missing
            # key stays "disabled".
            # ⛔ #2906: anything that is not a boolean — `"true"` and `"yes"`
            # included, and null — refuses the WHOLE tree in every mode
            # (`field_type_errors`). It used to be a `WARN … skipping` line
            # that render mode printed and then shipped a config with no
            # NOC route at rc 0; once the generator reads yaml.v3 (ADR-036
            # step 4) an unquoted `yes` is such a string too.
            enabled = raw.get("enabled", False) if isinstance(raw, dict) else None
            # #2960: `enabeld: true` leaves NOC routing off — named, as every
            # key the generator does not read, whatever `enabled` says.
            _record_ignored_keys(result, raw, block="routing_enforced",
                                 where="_routing_enforced",
                                 field_prefix="_routing_enforced.", file=fname)
            if isinstance(raw, dict) and enabled is True and enforced_match_invalid(raw):
                # #2989: a `match` that is not a list (`{severity: critical}`)
                # used to be dropped, so the NOC route took every alert. Not
                # enabled, as for a non-boolean `enabled`: an earlier root
                # file's block stays, and --validate fails on the line.
                result.setdefault("enforced_errors", []).append(
                    skipped_entry_warning(
                        "  WARN: " + enforced_match_invalid_text(f" in {_f}", raw["match"]),
                        kind="routing_enforced_match_invalid",
                        file=fname, field="_routing_enforced.match"))
            elif isinstance(raw, dict) and enabled is True:
                result["enforced_routing"] = raw
                result["enforced_routing_file"] = fname  # #4368: the block in force
            elif isinstance(raw, dict) and enabled is False:
                pass  # explicitly disabled → None
            elif isinstance(raw, dict):
                _field_type_error(
                    result, "routing_enforced_enabled_invalid",
                    f"_routing_enforced in {_f}: 'enabled' must be a boolean "
                    f"(true / false, unquoted), got {value_type_text(enabled)}",
                    file=fname, field="_routing_enforced.enabled")
            else:
                print(f"  WARN: _routing_enforced in {_f} must be a dict "
                      "with 'enabled: true', ignoring", file=sys.stderr)
        else:
            print(f"  WARN: _routing_enforced in {_f} ignored "
                  "(only allowed in _ prefixed files)", file=sys.stderr)

    _parse_profiles_and_policies(data, fname, ROOT_LEVEL, result)


def _record_ignored_keys(result: dict, obj: object, **kw) -> None:
    """#2960: name the keys *obj* carries that the generator does not read
    (`ignored_routing_keys`; → schema_warnings, blocking under `--validate`).

    #2906: called for every routing block this reader reads (a tenant's
    `_routing`, `_routing_defaults` at each level, `_routing_enforced`, each
    routing profile), so the receivers' boolean fields are judged here too
    (`_record_receiver_bool_errors`)."""
    result.setdefault("ignored_routing_keys", []).extend(ignored_routing_keys(obj, **kw))
    _record_receiver_bool_errors(result, obj, **kw)


@dataclass(frozen=True)
class FieldTypeError:
    """One #2906 field-type finding: a boolean / enum field of the wrong type
    or with an unknown value. ``kind`` is a ``FINDING_KINDS`` key; ``file``
    is root-relative; ``message`` names the place, the rule and the value."""
    kind: str
    message: str
    file: str | None = None
    tenant: str | None = None
    field: str | None = None
    policy: str | None = None


def _field_type_error(result: dict, kind: str, message: str, *,
                      file: str | None = None, tenant: str | None = None,
                      field: str | None = None, policy: str | None = None) -> None:
    """Record one #2906 field-type finding. The generator refuses the WHOLE
    tree on any of them, in every mode (`_refuse_field_type_errors`, rc 1).
    setdefault: tests call the parse helpers with hand-built result dicts."""
    result.setdefault("field_type_errors", []).append(
        FieldTypeError(kind, message, file=file, tenant=tenant, field=field,
                       policy=policy))


def field_type_findings(errors: "list[FieldTypeError]", *,
                        prefix: str = "  ") -> list[Finding]:
    """#2906: the warning-stream line of each field-type finding
    (``FIELD_TYPE_ERROR_PREFIX``, blocking in every mode). *prefix* is the
    indentation: the refusal (``field_type_errors_refusal``) prints the same
    lines under its own framing line."""
    return [Finding(f"{prefix}{FIELD_TYPE_ERROR_PREFIX} {e.message}",
                    kind=e.kind, blocks="always", tenant=e.tenant,
                    policy=e.policy, file=e.file, field=e.field)
            for e in errors]


def _record_receiver_bool_errors(result: dict, obj: object, *, block: str,
                                 where: str, field_prefix: str = "",
                                 tenant: str | None = None,
                                 file: str | None = None) -> None:
    """#2906: a receiver boolean (`send_resolved`, `require_tls`,
    `http_config.proxy_from_environment`) that is not a boolean or null —
    `"yes"` / `"true"` used to be written out as the boolean they spell.
    #3257: and a file-reference key (`*_file` / `*_ref` / `files`) anywhere
    in the routing block — Alertmanager would load it from its own container."""
    for fld, message in [
            *receiver_bool_type_errors(
                obj, block=block, where=where, field_prefix=field_prefix),
            *routing_block_file_reference_errors(
                obj, block=block, where=where, field_prefix=field_prefix)]:
        _field_type_error(result, "invalid_receiver_field",
                          f"{shown_file(file)}: {message}" if file else message,
                          file=file, tenant=tenant, field=fld)
    # #3284: a `group_by` that is not a list (`group_by: alertname`) used to
    # render no group_by at all, rc 0 in every mode; refused the same way.
    for fld, message in routing_block_group_by_type_errors(
            obj, block=block, where=where, field_prefix=field_prefix):
        _field_type_error(result, "routing_group_by_invalid",
                          f"{shown_file(file)}: {message}" if file else message,
                          file=file, tenant=tenant, field=fld)


def _record_file_reference_errors(result: dict, obj: object, *, where: str,
                                  field_prefix: str, file: str) -> None:
    """#3257: the file-reference keys of routing this reader drops or never
    reads (`_routing_defaults.routes`, routing under `defaults:` or a
    threshold profile): rendered nowhere today, refused like everywhere else."""
    for fld, message in routing_block_file_reference_errors(
            obj, block="unread", where=where, field_prefix=field_prefix):
        _field_type_error(result, "invalid_receiver_field", f"{shown_file(file)}: {message}",
                          file=file, field=fld)


def _record_unknown_routing_keys(result: dict, obj: object, **kw) -> None:
    """#2983: name the `_routing`-prefixed keys *obj* carries that the
    generator does not read in that layer (`unknown_routing_keys`; same
    channel and verdict as `_record_ignored_keys`)."""
    result.setdefault("ignored_routing_keys", []).extend(unknown_routing_keys(obj, **kw))


def _routing_defaults_not_mapping(fname: str, value: object,
                                  result: dict) -> None:
    """#2341 R5: a ``_routing_defaults`` (root or a subdirectory's carrier)
    that is neither a mapping nor null. The level contributes nothing (as
    since #2412) and the finding is blocking: a ``WARN … skipping`` line in
    every mode, an ERROR under ``--strict`` (``load_tenant_tree``)."""
    result.setdefault("routing_defaults_errors", []).append(
        skipped_entry_warning(f"  WARN: {routing_defaults_not_mapping_text(fname, value)}, skipping",
                              kind="routing_defaults_not_mapping", file=fname,
                              field="_routing_defaults"))
    result.setdefault("routing_defaults_not_mapping", []).append(
        (fname, value))


def _tree_problem(result: dict, kind: str, fname: str, field: str,
                  message: str) -> None:
    """Record one #2326 routing-tree finding: ``(kind, file, field, message)``.

    ``kind`` is the finding kind the parity matrix
    (tests/shared/routing_policy_parity_matrix.json) spells. setdefault: tests call the parse helpers
    with hand-built result dicts.
    """
    result.setdefault("routing_tree_problems", []).append(
        (kind, fname, field, message))


# #2326 kinds that make the whole tree unusable for the routing plane: the
# generator exits EXIT_CALLER_ERROR on any of them, in every mode, before
# anything is rendered. The subtree-policy finding
# (`domain_policy_out_of_scope`) is not here — it is ERROR under --strict and
# WARN otherwise, like every other domain-policy finding (ADR-007 (d)).
# `duplicate_tenant` is recorded (the parity matrix pins it) but is
# not here either: #2315 owns that refusal — `_refuse_duplicate_tenants`,
# EXIT_VIOLATION, validate-config's `tenant_uniqueness` scan — and it runs
# first, so a second spelling of the same verdict would only disagree on rc.
BLOCKING_TREE_KINDS = frozenset({
    "routing_enforced_below_root",
    "routing_defaults_null_below_root",
    "routing_profile_duplicate",
})


def _record_profiles(fname: str, level: str, profiles: dict,
                     result: dict) -> None:
    """Add one file's routing profiles at directory *level* (#2326 (c)).

    A profile NAME is unique across the whole tree: a second definition —
    another directory, or `.yml` beside `.yaml` in the same one — is a
    blocking finding and does NOT replace the first (before #2326 the later
    root file silently won).
    """
    origin = result.setdefault("routing_profile_origin", {})
    by_dir = result.setdefault("routing_profiles_by_dir", {})
    flat = result.setdefault("routing_profiles", {})
    for name, cfg in profiles.items():
        first = origin.get(name)
        if first is not None:
            _tree_problem(
                result, "routing_profile_duplicate", fname,
                f"routing_profiles.{key_segment(name)}",
                f"routing profile '{shown_key(name)}' is defined in both {shown_file(first)} and "
                f"{shown_file(fname)} — a profile name must be unique across the whole "
                f"conf.d tree (ADR-007 §Scope in a hierarchical conf.d); rename or "
                f"remove one of them")
            continue
        origin[name] = fname
        by_dir.setdefault(level, {})[name] = cfg
        flat[name] = cfg
        _record_ignored_keys(result, cfg, block="routing",
                             where=f"routing profile '{shown_key(name)}'",
                             field_prefix=f"routing_profiles.{key_segment(name)}.", file=fname)


def _refuse_nested_enforced(fname: str, result: dict) -> None:
    """#2326 (b): `_routing_enforced` in a file below the root is blocking."""
    _tree_problem(
        result, "routing_enforced_below_root", fname, "_routing_enforced",
        f"{shown_file(fname)}: _routing_enforced is read only at the conf.d root — a "
        f"NOC route scoped to one subtree is not supported (ADR-017 "
        f"Decision 9); move it to a root platform file or "
        f"delete it")


def _unselected_carrier(fname: str, chosen: str, level: str,
                        result: dict) -> None:
    """#2906: a defaults carrier the directory's selection passed over
    (da-guard parse-tree: `not_read` reason `unselected_defaults_carrier`;
    *chosen* is its `defaults_carriers` entry for the directory). No plane reads it, so whatever
    it says is not in force: a `WARN … skipping` line, blocking under
    `--validate` like every other line for config that is written and not
    rendered. The file is never opened here — its content cannot change
    the verdict (before #2906 a `_routing_enforced` in one below the root
    was read out of it and refused as `routing_enforced_below_root`)."""
    where = ("the conf.d root" if level == ROOT_LEVEL
             else f"directory {shown_file(level)}/")
    result.setdefault("unselected_carriers", []).append(skipped_entry_warning(
        f"  WARN: {shown_file(fname)} is not read: {where} has more than one defaults "
        f"carrier and only {chosen} is read, on every plane (#1674); merge "
        f"them into one file, skipping",
        kind="unselected_defaults_carrier", file=fname))


def _is_routing_key(key: object) -> bool:
    """``_routing`` or ``_routing_<…>`` — the keys this reader reads by name
    (Go: ``config.IsRoutingKey``). Narrower than the reserved ``_routing``
    prefix: ``_routingProfile`` is no routing key."""
    return isinstance(key, str) and (key == "_routing" or key.startswith("_routing_"))


def _is_routing_layer_key(key: object) -> bool:
    """``_severity_dedup`` or any key starting with ``_routing`` (Go:
    ``config.IsRoutingLayerKey``; #2914, why: ``routing_in_unread_location``
    in docs/cli-reference.md#guard). Every key the registry says the
    generator reads must be one (tests/ops/test_routing_layer_key_registry.py)."""
    return isinstance(key, str) and (key == "_severity_dedup" or key.startswith("_routing"))


def _unread_routing_fix(key: str) -> str:
    """Where *key* belongs instead (the remedy of one unread-location line)."""
    if key == "_routing":
        return ("move it to `_routing_defaults` at the top level of a conf.d root "
                "platform file (every tenant), a routing profile in "
                "`_routing_profiles.yaml` referenced by `_routing_profile` (a group), "
                "or the tenant's own file (one tenant)")
    if key == "_routing_profile":
        return ("set `_routing_profile` in the tenant's own file (or its root "
                "platform `tenants:` entry)")
    if key == "_severity_dedup":  # only reported in a threshold profile (#2914)
        return ("move `_severity_dedup` into each tenant's own file (or its root "
                "platform `tenants:` entry), then delete it from the profile")
    if key == "_routing_enforced":
        return ("move `_routing_enforced` to the top level of a conf.d ROOT platform "
                "file (not under `defaults:`, not below the root)")
    # #2904: the routing keys this reader reads at the top level of a defaults
    # CARRIER (the root's, and since #2326 a subdirectory's `_routing_defaults`;
    # `_routing_enforced` below the root is refused by `_refuse_nested_enforced`).
    if key in PLATFORM_ROUTING_KEYS:
        return f"move `{key}` to the top level of this defaults file (not under `defaults:`)"
    return ("this reader reads no such key here; move the routing to "
            "`_routing_defaults`, `_routing_profiles.yaml`, or the tenant's own `_routing`")


def _unread_routing(data: dict, fname: str, *, is_carrier: bool,
                    is_root_platform: bool, result: dict) -> None:
    """#2904 (#2291): routing keys written where this reader never reads them.

    The exporter merges such a key into every tenant's effective config, so a
    reader of the effective config sees routing no route is rendered from.
    Two places, reported as ``routing_in_unread_location``:

    1. inside the ``defaults:`` mapping of the directory's selected defaults
       carrier (root or below) — field ``defaults.<key>``;
    2. inside a threshold profile of a root platform file's ``profiles:``
       mapping (``_profile``; routing profiles are ``routing_profiles:``) —
       field ``profiles.<name>.<key>``, every key ``_is_routing_layer_key``
       accepts; a profile that is not a mapping carries none.

    Each is a ``WARN … skipping`` line (blocking under ``--validate``, as the
    #2326 F3 shape of this kind is) and a routing-tree record for the parity
    matrix. Keys in name order, profiles in name order. A profile name and a
    key are the author's text (#3703): ``key_segment`` in the field,
    ``shown_key`` in the message.
    """
    # A `_routing*` key at the TOP level of a `_` file — a carrier with no
    # `defaults:` mapping included — is routing_key_ignored instead (#2983,
    # _record_unknown_routing_keys), so each key is named once.
    found: list[tuple[str, str, str]] = []   # (field, key, why)
    if is_carrier:
        block = data.get("defaults")
        if isinstance(block, dict):
            found.extend(
                (f"defaults.{key_segment(k)}", k,
                 "a defaults block is merged into every tenant's effective "
                 "config, but the route generator never reads routing from it")
                for k in sorted(k for k in block if _is_routing_key(k)))
    profiles = data.get("profiles") if is_root_platform else None
    if isinstance(profiles, dict):
        for name in sorted((n for n in profiles if isinstance(n, str))):
            body = profiles[name]
            if not isinstance(body, dict):
                continue
            found.extend(
                (f"profiles.{key_segment(name)}.{key_segment(k)}", k,
                 f"a threshold profile fills its keys into the tenants on "
                 f"`_profile: {shown_key(name)}`, but the route generator never reads "
                 f"routing or severity dedup from it, and the exporter does "
                 f"not apply it either (#2914)")
                for k in sorted(k for k in body if _is_routing_layer_key(k)))
    # #3257: routing written here is rendered nowhere, but a file-reference
    # key in it refuses the tree as it does in a routing block that is read.
    unread = []
    if is_carrier and isinstance(data.get("defaults"), dict):
        unread.append(("defaults.", data["defaults"], _is_routing_key))
    if isinstance(profiles, dict):
        unread.extend((f"profiles.{key_segment(n)}.", profiles[n], _is_routing_layer_key)
                      for n in sorted(n for n in profiles if isinstance(n, str))
                      if isinstance(profiles[n], dict))
    for prefix, holder, is_key in unread:
        for k in sorted(k for k in holder if is_key(k)):
            _record_file_reference_errors(result, holder[k], where=f"{prefix}{key_segment(k)}",
                                          field_prefix=f"{prefix}{key_segment(k)}.", file=fname)
    for fld, key, why in found:
        text = f"{shown_file(fname)}: {fld} is not rendered — {why}; {_unread_routing_fix(key)}"
        result.setdefault("routing_defaults_errors", []).append(
            skipped_entry_warning(f"  WARN: {text}, skipping",
                                  kind="routing_in_unread_location", file=fname,
                                  field=fld))
        _tree_problem(result, "routing_in_unread_location", fname, fld, text)


def _parse_nested_config(data: dict, fname: str, level: str,
                         is_level_carrier: bool, result: dict, *,
                         reserved: "bool | None" = None) -> None:
    """The routing-plane keys of one file BELOW the conf.d root (#2326).

    ADR-017 Decision 9:

    * `_routing_defaults` is read from the directory's defaults CARRIER
      only (the one `_defaults.yaml` / `.yml` the threshold chain reads), at
      the top level of the document, and joins the chain of the tenants at
      and below that directory. `receiver` / `overrides` written as null
      there is blocking: every tenant below without its own would lose it.
    * `_routing_enforced` in ANY file below the root is blocking.
    * routing profiles and domain policies below the root:
      `_parse_profiles_and_policies`.
    * the carrier's `defaults:` widens the key universe of the tenants below
      it, as the root carrier's does for every tenant.

    *reserved*: whether the file is a platform (`_`) file — the entry's Go
    class (the read loop passes it), else the name's (`classify_names`).
    """
    _f = shown_file(fname)  # #3703: the one exit of a conf.d path
    if reserved is None:
        reserved = _name_class(fname) in RESERVED_CLASSES
    if reserved:
        _record_unknown_routing_keys(result, data, layer="platform", where="top level", file=fname)

    if "_routing_enforced" in data:
        _refuse_nested_enforced(fname, result)

    if "_routing_defaults" in data:
        rd = data["_routing_defaults"]
        if not is_level_carrier and reserved:
            # #2326 review F3: at the root this very file WOULD be read (any
            # root `_` file carries `_routing_defaults`), so moving it into a
            # subdirectory silently drops it — the #2291 "routing where
            # nothing reads it" class, reported as
            # `routing_in_unread_location`: a `WARN … skipping`
            # line, blocking under `--validate` like `_routing_defaults.routes`.
            result.setdefault("routing_defaults_errors", []).append(
                skipped_entry_warning(f"  WARN: _routing_defaults in {_f} is not read: below the "
                                      f"conf.d root only the directory's defaults carrier "
                                      f"(_defaults.yaml / _defaults.yml) carries it — move it there, "
                                      f"skipping",
                                      kind="routing_in_unread_location", file=fname,
                                      field="_routing_defaults"))
            _tree_problem(
                result, "routing_in_unread_location", fname,
                "_routing_defaults",
                f"{_f}: _routing_defaults is not read below the root "
                f"outside the directory's defaults carrier")
        elif not is_level_carrier:
            print(f"  WARN: _routing_defaults in {_f} ignored (below the "
                  "conf.d root only the directory's defaults carrier, "
                  "_defaults.yaml / _defaults.yml, is read)", file=sys.stderr)
        elif rd is None:
            pass   # an empty key: this level contributes nothing
        elif not isinstance(rd, dict):
            _routing_defaults_not_mapping(fname, rd, result)   # #2341 R5
        else:
            # #2245, as at the root: `routes` never belong to the defaults.
            if "routes" in rd:
                _record_file_reference_errors(  # #3257: dropped, still judged
                    result, {"routes": rd["routes"]}, where="_routing_defaults",
                    field_prefix="_routing_defaults.", file=fname)
                rd = {k: v for k, v in rd.items() if k != "routes"}
                result.setdefault("routing_defaults_errors", []).append(
                    skipped_entry_warning(f"  WARN: _routing_defaults in {_f}: 'routes' is not "
                                          "supported here (define it in a routing profile or the "
                                          "tenant's _routing), skipping",
                                          kind="routing_defaults_routes_ignored", file=fname,
                                          field="_routing_defaults.routes"))
            _record_ignored_keys(result, rd, block="routing_defaults",
                                 where="_routing_defaults",
                                 field_prefix="_routing_defaults.", file=fname)
            for key in ("receiver", "overrides"):
                if key in rd and rd[key] is None:
                    _tree_problem(
                        result, "routing_defaults_null_below_root", fname,
                        f"_routing_defaults.{key}",
                        f"{_f}: _routing_defaults.{key} is null — below "
                        f"the conf.d root that takes the {key} away from "
                        f"every tenant under {shown_file(level)}/ that does not set its "
                        f"own, and their alerts fall silently to the "
                        f"catch-all (ADR-017 Decision 9); set "
                        f"a value or remove the key")
            result.setdefault("routing_defaults_levels", {})[level] = rd

    if isinstance(data.get("defaults"), dict):
        if is_level_carrier:
            result.setdefault("defaults_keys_by_dir", {})[level] = set(
                data["defaults"].keys())
        elif data["defaults"]:
            print(f"  WARN: defaults in {_f} ignored (not a defaults carrier; "
                  "only _defaults.yaml / _defaults.yml is)", file=sys.stderr)

    _parse_profiles_and_policies(data, fname, level, result)


def _record_policy_problems(fname: str, policies: dict, result: dict) -> None:
    """#3116: every reason a domain policy of *fname* cannot be enforced as
    written (``domain_policy_problems``: the policy, `tenants` or
    `constraints` of the wrong shape, a list constraint that is not a list,
    an entry that is not a receiver type / tenant id, an unreadable duration
    bound, a `require_critical_escalation` that is not a boolean).

    Each is a ``domain_policy_unusable`` field-type error: the generator
    refuses the WHOLE tree on any of them, in every mode. Most used to be
    reported under `--strict` only (#2906 began with
    `require_critical_escalation`), so a lenient run switched the policy or
    the constraint off at rc 0.
    """
    for name, policy in policies.items():
        for fld, message in domain_policy_problems(policy):
            _field_type_error(
                result, "domain_policy_unusable",
                f"{shown_file(fname)}: domain_policy '{shown_key(name)}': {message}",
                file=fname, policy=key_segment(name), field=fld)


def _parse_profiles_and_policies(data: dict, fname: str, level: str,
                                 result: dict) -> None:
    """`routing_profiles` / `domain_policies` of one file at directory *level*.

    Same file-name rules at every level (ADR-007): profiles only from
    `_routing_profiles.yaml` / `.yml`, policies only from
    `_domain_policy.yaml` / `.yml`. Below the root they are scoped to the
    subtree they sit in (#2326 (c), (d)).
    """
    _f = shown_file(fname)  # #3703: the one exit of a conf.d path
    base = os.path.basename(fname)

    # v2.1.0 ADR-007: Extract routing_profiles (only from _routing_profiles.yaml)
    if "routing_profiles" in data:
        if base in ("_routing_profiles.yaml", "_routing_profiles.yml"):
            profiles = data["routing_profiles"]
            if isinstance(profiles, dict) and level == ROOT_LEVEL:
                _record_profiles(fname, level, profiles, result)
            elif isinstance(profiles, dict):
                # Recorded after every root file (`_parse_config_files`):
                # which definition of a duplicated name is "first" must not
                # depend on whether a directory's name sorts before `_` —
                # root files first, then the tree in name order.
                result.setdefault("_nested_profile_defs", []).append(
                    (fname, level, profiles))
            else:
                # #2904: a finding (routing_profiles_unusable, warn), not a
                # bare stderr print. Never blocking.
                result.setdefault("routing_profiles_errors", []).append(Finding(
                    f"  WARN: routing_profiles in {_f} must be a mapping of "
                    f"profile name to routing, got {type(profiles).__name__} — "
                    f"no routing profile in this file is applied, ignoring",
                    kind="routing_profiles_unusable", blocks="never",
                    file=fname, field="routing_profiles"))
                _tree_problem(
                    result, "routing_profiles_unusable", fname,
                    "routing_profiles",
                    f"{_f}: routing_profiles must be a mapping, got "
                    f"{type(profiles).__name__}; no profile in it is applied")
        else:
            print(f"  WARN: routing_profiles in {_f} ignored "
                  "(only allowed in _routing_profiles.yaml)", file=sys.stderr)

    # v2.1.0 ADR-007: Extract domain_policies (only from _domain_policy.yaml)
    if "domain_policies" in data:
        dp_fname = fname
        if base in _POLICY_FILENAMES:
            policies = data["domain_policies"]
            if isinstance(policies, dict):
                _record_policy_problems(fname, policies, result)
            if isinstance(policies, dict) and level == ROOT_LEVEL:
                result["domain_policies"].update(policies)
            elif isinstance(policies, dict):
                # #2326 (d): scoped to the subtree, judged apart from the
                # root's (additively) in load_tenant_tree.
                result.setdefault("domain_policies_by_dir", {}).setdefault(
                    level, {}).update(policies)
                origin = result.setdefault("domain_policy_origin", {})
                for name in policies:
                    origin[(level, name)] = fname
            elif policies is None:
                # #3116: `domain_policies:` with no value is legal in the
                # schema ("an empty or null map is legal"): no policy, as
                # an empty mapping. It used to be dropped as unusable.
                pass
            else:
                # #1448: the file decodes, parses, and is a mapping — and
                # every domain policy still ends up on the floor. Same
                # consequence as an unparseable file, so it goes through the
                # same bookkeeping; before this it printed a WARN nobody
                # reads and `--strict` exited 0 with `OK: all configs valid`.
                _drop_unusable_policy(
                    dp_fname,
                    f"'domain_policies:' must be a mapping of domain name to "
                    f"policy, got {type(policies).__name__} — the whole block "
                    f"is ignored",
                    f"indent each domain under `domain_policies:` in "
                    f"{_f}",
                    result,
                    warning=f"  WARN: domain_policies in {_f} must be a "
                            f"dict, ignoring",
                    field="domain_policies")
        else:
            # #3126: a block in a file policies are not read from is as
            # unenforceable as one the generator cannot parse, so it is the
            # same `domain_policy_unusable` field-type error — the whole tree
            # is refused in every mode. It used to be a stderr WARN plus a
            # --strict-only ERROR, so a lenient run rendered at rc 0 with the
            # policy silently off. The KEY decides, not its value: nothing in
            # this file is ever read as a policy, an empty block included.
            target = shown_file(str(PurePosixPath(fname).parent / "_domain_policy.yaml"))
            _field_type_error(
                result, "domain_policy_unusable",
                f"{_f}: a domain_policies block is not read from this "
                f"file — domain policies are read only from "
                f"_domain_policy.yaml / _domain_policy.yml (the conf.d root, "
                f"or a subdirectory for its subtree), so no policy in it is "
                f"enforced — fix: move the domain_policies block into "
                f"{target}",
                file=fname, field="domain_policies")


def routing_profile_ref(tenant: str, value: object) -> tuple[str | None, str | None]:
    """#3269: a tenant's ``_routing_profile`` as ``(name, error)``.

    A profile NAME, so a string: ``(value.strip(), None)`` — an empty string
    names nothing, ``(None, None)``, as does null (not set). Any other value —
    a mapping such as ``{default: p1, overrides: [...]}`` (a time window no
    reserved key supports), a number, a boolean, a list — is ``(None,
    message)``: the generator refuses the whole tree on it
    (``routing_profile_invalid``) and check_routing_profiles reports the same
    message. It used to be skipped in silence, the tenant falling back to the
    default route while the file read as if it named a profile.
    """
    if isinstance(value, str):
        return (value.strip() if value else None), None
    if value is None:
        return None, None
    return None, (f"tenant '{tenant}': _routing_profile must be a routing profile "
                  f"name (a string), got {value_type_text(value)} — a reserved key "
                  f"takes no time window or expires (#3269); write the name alone")


#: #4277: the words `_routing_migrated` takes; absent (or null) is `shadow`.
ROUTING_MIGRATED_STATES = ("shadow", "active")


def routing_migrated_state(tenant: str, value: object) -> tuple[str | None, str | None]:
    """→ (state, None) or (None, why) for a tenant's `_routing_migrated`
    (#4277): `shadow` (also when absent or null) or `active`. Any other value
    — another word, a boolean, a mapping — is refused (`routing_migrated_
    invalid`): guessing either state would page someone, or no one, wrongly."""
    if value is None:
        return "shadow", None
    if isinstance(value, str) and value in ROUTING_MIGRATED_STATES:
        return value, None
    # The value is not shown — its type only, as for `_routing_profile`: a
    # reserved key's value never reaches a message (the canary matrices).
    return None, (f"tenant '{safe_label(tenant)}': _routing_migrated must be one of "
                  f"{', '.join(ROUTING_MIGRATED_STATES)} (absent means shadow), got "
                  f"{value_type_text(value)}")


def _parse_tenant_overrides(tenant: str, overrides: dict, result: dict) -> None:
    """Extract per-tenant config from a tenant overrides dict.

    Handles: tenant keys, _routing_profile (ADR-007), _routing (explicit or
    disabled). `_metadata` is not read (#3043), nor is `_severity_dedup`
    (#3621: the tenant joins the dedup tenant set here; its mode is Go's,
    `_resolve_severity_dedup`).
    Mutates *result* in place.
    """
    result["all_tenants"].append(tenant)

    # Collect tenant keys for schema validation
    if tenant not in result["tenant_keys"]:
        result["tenant_keys"][tenant] = set()
    result["tenant_keys"][tenant].update(overrides.keys())
    _record_unknown_routing_keys(result, overrides, layer="tenant", where=tenant, tenant=tenant)

    # v2.1.0 ADR-007: Extract _routing_profile reference
    # ⛔ #3269: judged by `routing_profile_ref` (check_routing_profiles reads
    # it too); a value that is not a name refuses the whole tree.
    rp_name, rp_error = routing_profile_ref(tenant, overrides.get("_routing_profile"))
    if rp_name is not None:
        result["tenant_profile_refs"][tenant] = rp_name
    if rp_error is not None:
        _field_type_error(result, "routing_profile_invalid", rp_error,
                          tenant=tenant, field="_routing_profile")

    # #4277: where its migrated alerts go. Read before a `_routing: disable`
    # returns below: the state is the tenant's whatever its own routing is.
    state, state_error = routing_migrated_state(tenant, overrides.get("_routing_migrated"))
    if state_error is not None:
        _field_type_error(result, "routing_migrated_invalid", state_error,
                          tenant=tenant, field="_routing_migrated")
    elif state == "active":
        result.setdefault("migrated_active", set()).add(tenant)

    # Severity dedup (#3621): the tenant joins the dedup tenant set here;
    # its mode is the exporter's own reading of `_severity_dedup` — its
    # merge of every layer and its resolver's words — filled in by
    # `_resolve_severity_dedup` once the whole tree is read. No word list or
    # merge of its own: the generator used to keep both (#2906) beside Go's.
    result["dedup_configs"][tenant] = None

    # #3043: `_metadata` is not read here — nothing the generator renders
    # uses it (the exporter serves it as tenant_metadata_info).

    # Routing: "disable" string → skip routing
    routing = overrides.get("_routing")
    if isinstance(routing, str) and _is_disabled(routing):
        result["disabled_tenants"].add(tenant)
        return

    if isinstance(routing, dict):
        if routing:
            result["explicit_routing"][tenant] = routing
            _record_ignored_keys(result, routing, block="routing",
                                 where=f"{tenant}: _routing", tenant=tenant)
    elif "_routing" in overrides:
        # #2341 R5: neither a mapping nor a disabling string (`"slack"`, a
        # list, null, an unquoted `false` / `off` / `no`, which PyYAML reads
        # as a boolean). It used to fall through to the defaults route in
        # silence; now the tenant renders NO route (the routing it wrote
        # cannot be read, and guessing "defaults" or "off" is both wrong)
        # and the line below is blocking (`WARN … skipping`).
        result.setdefault("routing_refused", {})[tenant] = routing


def _parse_config_files(config_dir: str, reader: "_lib_parse_cache.ConfdReader | None" = None
                        ) -> dict:
    """Parse all YAML files in config_dir and extract raw data.

    ADR-036 step 4 (#2906): each file's content is `da-guard parse-tree`'s
    (*reader*; the session's reader of *config_dir* when None). A file
    parse-tree cannot read is booked as skipped with its kind; no usable
    da-guard exits 2 (``parse_tree_failure_exit``).

    Returns a dict with keys:
        all_tenants, defaults_keys, routing_defaults, enforced_routing,
        explicit_routing, disabled_tenants, dedup_configs,
        tenant_keys, routing_profiles, domain_policies, tenant_profile_refs.

    Delegates to:
        _parse_platform_config() — platform-level keys from _ prefixed files
        _parse_tenant_overrides() — per-tenant overrides from tenant sections
    """
    result = {
        "all_tenants": [],
        "defaults_keys": set(),
        "optional_override_keys": set(),  # #1189: declared, platform-valueless
        "routing_defaults": {},
        "enforced_routing": None,
        "explicit_routing": {},
        "disabled_tenants": set(),
        "dedup_configs": {},
        "tenant_keys": {},
        "routing_profiles": {},      # v2.1.0 ADR-007: named routing configs
        "domain_policies": {},       # v2.1.0 ADR-007: domain compliance constraints
        "tenant_profile_refs": {},   # v2.1.0 ADR-007: tenant → profile name
        "policy_file_errors": [],    # ADR-007: unusable _domain_policy.yaml (#3116: refused in every mode)
        # #1460: whole-file accounting. `files_read` counts config files this
        # reader parsed (a mapping, or an empty document); `files_skipped`
        # is every (fname, reason) it had to drop; `tenant_file_errors` is
        # the non-policy subset of those, with the remedy attached.
        "files_read": 0,
        "files_skipped": [],
        "tenant_file_errors": [],
        # #2326: the routing plane across directory levels. `tenant_dirs` is
        # each tenant's directory relative to the root ("." = the root);
        # `routing_defaults_levels` / `routing_profiles_by_dir` /
        # `domain_policies_by_dir` hold what each level contributes (the root's
        # `_routing_defaults` and policies stay in the keys above);
        # `routing_tree_problems` is (kind, file, field, message) per finding.
        "tenant_dirs": {},
        "routing_defaults_levels": {},
        "routing_profiles_by_dir": {},
        "routing_profile_origin": {},
        "domain_policies_by_dir": {},
        "domain_policy_origin": {},
        "defaults_keys_by_dir": {},
        "routing_tree_problems": [],
        # #2906: a boolean / enum field of the wrong type or an unknown
        # value, one dict per finding (`_field_type_error`) — refused whole.
        "field_type_errors": [],
        "tenant_declarations": [],   # (file, tenant id) per tenant-file key
        # #2315: {tenant_id: [file, ...]} for every id two tenant files declare.
        "duplicate_tenants": {},
        # #1560 ⑤-b: `credential_facts` of every file read, judged as it is read.
        "credential_facts": [],
    }

    # #3276; #3755: a tree its CLI declared was judged there, once
    # (`_lib_parse_cache.declared_trees`) — not again here. A library caller
    # with no declaration (the generator container, tests) still is.
    config_dir_problem = (None if _lib_parse_cache.judged(config_dir) else
                          classify_path(config_dir, "dir", lang="en", flag="--config-dir"))
    if config_dir_problem is not None:
        print(f"ERROR: {config_dir_problem.message}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    # #2326 (ADR-016 §Decision item 3, ADR-017 Decision 9): this reader walks the WHOLE
    # tree, with the walker every other reader of the threshold plane uses
    # (`list_config_tree`: hidden directories pruned, directory symlinks
    # reported). Until #2326 it was flat — a tenant in a subdirectory got no
    # route at rc 0 while threshold-exporter served its thresholds. ONE walk
    # answers both "what to read" and "what could not be read" — since #3206
    # the reader's own listing (Go's per-path `role`): the entries of the
    # document every file below is read from, never a second walk.
    if reader is None:
        reader = _lib_parse_cache.reader_for(config_dir)
    try:
        reader.require()
        listing = list_config_tree(config_dir, reader=reader)
    except ParseTreeError as e:
        parse_tree_failure_exit(e, config_dir)

    # #1469: name the config-named things that are not readable files (a
    # DIRECTORY called `beta.yaml`, a broken symlink, an unreadable file)
    # BEFORE the read loop, because the loop below no longer meets them —
    # the walk drops them from `files`, as it should. Dropping them silently
    # would have been one signal fewer than this reader gave before the
    # enumerators were unified, so the record is kept, through the same
    # `_drop_unusable_policy` bookkeeping every other dropped file uses.
    # Since #2326 that includes a directory the walk could not enter and a
    # directory symlink it does not follow: every tenant under either is
    # absent from this run, which is the #1460 refusal's own shape.
    unusable = listing.unusable

    # ⛔ THE ROOT ITSELF, before anything else. `list_config_tree` reports
    # a conf.d root it could not list (a `chmod 111` directory: traversable,
    # not readable) by returning the root — which means this reader saw ZERO
    # files, not "no tenants are configured".
    #
    # Left to fall through, that is a silent green: the loop below prints one
    # stderr WARN, the read loop finds nothing, and `main` reports "No tenants
    # found in config directory." and exits 0. `.github/workflows/validate.yaml`
    # runs `generate-routes --validate --strict` as a REQUIRED check, and
    # GitHub Actions does not fail a step for stderr output — so an unreadable
    # conf.d would turn that gate green with zero routes.
    #
    # ⚠️ Measured, and it is a REGRESSION this change set introduced: before
    # `unusable_config_paths` grew its `except OSError` the same input raised
    # `PermissionError` out of `root.iterdir()` and the process died with a
    # traceback. rc went 1 → 0. Catching the exception was right; letting the
    # caller treat "unreadable" as "empty" was not.
    #
    # EXIT_CALLER_ERROR, matching the `not os.path.isdir` guard a few lines up:
    # both mean "the directory you pointed me at is not usable as input", which
    # is a different statement from "your configuration has a finding".
    root_path = Path(config_dir)
    if any(p == root_path for p in unusable):
        print(f"ERROR: config directory could not be read: {config_dir} — "
              f"{unusable_reason(root_path, listing.listing)}. Nothing was scanned, so an "
              f"empty result here would mean 'unreadable', not 'no tenants'.",
              file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    def _rel(p: Path) -> str:
        # Root-relative POSIX path: a root file keeps its bare name, so every
        # message about a flat tree reads exactly as it did before #2326.
        return p.relative_to(root_path).as_posix()

    for bad in unusable:
        rel = _rel(bad)
        _drop_unreadable_file(
            rel, unusable_reason(bad, listing.listing),
            f"remove {shown_file(rel)} or replace it with a readable YAML file",
            result)
    # #2981: entries the generator service read from git as not regular files.
    for rel, mode in sorted(_GIT_IRREGULAR.items()):
        _drop_unreadable_file(
            rel, git_irregular_reason(mode),
            f"commit {shown_file(rel)} as a regular file (its content in place of the "
            f"link), or remove it",
            result)

    # #1469: ONE predicate for "what is a config file", shared with
    # `check_yaml_syntax` — the walker's own list.
    # #1674: ONE carrier per directory, chosen by the rule every exporter
    # plane reads. Any other carrier spelling is ignored WHOLE, as the
    # exporter ignores it — never opened — and named once, as its own
    # finding (#2906). ⛔ Which file that is, is parse-tree's verdict
    # (`ConfdReader.not_read` / `carrier`), never a Python selection:
    # a second implementation of the rule that read a file parse-tree lists
    # in `not_read` would die rc 2 on `NotSelected` (#2906 review).
    # #1982: every tenant entry of every file, in read order, applied AFTER
    # the loop — see `_apply_tenant_entries`.
    tenant_entries: list[tuple[str, object, dict]] = []
    # The files of `tenant_entries` Go classes platform (`_`) files (#3206).
    platform_files: set[str] = set()
    listed = listing.files
    try:
        _read, not_read = reader.split_not_read(listed)
        skipped_by_dir: dict[Path, list[Path]] = {}
        for p in listed:  # directories in walk order, as the findings were
            skipped_by_dir.setdefault(p.parent, [])
        for p, _why in not_read:
            skipped_by_dir[p.parent].append(p)
        # #2906: each carrier not selected is a finding, the only report of
        # it on this path, so the one fact is printed once, by the stream.
        for d, skipped_here in skipped_by_dir.items():
            if not skipped_here:
                continue
            chosen = reader.carrier(d)
            for p in sorted(skipped_here, key=_rel):
                # #3703: *chosen* is message text — its path through shown_file.
                _unselected_carrier(_rel(p), shown_file(_rel(chosen)) if chosen is not None
                                    else "another carrier",
                                    PurePosixPath(_rel(p)).parent.as_posix(), result)
    except ParseTreeError as e:
        parse_tree_failure_exit(e, config_dir)
    skipped_set = {p for p, _why in not_read}
    # Under the generator container's cache: every read below that would
    # miss is parsed in ONE parse-tree run, not one run (and one walk of the
    # whole tree) per file — the cache's entries are unchanged
    # (`ConfdReader.prefetch_reads`; ADR-036 §3, #3206): the loop's routing
    # read of each file, and the tenant declarations' read of each tenant
    # file (`tenant_declarations`, `declared_tenants`). Not the skipped
    # ones: they are never read, so they would miss on every judgement.
    try:
        if _lib_parse_cache.active() is not None:
            reader.prefetch_reads(
                [(p, ROUTING_READ) for p in listed if p not in skipped_set]
                + [(rel, _lib_parse_cache.VALUES)
                   for rel in _lib_parse_cache.tenant_scope(reader).files])
    except ParseTreeError as e:
        parse_tree_failure_exit(e, config_dir)
    for path_p in listed:
        fname = _rel(path_p)
        level = PurePosixPath(fname).parent.as_posix()
        if path_p in skipped_set:
            # The unselected spelling: named above (#2906, a finding), never
            # opened. A carrier parse-tree cannot read is not here: the read
            # below books it as skipped.
            continue
        # Not in `not_read`: a defaults-named file here is its directory's
        # selected carrier (or one the read below drops as unreadable).
        # Which file is a carrier or a platform file is Go's class (#3206).
        entry = listing.listing.entry(fname)
        is_carrier = entry.cls == "defaults"
        is_reserved = entry.reserved
        # ADR-036 step 4 (#2906): the content is parse-tree's. A file it
        # cannot read (`unreadable`: a syntax error, a repeated key — the
        # exporter's yaml.v3 rejects that file —, a null key, several
        # documents, a top level that is not a mapping, not UTF-8, …) is
        # dropped WHOLE and booked with its kind. An empty file is {}.
        try:
            data = reader.read(path_p, ROUTING_READ)
        except FileUnreadable as e:
            _drop_unreadable_file(fname, unreadable_reason(e),
                                  unreadable_remedy(e, fname), result)
            continue
        except ParseTreeError as e:
            parse_tree_failure_exit(e, config_dir)
        except ValueError as e:
            # A tag or shape `to_python` does not read: check_shape refuses
            # those first, so this is a da-guard this tool does not match.
            parse_tree_failure_exit(ParseTreeError(str(e)), config_dir)

        # #1460: read — a mapping (an empty file is an empty mapping).
        result["files_read"] += 1
        # #1560 ⑤-b: the credentials this file writes, judged on its own
        # values now, before anything below merges a layer into another.
        if isinstance(data, dict):
            result["credential_facts"].extend(credential_facts(fname, data, entry))

        if not data:
            continue

        # #2904: routing where nothing reads it. `is_carrier`: this
        # directory's selected carrier (an unselected spelling never got here).
        _unread_routing(
            data, fname,
            is_carrier=is_carrier,
            is_root_platform=level == ROOT_LEVEL and is_reserved,
            result=result)

        if level == ROOT_LEVEL:
            _parse_platform_config(data, fname, result, cls=entry.cls)
        else:
            _parse_nested_config(data, fname, level, is_carrier, result,
                                 reserved=is_reserved)

        if "tenants" not in data:
            continue

        # #2326 (f): the `tenants:` block of a platform file BELOW the root is
        # read by no plane (ADR-017 Decision 5); threshold-exporter WARNs about
        # it, and so does this reader now that it opens the file.
        if level != ROOT_LEVEL and is_reserved:
            if data.get("tenants"):
                print(f"  WARN: {shown_file(fname)}: 'tenants:' block ignored "
                      f"— a platform file below the conf.d root supplies no "
                      f"per-tenant values on any plane (only root platform "
                      f"files do); set the keys in the tenant's own file",
                      file=sys.stderr)
            continue

        # `is None`, not the get() default: `tenants:` with every entry
        # commented out parses to None, and the default only fires when the
        # key is absent — the `"tenants" not in data` check above already let
        # that through. #1447: this raised AttributeError and killed the run.
        # (An earlier revision wrote this as `data.get("tenants") or {}` and
        # the comment still said `or {}` after the code stopped doing it.)
        raw_tenants = data.get("tenants")
        if raw_tenants is None:
            # ⛔ Says so rather than passing silently. Commenting a tenant
            # out is a legitimate way to disable it, so this is not an
            # error and the exit code does not change — but "I disabled it"
            # and "I commented out one threshold and took the block with
            # it" produce byte-identical files, and the sibling branch
            # below already warns for a wrong-shaped `tenants:`. Before
            # this, only the null spelling was silent.
            print(f"  WARN: {shown_file(fname)}: 'tenants:' is declared but empty — no "
                  f"tenant is loaded from this file", file=sys.stderr)
            continue
        tenants = raw_tenants
        if not isinstance(tenants, dict):
            # ⚠️ THE ASYMMETRY IS THE POINT, and this reader is the lenient
            # side. Go declares this field
            # `map[string]map[string]ScheduledValue`
            # (`ThresholdConfig.Tenants`, `pkg/config/types.go`), so a sequence here is a
            # `yaml.TypeError`, `parsePartialConfig` returns ok=false
            # (`flat_scanner.go`) and the **entire file is dropped** —
            # taking `defaults:` with it, which this loop has already
            # harvested a few lines above. Same bytes: CI green here, empty
            # platform defaults in the exporter. That is verbatim the hazard
            # the `optional_overrides` branch of this same function warns
            # about, and this branch used to be a crash rather than a skip,
            # so the quiet version is new.
            #
            # #1460 (blind review): a WARN alone left this a whole-file loss
            # that `--validate` still called OK — every tenant in the file
            # vanishes here, and the exporter drops the file outright. Book
            # it like the other whole-file drops; `files_read` was counted
            # at parse time, so take it back the way the non-mapping branch
            # above does.
            result["files_read"] -= 1
            _drop_unreadable_file(
                fname,
                f"'tenants' must be a mapping, got {type(tenants).__name__} "
                f"— no tenant in this file is loaded here, and the Go "
                f"exporter drops the WHOLE file on it (including its "
                f"`defaults:`)",
                f"make `tenants:` in {shown_file(fname)} a mapping of "
                f"<tenant>: {{<key>: <value>}}",
                result)
            continue
        for tenant, overrides in tenants.items():
            # #2326 review F2: a DECLARATION is the key, whatever its value —
            # the exporter walker's rule (`TreeFile.TenantIDs` are the keys of
            # `tenants:`; a null body declares the tenant too). Recorded before
            # the shape check below, which only decides what gets LOADED, so
            # `a/ta.yaml: {tenants: {ta: ~}}` beside `b/ta.yaml` is still the
            # duplicate the exporter refuses.
            if is_reserved:
                platform_files.add(fname)
            else:
                result.setdefault("tenant_declarations", []).append(
                    (fname, tenant))
            if not isinstance(overrides, dict):
                # Per-ENTRY, not per-file: the other tenants in this file
                # are fine, so this stays out of the file booking — but it
                # was silent before, and a tenant whose block is a list or a
                # scalar simply did not exist as far as routing went.
                # #3621: recorded, so the tenant-set comparison with the
                # exporter's (`_resolve_severity_dedup`) does not count a
                # tenant this reader declines to load on purpose — the
                # exporter loads a null body as a tenant with no keys.
                if not is_reserved:
                    result.setdefault("unloaded_tenants", set()).add(tenant)
                # #3703: the id of a body that is not loaded is whatever
                # the author wrote — shown_key, not the text.
                print(f"  WARN: {shown_file(fname)}: tenant "
                      f"'{shown_key(str(tenant))}' must be a mapping, got "
                      f"{type(overrides).__name__} — that tenant is not "
                      f"loaded", file=sys.stderr)
                continue
            tenant_entries.append((fname, tenant, overrides))

    for nested_def in result.pop("_nested_profile_defs", []):
        _record_profiles(*nested_def, result)
    # #2315: validate-config's `tenant_uniqueness` scan, called — not
    # re-derived — so the two tools agree on every duplicate. It walks the
    # whole tree, as the exporter does, although this reader routes the root.
    try:
        result["duplicate_tenants"] = duplicate_declarations(
            tenant_declarations(config_dir, reader)[0])
    except ParseTreeError as e:
        parse_tree_failure_exit(e, config_dir)
    _apply_tenant_entries(config_dir, tenant_entries, result, reader,
                          platform=platform_files)
    _resolve_severity_dedup(config_dir, result, reader)
    return result


def _refused_before_dedup(result: dict) -> bool:
    """Whether the tree is refused for a reason judged before the
    severity-dedup reading (#3621): a tenant file this reader dropped
    (#1460), a tenant declared twice (#2315 — the exporter's load rejects
    such a tree too), a blocking routing-tree error (#2326). The tenant sets
    cannot be compared then, and the tree renders nothing either way."""
    return bool(result.get("tenant_file_errors") or result.get("duplicate_tenants")
                or any(p[0] in BLOCKING_TREE_KINDS
                       for p in result.get("routing_tree_problems") or ()))


def severity_dedup_failure_exit(message: str, config_dir: str) -> "None":
    """No usable `da-guard served-values --config-facts` (missing, older
    than this tool, failing), or a tree whose tenants this reader and the
    exporter do not agree on: no tenant's severity dedup is known, so exit 2
    — as for `parse_tree_failure_exit`."""
    print(f"ERROR: {safe_label(config_dir)}: cannot read each tenant's _severity_dedup "
          f"as the exporter reads it (`da-guard served-values --config-facts`, #3621): "
          f"{' '.join(message.split())}", file=sys.stderr)
    sys.exit(EXIT_CALLER_ERROR)


def _dedup_value_shown(problem: "_lib_tenant_values.SeverityDedupProblem") -> str:
    """The value of *problem* as a message shows it (#1560 ⑤-b): through
    ``shown_value``, then Go's own words — a fixed sentence that quotes no
    value (#3703: ``LayerValueProblem.Problem``), printed as it is."""
    return f"{shown_value(problem.value)} ({problem.problem})"


def _resolve_severity_dedup(config_dir: str, result: dict,
                            reader: "_lib_parse_cache.ConfdReader | None" = None) -> None:
    """#3621: each tenant's severity-dedup mode, by the exporter's own
    reading — one `da-guard served-values --config-facts` of *config_dir*
    per tree load (#4535). That reading, or the `DaGuardError` that stopped
    it, is kept as ``result["served_facts"]`` (``TenantTree.served_facts``):
    the route generator's custom-alert delivery check reads the same one
    rather than the tree a second time.

    ``dedup_configs[tenant]`` becomes Go's mode ("enable" / "disable"). Every
    run compares the tenant sets: this reader's (``dedup_configs``) and the
    exporter's, less the ids this reader refuses (``invalid_tenant_ids``,
    refused on their own) and the entries it declines to load
    (``unloaded_tenants``); any other difference — a file the exporter's
    load drops, a reader bug — is exit 2 naming who is on which side. A
    value the exporter does not read, and one written with a schedule (of
    which it reads the `default` alone), refuse the whole tree in every mode
    (``severity_dedup_invalid``), wherever written. A da-guard that cannot
    answer is exit 2 (``severity_dedup_failure_exit``). Not asked when the
    tree is already refused (``_refused_before_dedup``): then Go's mode is
    taken where it has the tenant (None elsewhere, or when it cannot answer)
    and nothing is compared or refused.
    """
    dedup = result["dedup_configs"]
    binary = getattr(reader, "binary", None)
    try:
        # partial: a file the exporter's load drops is named, not raised —
        # the tenant sets are compared below; the delivery check asks for
        # the whole tree itself (`whole_served_facts`).
        tree = _lib_tenant_values.load_served_facts(config_dir, binary=binary, partial=True)
    except (_lib_tenant_values.DaGuardNotFoundError, _lib_tenant_values.DaGuardError) as e:
        result["served_facts"] = e
        tree = e
    else:
        result["served_facts"] = tree
    if _refused_before_dedup(result):
        # Best effort only: a reader that still lists such a tree's routes
        # (validate-config's rows) gets Go's mode where Go has the tenant;
        # nothing is compared or refused here, and a failure is no finding.
        if isinstance(tree, BaseException):
            return
        for tenant in dedup:
            dedup[tenant] = tree.tenants[tenant].severity_dedup if tenant in tree.tenants else None
        return
    if isinstance(tree, BaseException):
        e = tree
        if not dedup and isinstance(e, _lib_tenant_values.DaGuardError) and not e.binary_fault:
            # The exporter's load rejects a tree this reader loaded no tenant
            # from (no config file at all): no mode to read, nothing to
            # compare — the tree is judged for that by the other readers.
            return
        severity_dedup_failure_exit(str(e), config_dir)
        return  # unreachable: severity_dedup_failure_exit exits
    ours = set(dedup)
    # A null body in the tenant file still loads here when a platform entry
    # gives the tenant a mapping: excused only when it is not ours.
    excused = (set(result.get("invalid_tenant_ids", ())) | result.get("unloaded_tenants", set())) - ours
    theirs = set(tree.tenants) - excused
    if ours != theirs:
        def names(ids: "set[str]") -> str:
            return ", ".join(safe_label(shown_key(t)) for t in sorted(ids, key=str)) or "none"
        dropped = [*tree.parse_failed, *(u.file for u in tree.unreadable)]
        sides = (f"only the generator: {names(ours - theirs)}; only the exporter: "
                 f"{names(theirs - ours)}")
        severity_dedup_failure_exit(
            (f"the exporter's load drops {', '.join(shown_file(f) for f in dropped)}, so it "
             f"does not load the tenants the route generator does ({sides}) — fix the file(s)"
             if dropped else
             f"internal error: the route generator and the exporter do not load the same "
             f"tenants ({sides})"), config_dir)
    for tenant in dedup:
        dedup[tenant] = tree.tenants[tenant].severity_dedup
    layer_text = {"tenant": "tenant", "platform_tenants": "platform tenants: entry",
                  "profile": "profile"}
    for p in tree.severity_dedup_problems:
        _field_type_error(
            result, "severity_dedup_invalid",
            f"{shown_file(p.file)}: {layer_text.get(p.layer, p.layer)} '{shown_key(p.owner)}': "
            f"_severity_dedup {_dedup_value_shown(p)} — the exporter serves enable for it "
            f"(da-guard served-values --config-facts); write enable or disable",
            file=p.file, tenant=tenant_id_field(p.owner) if p.layer != "profile" else None,
            field="_severity_dedup")
    for e in tree.severity_dedup_schedules:
        _field_type_error(
            result, "severity_dedup_invalid",
            f"{shown_file(e.file)}: {e.section}.{shown_key(e.owner)}._severity_dedup is written with a time "
            f"window or expires (`overrides:` / `expires:` / `reason:`) — a reserved key takes "
            f"no schedule: the exporter reads its `default` alone and ignores the rest "
            f"(#3269; da-guard served-values --config-facts); write the value alone",
            file=e.file, tenant=tenant_id_field(e.owner) if e.section == "tenants" else None,
            field="_severity_dedup")


def _declared_ids(config_dir: str, reader: "_lib_parse_cache.ConfdReader | None",
                  unknown: list) -> set:
    """The ids the tree's tenant files declare (`_lib_parse_cache.
    declared_tenants`, both halves of Go's `TenantScope`) through this run's
    reader; what leaves the set open is appended to *unknown*. No usable
    parse-tree exits 2 (`parse_tree_failure_exit`)."""
    if reader is None:
        reader = _lib_parse_cache.reader_for(config_dir)
    try:
        declared, open_ = _lib_parse_cache.declared_tenants(reader)
    except ParseTreeError as e:
        parse_tree_failure_exit(e, config_dir)
        raise  # unreachable: parse_tree_failure_exit exits
    unknown.extend(open_)
    return set(declared)


def _apply_tenant_entries(config_dir: str, entries: list, result: dict,
                          reader: "_lib_parse_cache.ConfdReader | None" = None, *,
                          platform: "set[str]") -> None:
    """Hand each tenant ONE merged block: platform file first, tenant file wins.

    ⛔ THIS USED TO RUN PER FILE, AND THE FILENAME DECIDED WHO WON. A root
    platform file's `tenants:` block is the platform's per-tenant default;
    the tenant's own file overrides it key by key. Called once per file,
    `_parse_tenant_overrides` let whichever file sorted LAST win — and it
    treats a key the file does not write as that key's default, so a tenant
    file silent on `_severity_dedup` RESET the platform's `disable` to
    `enable`. Measured: platform `_severity_dedup: disable`, tenant file
    `tx.yaml` silent → `enable`; the same tenant file named `TX.yaml` or
    `0tx.yaml` (sorting before `_`) → `disable`. And `all_tenants` listed the
    tenant once per file. The exporter's flat plane merges in the same order
    (`sortFlatMergeOrder`), so the two planes agree whatever the file is called.

    A platform entry for a tenant no tenant file declares (anywhere in the
    tree — Go's `TenantScope`, both halves) is dropped and named: a platform
    file cannot create a tenant. *platform*: the files of *entries* Go
    classes platform (`_`) files (the read loop's entries' class).
    """
    unknown: list = []
    merged, orphans = overlay_platform_tenants(
        entries, lambda: _declared_ids(config_dir, reader, unknown), platform=platform)
    for fname, tenant in orphans:
        # #3703: an id no tenant file declares is whatever the platform
        # file's author wrote — shown_key / key_segment, not the text.
        print(f"  WARN: {shown_file(fname)}: tenants.{key_segment(str(tenant))} "
              f"ignored — no tenant file declares tenant "
              f"'{shown_key(str(tenant))}'{tenant_set_unknown_note(unknown)}; a platform "
              f"file can only provide defaults for a tenant that already exists",
              file=sys.stderr)
    # #2326: where each tenant lives (its tenant file's directory, relative to
    # the root) decides which routing layers and domain policies reach it —
    # and one tenant id declared by two tenant files is blocking (e): the
    # exporter rejects such a tree (DuplicateTenantError), and the per-file
    # merge above would otherwise route a blend of both blocks. The second
    # file in walk order is the one named, as `DuplicateTenantError.PathB`.
    declared: dict = {}
    # Every declaration by a tenant file (F2: including a body that is not a
    # mapping and so is not loaded); a caller that hands `entries` without
    # that record (a hand-built result in a test) falls back to the entries.
    if "tenant_declarations" in result:
        decls = result["tenant_declarations"]
    else:
        decls = [(f, t) for f, t, _o in entries if f not in platform]
    for fname, tenant in decls:
        declared.setdefault(tenant, []).append(fname)
    dirs = result.setdefault("tenant_dirs", {})
    for tenant, files in declared.items():
        dirs.setdefault(tenant, PurePosixPath(files[0]).parent.as_posix())
    for tenant, files in sorted(duplicate_declarations(declared).items(),
                                key=lambda kv: str(kv[0])):
        first, second = declared[tenant][0], declared[tenant][1]
        _tree_problem(
            result, "duplicate_tenant", second, f"tenants.{key_segment(str(tenant))}",
            f"duplicate tenant id '{shown_key(str(tenant))}': declared in both "
            f"{shown_file(first)} and {shown_file(second)} — threshold-exporter rejects a "
            f"tree that declares one tenant in two files (DuplicateTenantError), and routes "
            f"built from a blend of both would match neither; keep the tenant in "
            f"one file ({', '.join(shown_file(f) for f in files)})")
    # ADR-035 §3: an invalid id is judged on the DECLARATIONS — every key a
    # tenant file puts under `tenants:`, a body that is not a mapping (null,
    # a scalar) included — not on the loaded set: such a body is never
    # loaded, and judging only what loaded let `Team_D:` (null) through to
    # rc 0 in every mode. Shared with validate-config through the
    # `invalid_tenant_ids` record below.
    for tenant in declared:
        if not is_valid_tenant_id(tenant):
            result.setdefault("invalid_tenant_ids", []).append(tenant)
            # #3703: where it is declared — the finding's `file`.
            result.setdefault("invalid_tenant_id_files", {})[tenant] = list(declared[tenant])
    # First-appearance order, as the per-file loop produced it.
    for tenant in dict.fromkeys(t for _f, t, _o in entries):
        if tenant not in merged:
            continue  # an orphan, named above
        if not is_valid_tenant_id(tenant):
            # #2341 R8: nothing at all is rendered for it — no route, no
            # receiver, no inhibit rule, in every mode (an empty id became
            # `tenant=""`, which Alertmanager matches on alerts WITHOUT a
            # tenant label: platform alerts were routed to `tenant-`).
            result.setdefault("invalid_tenant_ids", []).append(tenant)
            continue
        _parse_tenant_overrides(tenant, merged[tenant], result)


def _merge_tenant_routing(parsed: dict, routing_defaults: dict) -> dict[str, dict]:
    """Merge routing defaults with explicit tenant routing configs.

    v2.1.0 ADR-007: Four-layer merge pipeline:
      1. _routing_defaults → global defaults
      2. routing_profiles[ref] → team/domain shared config (if _routing_profile set)
      3. tenant _routing → per-tenant overrides
      4. _routing_enforced → NOC immutable override (applied later in generate_routes)

    #2326: layer 1 is a CHAIN — the root's `_routing_defaults` (the
    *routing_defaults* argument), then each subdirectory level's on the way
    to the tenant's directory, shallow per top-level key, deeper wins — and
    layer 2 resolves against the profiles visible from that directory
    (`resolve_routing_defaults` / `visible_routing_profiles` in _grar_merge).

    Returns routing_configs dict {tenant: merged_routing}.
    """
    profile_refs = parsed.get("tenant_profile_refs", {})
    tenant_dirs = parsed.get("tenant_dirs", {})

    routing_configs = {}
    seen_tenants = set()
    for tenant in sorted(set(parsed["all_tenants"])):
        if (tenant in parsed["disabled_tenants"] or tenant in seen_tenants
                or tenant in parsed.get("routing_refused", {})):
            continue
        seen_tenants.add(tenant)
        level = tenant_dirs.get(tenant, ROOT_LEVEL)

        # Layer 1: Start with routing defaults (root, then each level down)
        base = resolve_routing_defaults(parsed, level,
                                        routing_defaults or {})
        profiles = visible_routing_profiles(parsed, level)

        # Layer 2: Merge routing profile (if referenced)
        if tenant in profile_refs:
            profile_name = profile_refs[tenant]
            if profile_name in profiles:
                profile_cfg = profiles[profile_name]
                if isinstance(profile_cfg, dict):
                    for k, v in profile_cfg.items():
                        base[k] = v
            # Warning for unknown profile is emitted by _validate_profile_refs()

        # Layer 3: Merge explicit tenant routing overrides
        tenant_routing = parsed["explicit_routing"].get(tenant)

        # Only produce a routing config if there's something to route
        if tenant_routing or base:
            routing_configs[tenant] = merge_routing_with_defaults(
                base, tenant_routing, tenant)

    return routing_configs


@dataclass
class TenantTree:
    """What ``load_tenant_tree`` read, plus what it could NOT read (#1460).

    Callers read the fields by name; there is no positional form (#2906:
    the former 5-tuple's last slot had been a constant ``{}`` since #3043).

    * ``routing_configs`` — {tenant: routing config} for tenants with
      ``_routing`` (the 4-layer merge: defaults → profile → tenant).
    * ``dedup_configs`` — {tenant: "enable"|"disable"} for ALL tenants
      (default "enable"); its keys are the generator's tenant set — what a
      ``{{tenant}}`` ``_routing_enforced`` expands over (#2519) — every
      valid id loaded, even one with no ``_routing``.
    * ``schema_warnings`` — the validation warning/error stream.
    * ``enforced_routing`` — the platform ``_routing_enforced`` or None.

    The accounting fields are the reason this type exists: a consumer that
    only got the first four cannot tell "two tenants" from "three tenants,
    one of which did not parse", and that gap is how a smaller tree was
    reported as a valid one.

    * ``files_read`` — config files parsed (a mapping or an empty document).
    * ``files_skipped`` — ``(fname, reason)`` for every file dropped, policy
      files included.
    * ``tenant_file_errors`` — the non-policy subset of ``files_skipped``,
      ``(fname, reason-with-remedy)``. Non-empty means the tree below is
      INCOMPLETE and no verdict over it should be reported as a success.
    """
    routing_configs: dict[str, dict]
    dedup_configs: dict[str, str]
    schema_warnings: list[str]
    enforced_routing: dict | None
    files_read: int = 0
    files_skipped: list[tuple[str, str]] = field(default_factory=list)
    tenant_file_errors: list[tuple[str, str]] = field(default_factory=list)
    # #2326: every routing-tree finding, ``(kind, file, field, message)`` —
    # the blocking kinds (`BLOCKING_TREE_KINDS`, see ``routing_tree_errors``)
    # and the subtree-policy finding (d). ``file`` is root-relative.
    routing_tree_problems: list[tuple[str, str, str, str]] = field(
        default_factory=list)

    @property
    def routing_tree_errors(self) -> list[tuple[str, str, str, str]]:
        """The #2326 findings that refuse the whole tree (rc 2, every mode)."""
        return [p for p in self.routing_tree_problems
                if p[0] in BLOCKING_TREE_KINDS]
    # #2315: {tenant_id: [file, ...]} — ids two tenant files declare
    # (`_lib_confd.tenant_declarations`, validate-config's own scan).
    duplicate_tenants: dict[str, list[str]] = field(default_factory=dict)
    # ADR-035 §3: declared tenant ids `is_valid_tenant_id` refuses, sorted.
    # Nothing is rendered for them here; the generator refuses the whole
    # tree on them in every mode (`_refuse_invalid_tenant_ids`).
    invalid_tenant_ids: list[str] = field(default_factory=list)
    # #3703: {id: [file, ...]} — the tenant files declaring each of them.
    invalid_tenant_id_files: dict[str, list[str]] = field(default_factory=dict)
    # #2906: boolean / enum fields of the wrong type or with an unknown
    # value (`_field_type_error` dicts). The generator refuses the whole
    # tree on them in every mode (`_refuse_field_type_errors`).
    field_type_errors: list[FieldTypeError] = field(default_factory=list)
    # #2906: the defaults carriers no plane reads (`unselected_defaults_carrier`
    # Findings, also in `schema_warnings`) — kept apart for
    # `print_reader_warnings`.
    unselected_carriers: list[Finding] = field(default_factory=list)
    # #1211: the tenants whose own `_routing` is `disable` (an explicit
    # opt-out, as opposed to having no `_routing` at all).
    routing_disabled: frozenset[str] = frozenset()
    # #4277: the tenants whose `_routing_migrated` is `active` — their
    # da_migrated="true" alerts route like their other alerts; every other
    # tenant's stay in the shadow receiver (`_build_migrated_alert_routes`).
    migrated_active: frozenset[str] = frozenset()
    # #1560 ⑤-b: every credential a file writes out, and every place whose
    # receivers cannot be judged (`CredentialFact`, judged as each file was
    # read) — `credential_findings` turns them into the run's findings.
    credential_facts: list = field(default_factory=list)
    # #4535: the run's ONE `da-guard served-values --config-facts` reading
    # of the tree (partial: a file the exporter's load drops is named in
    # it), or the `DaGuardError` that stopped it — what the severity-dedup
    # stage read (`_resolve_severity_dedup`); None when the load stopped
    # before it.
    served_facts: "_lib_tenant_values.ServedFacts | BaseException | None" = None


def policy_level_source(parsed: dict, level: str) -> str:
    """The policy file(s) a subtree *level*'s ``domain_policies`` came from,
    as ``check_policy_scope`` names them (#2326 (d))."""
    origin = parsed.get("domain_policy_origin", {})
    files = sorted({origin[(lv, n)] for (lv, n) in origin if lv == level})
    # #3703: message text — each path through shown_file.
    return " / ".join(shown_file(f) for f in files) or f"{shown_file(level)}/"


def load_tenant_tree(
    config_dir: str,
    *,
    strict_policies: bool = False,
    reader: "_lib_parse_cache.ConfdReader | None" = None,
    secrets: SecretBinding | None = None,
    allowed_domains: "list[str] | None" = None,
) -> TenantTree:
    """Load and parse every tenant file of *config_dir* into a ``TenantTree``.

    The pipeline:
      1. Parse all .yaml/.yml files in config_dir (``_parse_config_files``)
      2. Merge _routing_defaults with tenant _routing overrides
         (``_merge_tenant_routing``)
      3. Validate tenant keys against defaults (checks for typos)
      4. Resolve routing profile references (ADR-007)
      5. Validate domain policies against resolved routes (ADR-007);
         with strict_policies=True violations are emitted as ERROR
         (blocking for the --strict CLI/CI path) instead of WARN.

    Configuration hierarchy (4 layers): Layer 0 ``_routing_defaults`` from
    ``_``-prefixed files; Layer 1 the ``_routing_profile`` reference; Layer 2
    the profile resolved from ``_routing_profiles.yaml``; Layer 3 explicit
    tenant ``_routing`` overrides.

    Exit 2 on an unusable directory. A file this reader dropped is returned
    as data (``TenantTree.tenant_file_errors`` / ``files_skipped``, #1460),
    not only as a stderr WARN line — a consumer whose verdict depends on the
    tree being complete must look at them. *reader*: as for
    ``_parse_config_files`` (the session's reader of *config_dir* when None).
    *secrets* / *allowed_domains*: the binding the caller's render builds
    receivers with, so the ``--strict`` judgement of ``_routing_enforced``
    judges the receiver the render builds.
    """
    parsed = _parse_config_files(config_dir, reader)

    routing_configs = _merge_tenant_routing(
        parsed, parsed["routing_defaults"])

    tenant_dirs = parsed.get("tenant_dirs", {})
    # #2326: the blocking routing-tree findings come FIRST in the stream, so a
    # reader of --validate / validate-config sees why the tree is refused
    # before the findings that follow from it.
    # #2766: each one a Finding with the record's own kind / file / field.
    schema_warnings = [
        Finding(f"  {ROUTING_TREE_ERROR_PREFIX} {msg}", kind=kind,
                blocks="always", file=_f, field=_fld)
        for kind, _f, _fld, msg in parsed.get("routing_tree_problems", [])
        if kind in BLOCKING_TREE_KINDS]
    # #2906: the field-type findings, blocking in every mode as well.
    field_type_errors = list(parsed.get("field_type_errors", []))
    schema_warnings.extend(field_type_findings(field_type_errors))

    # ADR-038 §11: whether a tenant key is read is the shared key verdict's
    # (`--validate`, validate-config); this tool judges no key names.

    # v2.1.0 ADR-007: Validate profile references
    schema_warnings.extend(_validate_profile_refs(parsed))

    # #2989: a `_routing_enforced.match` that is not a list. The line carries
    # "WARN … skipping", so `--validate` (and with it validate-config's
    # routes row) fails on it; render mode prints it and renders without
    # NOC. (#2906: a non-boolean `enabled` is a field-type finding, above —
    # refused whole.)
    schema_warnings.extend(parsed.get("enforced_errors", []))
    # #4368: a matcher of the enforced block in force on the label only
    # migrated alerts carry — rendered as written, so a warning in every
    # mode that never blocks (as an override's unknown metric_group, #3692).
    enforced_file = parsed.get("enforced_routing_file")
    for idx, op in enforced_match_migrated_label(parsed["enforced_routing"]):
        schema_warnings.append(Finding(
            "  WARN: " + enforced_match_migrated_label_text(
                f" in {shown_file(enforced_file)}", idx, op),
            kind="routing_enforced_match_migrated", blocks="never",
            file=enforced_file, field=f"_routing_enforced.match[{idx}]"))
    # #2245: `_routing_defaults.routes` — dropped at parse, same blocking line.
    # #2904: routing written where nothing reads it (routing_in_unread_location)
    # rides the same list, so it blocks `--validate` the same way.
    schema_warnings.extend(parsed.get("routing_defaults_errors", []))
    # #2960: keys a routing block carries that the generator does not read.
    schema_warnings.extend(parsed.get("ignored_routing_keys", []))
    # #2906: a defaults carrier no plane reads (unselected_defaults_carrier),
    # blocking under `--validate` the same way.
    schema_warnings.extend(parsed.get("unselected_carriers", []))
    # #2904: a `routing_profiles:` block that is not a mapping — no profile in
    # it is applied: routing_profiles_unusable, a warning that never blocks;
    # the tenants that reference one of its
    # profiles get the unknown-profile line besides.
    schema_warnings.extend(parsed.get("routing_profiles_errors", []))
    # #2904: overrides that change nothing (duplicate_override_matcher /
    # redundant_override_receiver): a warning in every mode, never blocking,
    # judged on the RESOLVED routing.
    for tenant, rc in sorted(routing_configs.items()):
        for kind, fld, text in override_redundancies(rc):
            schema_warnings.append(Finding(
                f"  WARN: {tenant}: {text}", kind=kind, blocks="never",
                tenant=tenant, field=fld))
    # #2341 R5: a tenant `_routing` that is neither a mapping nor a disabling
    # string — the tenant renders no route; blocking like the lines above.
    refused = parsed.get("routing_refused", {})
    for tenant in sorted(refused, key=str):
        schema_warnings.append(routing_not_mapping_warning(tenant, refused[tenant]))
    # #2341 R8: a tenant id the routing plane refuses — nothing rendered.
    invalid_ids = sorted(set(parsed.get("invalid_tenant_ids", [])), key=str)
    id_files = parsed.get("invalid_tenant_id_files", {})
    for tenant in invalid_ids:
        files = id_files.get(tenant, ())
        schema_warnings.append(skipped_entry_warning(
            f"  WARN: {invalid_tenant_id_text(tenant, files)}, skipping",
            kind="invalid_tenant_id", tenant=tenant_id_field(tenant),
            file=files[0] if files else None))

    # v2.1.0 ADR-007: Validate domain policies against resolved routing.
    # #2326 (d): a policy file below the root applies to the tenants of its
    # own subtree only, judged ADDITIVELY with the root's and every other
    # level's — each level is its own check_domain_policies call over the
    # tenants it reaches, so a tenant meets every policy above it and a
    # subtree can only tighten. An entry naming a tenant outside the subtree
    # is its own finding (ERROR under --strict, WARN otherwise).
    # `domain_policy_levels` / `policy_reaches` are shared with
    # `explain_route --trace` (#2435), so the trace applies the same set.
    tree_problems = list(parsed.get("routing_tree_problems", []))
    origin = parsed.get("domain_policy_origin", {})
    for level, policies in domain_policy_levels(parsed):
        reachable = {t: rc for t, rc in routing_configs.items()
                     if policy_reaches(level, t, tenant_dirs)}
        if level == ROOT_LEVEL:
            # The root reaches every tenant: no scope finding to make.
            schema_warnings.extend(check_domain_policies(
                reachable, policies, strict=strict_policies))
            continue
        source = policy_level_source(parsed, level)
        msgs, rows = check_policy_scope(
            level, policies, tenant_dirs, source=source, strict=strict_policies,
            policy_files={d: origin[(level, d)] for d in policies
                          if (level, d) in origin})
        schema_warnings.extend(msgs)
        for domain, tenant in rows:
            tree_problems.append((
                "domain_policy_out_of_scope", origin.get((level, domain), source),
                f"domain_policies.{key_segment(domain)}.tenants",
                f"domain policy '{shown_key(domain)}' names tenant '{tenant}' outside "
                f"{shown_file(level)}/"))
        schema_warnings.extend(
            check_domain_policies(reachable, policies, strict=strict_policies))

    # (#3116 / #3126: a _domain_policy.yaml that cannot be used, and a
    # domain_policies block in a file policies are not read from, are not
    # --strict ERRORs here: both are field_type_errors, refused in every mode.)
    # #2431: a matcher value (`routes[i].match.<label>`, `overrides[i].
    # alertname` / `metric_group`) of the RESOLVED routing that PyYAML does
    # not read as a string is a blocking ERROR too (tenant-api's writes get
    # this verdict from the generator itself); without --strict the generator keeps its legacy
    # behaviour (routes: WARN + skip; overrides: truthiness + str()).
    # #2503: a bad group_by element (not a string as PyYAML reads it, empty,
    # repeated, `...` mixed with labels) of the resolved routing or of
    # `_routing_enforced` is a blocking ERROR too (kind
    # routing_group_by_invalid); without --strict the
    # generator drops the element with a `WARN … skipping` line instead.
    if strict_policies:
        # #2766: the strict twins of classified lines carry the same kind,
        # so a finding's kind never depends on --strict.
        for tenant in invalid_ids:  # #2341 R8
            files = id_files.get(tenant, ())
            schema_warnings.append(Finding(
                f"  {POLICY_ERROR_PREFIX} {invalid_tenant_id_text(tenant, files)}",
                kind="invalid_tenant_id", blocks="strict",
                tenant=tenant_id_field(tenant), file=files[0] if files else None))
        # #2341 R5: the same two shapes as a blocking ERROR under --strict.
        for tenant in sorted(refused, key=str):
            schema_warnings.append(Finding(
                f"  {POLICY_ERROR_PREFIX} tenant '{tenant}': "
                f"{routing_not_mapping_text(refused[tenant])}",
                kind="routing_not_mapping", blocks="strict", tenant=tenant,
                field="_routing"))
        for fname, value in parsed.get("routing_defaults_not_mapping", []):
            schema_warnings.append(Finding(
                f"  {POLICY_ERROR_PREFIX} "
                f"{routing_defaults_not_mapping_text(fname, value)}",
                kind="routing_defaults_not_mapping", blocks="strict",
                file=fname, field="_routing_defaults"))
        for tenant, rc in sorted(routing_configs.items()):
            for fld, value in routing_values_not_string(rc):
                schema_warnings.append(Finding(
                    f"  {POLICY_ERROR_PREFIX} "
                    f"{value_not_string_message(tenant, fld, value)}",
                    kind="routing_value_not_string", blocks="strict",
                    tenant=tenant, field=fld))
            for fld, kind, value in routing_group_by_invalid(rc):
                schema_warnings.append(Finding(
                    f"  {POLICY_ERROR_PREFIX} tenant '{tenant}': "
                    f"{group_by_problem_text(fld, kind, value)}",
                    kind="routing_group_by_invalid", blocks="strict",
                    tenant=tenant, field=fld))
        # Only the enforced routes the generator renders, the `{{tenant}}`
        # shape per tenant after substitution (#2503 round 2, F1 / F4) — over
        # every tenant it recognises, routed or not (#2519).
        for ctx, idx, kind, value in enforced_group_by_problems(
                parsed["enforced_routing"], enforced_route_tenants(
                    routing_configs, parsed["dedup_configs"]),
                secrets=secrets, allowed_domains=allowed_domains):
            schema_warnings.append(Finding(
                f"  {POLICY_ERROR_PREFIX} {ctx}: "
                f"{group_by_problem_text(f'group_by[{idx}]', kind, value)}",
                kind="routing_group_by_invalid", blocks="strict",
                field=f"_routing_enforced.group_by[{idx}]"))

    _LAST_TREE_TENANTS[0] = len(parsed["dedup_configs"])
    return TenantTree(
        routing_configs, parsed["dedup_configs"], schema_warnings,
        parsed["enforced_routing"],
        files_read=parsed.get("files_read", 0),
        files_skipped=list(parsed.get("files_skipped", [])),
        tenant_file_errors=list(parsed.get("tenant_file_errors", [])),
        routing_tree_problems=tree_problems,
        duplicate_tenants=dict(parsed.get("duplicate_tenants", {})),
        invalid_tenant_ids=invalid_ids,
        invalid_tenant_id_files=dict(id_files),
        field_type_errors=field_type_errors,
        unselected_carriers=list(parsed.get("unselected_carriers", [])),
        routing_disabled=frozenset(parsed.get("disabled_tenants", ())),
        migrated_active=frozenset(parsed.get("migrated_active", ())),
        credential_facts=list(parsed.get("credential_facts", ())),
        served_facts=parsed.get("served_facts"))


def print_reader_warnings(source: "TenantTree | dict") -> None:
    """Print to stderr the reader findings a tool that does NOT print the
    generator's warning stream must still show its user (#2906).

    *source* is a ``load_tenant_tree`` result or a ``_parse_config_files``
    dict. Today: each `unselected_defaults_carrier` line — it is a Finding
    in the stream, and the reader prints nothing of its own, so a caller
    that prints neither the stream nor this would hide it. ⛔ Not for
    generate-routes / validate-config (they print the stream: twice), and
    not for a caller whose other reader already names it (policy_engine:
    da-guard's own multi-carrier line).
    """
    lines = (source.get("unselected_carriers", []) if isinstance(source, dict)
             else source.unselected_carriers)
    for line in lines:
        print(safe_label(line), file=sys.stderr)


# ── What the generator refuses a scanned tree for (every mode) ──
# Each judgement as data — ``(rc, stderr lines)`` or the lines alone — so
# generate-routes (its ``_refuse_*``), explain-route's trace,
# test-notification and policy-engine refuse the same trees with the same
# words (#2293).

def unreadable_tenant_files_refusal(
        files_read: int, tenant_file_errors: list[tuple[str, str]]) -> list[str]:
    """The stderr lines of the #1460 refusal; [] = not refused.

    The judgment `_refuse_unreadable_tenant_files` acts on, as data, so
    explain-route's trace (#2293) refuses the same trees with the same words.
    """
    if not tenant_file_errors:
        return []
    return [
        _refusal_line(
            f"FAIL: {len(tenant_file_errors)} config file(s) could not be read — "
            f"refusing to treat the remaining {files_read} as the whole tree:"),
        *(_refusal_line(f"  {shown_file(fname)}: {safe_label(reason)}",
                        kind="tenant_file_unreadable", file=fname)
          for fname, reason in tenant_file_errors),
        _refusal_line(
            "  ⛔ Every tenant in a skipped file is ABSENT from this run, so no "
            "verdict over the rest is a verdict over your conf.d. Repair the "
            "file (or remove it from conf.d) and re-run."),
    ]


def _refusal_line(text: str, *, kind: str = "refusal_summary",
                  **fields: str | None) -> Finding:
    """#2766: one line of a refusal (blocking in every mode) as a Finding.

    A refusal's framing lines (``FAIL: …``, the ⛔ advice) are
    ``refusal_summary``; the itemised lines carry their own kind.
    """
    return Finding(text, kind=kind, severity="error", blocks="always",
                   **fields)


def duplicate_tenants_refusal(duplicates: dict[str, list[str]]) -> list[str]:
    """The stderr lines of the #2315 refusal; [] = not refused.

    The judgment `_refuse_duplicate_tenants` acts on, as data (see
    `unreadable_tenant_files_refusal`).
    """
    dups = duplicate_tenant_errors(duplicates)
    if not dups:
        return []
    return [_refusal_line(f"FAIL: {len(dups)} tenant(s) declared in more than one file — "
                          "nothing was written or applied:"),
            *(e.with_text(safe_label(e)) for e in dups)]


def routing_tree_errors_refusal(
        errors: list[tuple[str, str, str, str]]) -> list[str]:
    """The stderr lines of the #2326 refusal; [] = not refused.

    *errors* are the BLOCKING routing-tree findings
    (`TenantTree.routing_tree_errors`). The judgment
    `_refuse_routing_tree_errors` acts on, as data (see
    `unreadable_tenant_files_refusal`).
    """
    if not errors:
        return []
    return [_refusal_line(f"ERROR: {len(errors)} routing-tree error(s) — nothing was "
                          f"generated, written or applied (ADR-017 Decision 9):"),
            *(_refusal_line(f"  {safe_label(msg)}", kind=kind, file=fname,
                            field=field)
              for kind, fname, field, msg in errors)]


def invalid_tenant_ids_refusal(invalid_ids: list[str],
                               files: "dict[str, list[str]] | None" = None) -> list[str]:
    """The stderr lines of the ADR-035 §3 refusal; [] = not refused.

    The judgment `_refuse_invalid_tenant_ids` acts on, as data (see
    `unreadable_tenant_files_refusal`). *files*: id → the tenant files
    declaring it (`TenantTree.invalid_tenant_id_files`); each line and
    finding names the first (#3703: an id that is not printed is found by
    its file).
    """
    if not invalid_ids:
        return []
    files = files or {}
    return [_refusal_line(f"FAIL: {len(invalid_ids)} invalid tenant id(s) — nothing was "
                          "generated, written or applied; rename the tenant(s):"),
            *(_refusal_line(f"  {safe_label(invalid_tenant_id_text(t, files.get(t, ())))}",
                            kind="invalid_tenant_id", tenant=tenant_id_field(t),
                            file=(files.get(t) or [None])[0])
              for t in invalid_ids)]


def field_type_errors_refusal(errors: list) -> list[str]:
    """The stderr lines of the #2906 / #3116 refusal; [] = not refused.

    The judgment `_refuse_field_type_errors` acts on, as data (see
    `unreadable_tenant_files_refusal`).
    """
    if not errors:
        return []
    # #3116: one header for every kind it carries — a boolean / enum field
    # of the wrong type (#2906), a domain policy that cannot be enforced as
    # written, a policy file that cannot be used.
    return [_refusal_line(f"FAIL: {len(errors)} config problem(s) — nothing was "
                          "generated, written or applied:"),
            *(f.with_text(safe_label(f)) for f in field_type_findings(errors))]


def tree_refusal(files_read: int, tenant_file_errors: list[tuple[str, str]],
                 duplicates: dict[str, list[str]],
                 routing_tree_problems: list[tuple[str, str, str, str]],
                 invalid_tenant_ids: list[str] | None = None,
                 field_type_errors: list | None = None,
                 *, invalid_tenant_id_files: "dict[str, list[str]] | None" = None,
                 ) -> tuple[int, list[str]]:
    """What `main()` refuses a scanned tree for: ``(rc, stderr lines)``.

    ``(EXIT_OK, [])`` = not refused. The order is `main()`'s — unreadable
    tenant file (#1460, rc 1), duplicate tenant (#2315, rc 1), routing-tree
    error (#2326, rc 2), invalid tenant id (ADR-035 §3, rc 1), field type
    (#2906, rc 1) — and `main()` exits on the first refusal, so only that
    one's lines and rc.
    *routing_tree_problems* is every routing-tree finding; only the blocking
    kinds refuse, the same filter as `TenantTree.routing_tree_errors`.
    """
    blocking = [p for p in routing_tree_problems
                if p[0] in BLOCKING_TREE_KINDS]
    for rc, lines in (
            (EXIT_VIOLATION, unreadable_tenant_files_refusal(
                files_read, tenant_file_errors)),
            (EXIT_VIOLATION, duplicate_tenants_refusal(duplicates)),
            (EXIT_CALLER_ERROR, routing_tree_errors_refusal(blocking)),
            (EXIT_VIOLATION, invalid_tenant_ids_refusal(
                sorted(set(invalid_tenant_ids or []), key=str), invalid_tenant_id_files)),
            (EXIT_VIOLATION, field_type_errors_refusal(field_type_errors or []))):
        if lines:
            return rc, lines
    return EXIT_OK, []


# ============================================================
# #1560 ⑤-a: every receiver as a file writes it
# ============================================================

class RawReceiver(NamedTuple):
    """One receiver as written in one file (#1560 ⑤-a). ``file``: root-
    relative path; ``path``: the keys (and list indices) from the file's top
    level to the receiver; ``tenant``: whose it is (None: the platform's —
    defaults, profiles, the root's enforced route); ``place``: where it is
    written — the tenant's own: ``tenant_routing`` (its `_routing` receiver,
    an `overrides[i]` / `routes[i]` receiver) and ``tenant_enforced`` (a
    `_routing_enforced` under its `tenants:` entry); the platform's (no
    tenant): ``routing_defaults`` (`_routing_defaults` receiver /
    overrides[i]), ``routing_profile`` (receiver / overrides[i] / routes[i])
    and ``routing_enforced`` (a top-level `_routing_enforced`); and
    ``top_level_routing`` (#1560 ⑤-b, blind review F3: a `_routing` at a
    file's top level, which no plane reads — a credential written there is in
    the repository all the same); ``receiver``: the value as written (the routing
    reader's ``ROUTING_READ`` conversion), never merged with any layer.
    ``read``: whether the route generator reads this place at all (the
    rules of ``_parse_platform_config`` / ``_parse_nested_config`` /
    ``_parse_profiles_and_policies``); a credential written where nothing
    reads it is still written. ``tenant_valid``: the tenant id passes
    ``is_valid_tenant_id`` (always True for the platform's)."""

    file: str
    path: tuple
    tenant: "str | None"
    place: str
    receiver: object
    read: bool = True
    tenant_valid: bool = True


#: #1560 ⑤-b: why a place holding receivers cannot be judged for credentials
#: written out (``Unjudged.reason``) — the schema's shapes the judgement needs.
UNJUDGED_REASONS = {
    "receiver_not_mapping": "the receiver is not a mapping",
    "receiver_type_unknown": ("its type is missing or not one of "
                              + ", ".join(sorted(RECEIVER_TYPES))),
    "slot_not_list": "it is not a list",
    "item_not_mapping": "it is not a mapping",
    "credential_not_value": ("a credential field holds a list or mapping that is not a "
                             "Secret reference, or a container on the way to it has the "
                             "wrong shape, so what it holds is not judged"),
    "not_walked": ("a receiver in a routing block at a place the receiver walk does "
                   "not read (a block that is not a mapping, a nested routes entry, "
                   "a key the generator does not read), so its credentials are not judged"),
}

#: #1560 ⑤-b (round 3): the routing blocks `_not_walked` scans, at any depth.
#: The walk above lists the places it reads; listing them was the defect three
#: times over (a top-level `_routing`, a block that is a list, nested
#: routes). The invariant instead: every receiver-shaped value inside any of
#: these blocks is either a walked receiver or a finding.
RECEIVER_SCAN_BLOCK_KEYS = frozenset({"_routing", "_routing_defaults", "_routing_enforced",
                                "routing_profiles"})


#: The list slots whose items are route entries, not receivers (F-D).
_ENTRY_SLOTS = frozenset({"overrides", "routes"})


def _not_walked(data: object, walked: "set[tuple]") -> list[tuple]:
    """#1560 ⑤-b (round 3): the path of every receiver-shaped value inside a
    ``RECEIVER_SCAN_BLOCK_KEYS`` block of *data* (at any depth) that is not in
    *walked* (the receivers ``_receivers_of`` judged) nor inside one.

    Receiver-shaped: the non-null value of a key ``receiver``, whatever its
    type; or a mapping whose ``type`` is a ``RECEIVER_TYPES`` key. Round 4
    (F-C, F-D): inside a ``match`` mapping a key is a label — ``receiver:
    team-a`` or ``type: slack`` is a label, and only a mapping there can be
    a receiver; the mapping a ``match`` key holds, and an item directly in
    an ``overrides`` / ``routes`` list, is a route entry, not a receiver, so
    the ``type`` rule does not apply to it. Not descended below a hit (one
    finding per receiver)."""
    out: list[tuple] = []

    def frame(node: object, path: tuple, inside: bool, parent: object):
        """One node's children to visit, with what they inherit; None for a
        scalar."""
        if isinstance(node, dict):
            items = iter(list(node.items()))
        elif isinstance(node, list):
            items = iter(list(enumerate(node)))
        else:
            return None
        return (items, path, inside, parent == "match" and isinstance(node, dict),
                isinstance(node, list) and parent in _ENTRY_SLOTS)

    # An explicit stack: a file nested deeper than Python's recursion limit
    # must not crash the run.
    stack = [frame(data, (), False, None)]
    while stack:
        top = stack[-1]
        if top is None:
            stack.pop()
            continue
        items, path, inside, in_match, entry_list = top
        nxt = next(items, None)
        if nxt is None:
            stack.pop()
            continue
        key, value = nxt
        here = path + (key,)
        if here in walked:
            continue  # a judged receiver: its subtree is the judgement's
        within = inside or (isinstance(key, str) and key in RECEIVER_SCAN_BLOCK_KEYS)
        by_key = key == "receiver" and value is not None and (
            not in_match or isinstance(value, dict))
        by_type = (key != "match" and not entry_list and isinstance(value, dict)
                   and isinstance(value.get("type"), str)
                   and value["type"] in RECEIVER_TYPES)
        if within and (by_key or by_type):
            out.append(here)
            continue
        child = frame(value, here, within, key)
        if child is not None:
            stack.append(child)
    return out


class Unjudged(NamedTuple):
    """#1560 ⑤-b: a place of one file whose receivers' credentials
    ``plaintext_credential_findings`` cannot judge (``UNJUDGED_REASONS``):
    the value is still written in the file. Fields as ``RawReceiver``'s."""

    file: str
    path: tuple
    tenant: "str | None"
    place: str
    reason: str
    read: bool = True
    tenant_valid: bool = True


class RawReceivers(NamedTuple):
    """``raw_receivers``' answer: the receivers; the config files it could
    not read (``(file, reason)``) — none of their receivers is in the list,
    so a caller judging "no credential is written out" must name them; and
    the config files no plane reads (``(file, reason)``: the defaults
    carriers a directory passes over), which this reader does not open
    either — "not read" is not "nothing written". ``unjudged`` (#1560 ⑤-b):
    the places whose receivers no judgement can read (``Unjudged``)."""

    receivers: list
    unreadable: list
    unread: list = []
    unjudged: list = []


def _block_receivers(block: object, prefix: tuple, *, slots: tuple[str, ...],
                     problems: "list[tuple[tuple, str]] | None" = None,
                     ) -> list[tuple[tuple, object]]:
    """``(path, receiver)`` of each receiver a routing block holds: its
    ``receiver`` and the ``receiver`` of each mapping item of the lists in
    *slots* (``overrides`` / ``routes``). Anything not shaped so holds none;
    #1560 ⑤-b: a slot that is set but no list, or an item of one that is set
    but no mapping, is appended to *problems* as ``(path, reason)``."""
    if not isinstance(block, dict):
        return []
    out: list[tuple[tuple, object]] = []
    if "receiver" in block:
        out.append((prefix + ("receiver",), block["receiver"]))
    for slot in slots:
        items = block.get(slot)
        if items is not None and not isinstance(items, list):
            if problems is not None:
                problems.append((prefix + (slot,), "slot_not_list"))
            continue
        for i, item in enumerate(items or []):
            if isinstance(item, dict):
                if "receiver" in item:
                    out.append((prefix + (slot, i, "receiver"), item["receiver"]))
            elif item is not None and problems is not None:
                problems.append((prefix + (slot, i), "item_not_mapping"))
    return out


def _receivers_of(fname: str, data: dict, entry: object,
                  unjudged: "list[Unjudged] | None" = None) -> list[RawReceiver]:
    """The receivers file *fname* (content *data*, listing entry *entry*:
    its Go class) writes, each with whether a plane reads its place. #1560
    ⑤-b: the places no judgement can read are appended to *unjudged* — a
    slot or item of the wrong shape, and a receiver that is set (not null)
    but no mapping, or whose ``type`` is not a ``RECEIVER_TYPES`` key."""
    found: list[RawReceiver] = []
    at_root = PurePosixPath(fname).parent.as_posix() == ROOT_LEVEL
    reserved = entry.reserved
    carrier = entry.cls == "defaults"

    def add(entries: list, tenant: "str | None", place: str, read: bool,
            problems: "list[tuple[tuple, str]] | None" = None) -> None:
        ok = tenant is None or is_valid_tenant_id(tenant)
        found.extend(RawReceiver(fname, p, tenant, place, r, read, ok) for p, r in entries)
        if unjudged is None:
            return
        for p, why in problems or []:
            unjudged.append(Unjudged(fname, p, tenant, place, why, read, ok))
        for p, r in entries:
            why = ("receiver_not_mapping" if not isinstance(r, dict) else
                   "receiver_type_unknown" if not (isinstance(r.get("type"), str)
                                                   and r["type"] in RECEIVER_TYPES)
                   else None)
            if r is not None and why is not None:
                unjudged.append(Unjudged(fname, p, tenant, place, why, read, ok))
            elif why is None:
                unjudged.extend(Unjudged(fname, p + q, tenant, place, "credential_not_value",
                                         read, ok) for q in credential_shape_problems(r))

    # _parse_platform_config (root: a `_` file) / _parse_nested_config
    # (below the root: the directory's defaults carrier).
    p: list[tuple[tuple, str]] = []
    add(_block_receivers(data.get("_routing_defaults"), ("_routing_defaults",),
                         slots=("overrides", "routes"), problems=p), None, "routing_defaults",
        reserved if at_root else carrier, p)
    # _parse_profiles_and_policies: profiles only from _routing_profiles.y(a)ml.
    profiles = data.get("routing_profiles")
    named = os.path.basename(fname) in ("_routing_profiles.yaml", "_routing_profiles.yml")
    for name in (sorted(n for n in profiles if isinstance(n, str))
                 if isinstance(profiles, dict) else []):
        p = []
        add(_block_receivers(profiles[name], ("routing_profiles", name),
                             slots=("overrides", "routes"), problems=p),
            None, "routing_profile", named, p)
    # Read from a root `_` file only (a tenant file's: "ignored", below the
    # root: refused).
    add(_block_receivers(data.get("_routing_enforced"), ("_routing_enforced",),
                         slots=()), None, "routing_enforced", at_root and reserved)
    # No plane reads a top-level `_routing` (F3).
    p = []
    add(_block_receivers(data.get("_routing"), ("_routing",),
                         slots=("overrides", "routes"), problems=p),
        None, "top_level_routing", False, p)
    tenants = data.get("tenants")
    for tenant in (sorted(t for t in tenants if isinstance(t, str))
                   if isinstance(tenants, dict) else []):
        body = tenants[tenant]
        if not isinstance(body, dict):
            continue
        # A platform file below the root: its `tenants:` block is read by no plane.
        p = []
        add(_block_receivers(body.get("_routing"), ("tenants", tenant, "_routing"),
                             slots=("overrides", "routes"), problems=p), tenant,
            "tenant_routing", at_root or not reserved, p)
        add(_block_receivers(body.get("_routing_enforced"),
                             ("tenants", tenant, "_routing_enforced"), slots=()),
            tenant, "tenant_enforced", False)
    # #1560 ⑤-b (round 3): what the walk above did not read is a finding,
    # not a silence — the invariant, not a fourth listed shape.
    if unjudged is not None:
        walked = {r.path for r in found}
        for path in _not_walked(data, walked):
            owner = (path[1] if len(path) > 1 and path[0] == "tenants"
                     and isinstance(path[1], str) else None)
            unjudged.append(Unjudged(fname, path, owner, "not_walked", "not_walked", False,
                                     owner is None or is_valid_tenant_id(owner)))
    return found


def file_receivers(config_dir: str, rel: str, text: str,
                   reader: "_lib_parse_cache.ConfdReader | None" = None) -> list[RawReceiver]:
    """#1560 ⑤-a: ``raw_receivers`` of ONE file of *config_dir* as if its
    content were *text* (parse-tree's file mode, the rest of the tree as it
    is on disk) — the receivers a rewrite of *rel* would leave, judged
    before or after it is written. The file keeps the class the tree's
    listing gives it. Raises ``FileUnreadable`` / ``ParseTreeError``."""
    if reader is None:
        reader = _lib_parse_cache.reader_for(config_dir)
    entry = reader.entry(rel)
    if entry is None:
        raise ParseTreeError(f"{rel}: not a config file of {config_dir}")
    data = _lib_parse_cache.read_text_as(config_dir, rel, text.encode("utf-8"), ROUTING_READ)
    return _receivers_of(rel, data, entry) if isinstance(data, dict) else []


def raw_receivers(config_dir: str,
                  reader: "_lib_parse_cache.ConfdReader | None" = None) -> RawReceivers:
    """#1560 ⑤-a: every receiver written in *config_dir*, file by file, where
    it is written — not the merged routing (``load_tenant_tree``), which no
    longer says which file a value came from or whether a layer wrote it.

    The files are the routing reader's (``_parse_config_files``): the one
    listing of the tree (``list_config_tree``), less the defaults carriers
    no plane reads (``reader.split_not_read``), each read through *reader*
    (``ROUTING_READ``). Every routing place is listed whether or not a plane
    renders it (a credential written where nothing reads it is written all
    the same): ``tenants.<t>._routing`` and ``tenants.<t>._routing_enforced``
    in any file; ``_routing_defaults``, ``_routing_enforced`` and
    ``routing_profiles.<name>`` at the top level of any file. A file
    parse-tree cannot read is in ``unreadable``; a carrier no plane reads,
    in ``unread``. Each receiver says whether its place is read
    (``RawReceiver.read``) and whether its tenant id is valid. Raises
    ``ParseTreeError`` (no usable da-guard)."""
    if reader is None:
        reader = _lib_parse_cache.reader_for(config_dir)
    reader.require()
    listing = list_config_tree(config_dir, reader=reader)
    root = Path(config_dir)
    unreadable = [(p.relative_to(root).as_posix(), unusable_reason(p, listing.listing))
                  for p in listing.unusable]
    _read, not_read = reader.split_not_read(listing.files)
    skipped = {p for p, _why in not_read}
    unread = [(p.relative_to(root).as_posix(), why) for p, why in not_read]
    found: list[RawReceiver] = []
    unjudged: list[Unjudged] = []
    for path_p in listing.files:
        if path_p in skipped:
            continue
        fname = path_p.relative_to(root).as_posix()
        try:
            data = reader.read(path_p, ROUTING_READ)
        except FileUnreadable as e:
            unreadable.append((fname, unreadable_reason(e)))
            continue
        if not isinstance(data, dict):
            continue
        entry = listing.listing.entry(fname)
        found.extend(_receivers_of(fname, data, entry, unjudged))
    return RawReceivers(found, unreadable, unread, unjudged)


# ============================================================
# #1560 ⑤-b: credentials written out refuse the tree
# ============================================================

#: What each plaintext category asks for (``credential_findings``' lines).
_PLAINTEXT_REMEDY = {
    NEEDS_REFERENCE: (
        "a credential written out where only a Secret reference is taken: write "
        "{secret: {key: <key>}} (the owner tenant's own Secret da-<tenant>), or, where "
        "the deployment policy's shared_secrets lists this field, {secret: {shared: "
        "<alias>, key: <key>}}; `da-tools migrate-credentials` moves a tenant's own"),
    URL_USERINFO: (
        "a URL carrying userinfo (user[:password]@): drop it from the URL and send the "
        "credential with http_config (basic_auth.password / authorization.credentials "
        "as a Secret reference)"),
    PROXY_CREDENTIAL: (
        "a proxy credential, which a tenant may not write (proxy_connect_header, or a "
        "proxy_url with userinfo; it has no Secret form): the platform gives "
        "Alertmanager HTTPS_PROXY from a Secret and the receiver writes "
        "http_config.proxy_from_environment: true"),
}
#: The same for a place no tenant owns (``CredentialFact.tenant`` None: the
#: platform's `_routing_defaults`, profiles, `_routing_enforced`, a top-level
#: `_routing`) — the platform wrote it, so "a tenant may not" is not the
#: reason; that it would sit in the repository is.
_PLATFORM_PLAINTEXT_REMEDY = {
    **_PLAINTEXT_REMEDY,
    NEEDS_REFERENCE: (
        "a credential written out where only a Secret reference is taken: write "
        "{secret: {shared: <alias>, key: <key>}} with an alias the deployment policy's "
        "shared_secrets lists for this field (on _routing_defaults or a routing "
        "profile, {secret: {key: <key>}} names each binding tenant's da-<tenant>)"),
    PROXY_CREDENTIAL: (
        "a proxy credential, which no receiver in conf.d may carry (proxy_connect_header, "
        "or a proxy_url with userinfo; it has no Secret form, so it would sit in the "
        "repository): give Alertmanager HTTPS_PROXY from a Secret and write "
        "http_config.proxy_from_environment: true"),
}
_ROTATE = "; rotate the value (docs/internal/secret-leak-remediation-sop.md)"


class CredentialFact(NamedTuple):
    """#1560 ⑤-b: one credential a file writes out where the policy refuses
    it (``kind`` ``credential_plaintext``, ``detail`` the
    ``PlaintextFinding.category``), or one place whose receivers cannot be
    judged (``credential_unjudged``, ``detail`` an ``UNJUDGED_REASONS``
    key). ``path`` from the file's top level; never the value."""

    file: str
    path: tuple
    tenant: "str | None"
    kind: str
    detail: str


def credential_facts(fname: str, data: dict, entry: object) -> list[CredentialFact]:
    """#1560 ⑤-b: what file *fname* (content *data* as the routing reader
    reads it, listing entry *entry*) writes that the generator refuses:
    every finding of ``plaintext_credential_findings`` — THE one judgement —
    on each receiver as this file writes it (``_receivers_of``: every
    routing place, read by a plane or not), and every ``Unjudged`` place.
    Judged on the file's own value, before any layer is merged. ⛔ No place
    is left out because the render "already refuses it": a tenant's
    `_routing` another read file overrides is never rendered (blind review
    F2) — two findings for one place beat none."""
    unjudged: list[Unjudged] = []
    out: list[CredentialFact] = []
    for r in _receivers_of(fname, data, entry, unjudged):
        for f in plaintext_credential_findings(r.receiver):
            out.append(CredentialFact(fname, r.path + f.path, r.tenant,
                                      "credential_plaintext", f.category))
    out.extend(CredentialFact(u.file, u.path, u.tenant, "credential_unjudged", u.reason)
               for u in unjudged)
    return out


def credential_findings(tree: "TenantTree", *, scope: "frozenset[str] | None" = None,
                        ) -> list[Finding]:
    """#1560 ⑤-b: the run's findings for *tree*'s ``credential_facts`` (every
    file ``load_tenant_tree`` read, judged as it was read) — each a
    ``CredentialRefusal`` (blocks under ``--validate``) naming the file, the
    place and the category, never the value.

    *scope* (the generator container: the files the write changes, relative
    to the conf.d root): a fact in another file does not block — a NOTICE
    (``blocks: never``) instead; tenant-api refuses a write for what the
    files it writes hold (ADR-038 decision 5), not for a file it did not
    touch. None (every CLI run): every fact blocks.

    A file that cannot be read has no facts: the generator refuses the
    whole tree on it before this judgement (``tree_refusal``), and
    validate-config's yaml_syntax row fails on it."""
    out: list[Finding] = []
    for fact in tree.credential_facts:
        where = ref_path_text(fact.path)
        remedy = _PLAINTEXT_REMEDY if fact.tenant is not None else _PLATFORM_PLAINTEXT_REMEDY
        text = (f"is {remedy[fact.detail]} ({fact.detail}){_ROTATE}"
                if fact.kind == "credential_plaintext" else
                "cannot be judged for credentials written out: "
                f"{UNJUDGED_REASONS[fact.detail]} ({fact.detail}); write it as "
                "tenant-config.schema.json says")
        if scope is None or fact.file in scope:
            out.append(credential_refusal(
                f"  ERROR (credential): {shown_file(fact.file)}: {where} {text}",
                kind=fact.kind, tenant=fact.tenant, file=fact.file, field=where))
        else:
            out.append(Finding(
                f"  NOTICE (credential): {shown_file(fact.file)}: {where} {text} (not refused "
                "here: this write does not change that file)",
                kind=fact.kind, blocks="never", tenant=fact.tenant, file=fact.file,
                field=where))
    return out
