#!/usr/bin/env python3
"""Threshold-registry gate — schema + self-consistency + generated-surface freshness + header-prose membership (TRK-339 WS1a / #1200).

WHY: epic #1200 D2 (LOCKED) makes ``rule-packs/threshold-registry.yaml`` the
standalone SoT for the threshold contract (language-neutral,
schema-validatable). The PR-2 rewire promoted it from a gated parallel copy to
a REAL SoT: previously hand-copied surfaces (rule-pack header threshold
sections and, since #3475, the shipped ``dimensions:`` blocks; until #3924
also the chart / dev ``defaults`` and ``optional_overrides`` blocks, which
now ship empty because every registry key is built into the readers) are
GENERATED from it inside delimited blocks. Since D-A PR-3 the registry is
authored by hand and ``scaffold_tenant.RULE_PACKS`` is generated from it too
(``scripts/tools/ops/_rule_packs_generated.py``, merged with scaffold's own
state filters and dimensional examples), so no second copy of a threshold is
written anywhere. Two live copies of a contract is exactly the disease #1189
diagnosed (18 dead keys from four hand-copied surfaces drifting):

  1. SCHEMA (the "pre-generation hard gate"): the registry must validate
     against ``docs/schemas/threshold-registry.schema.json`` BEFORE anything
     consumes it — required keys, value:number, unit/desc:string, tier enum.
     A malformed entry fails at author/CI time, never downstream.
  2. SELF-CONSISTENCY: the registry must be a fixed point of projecting it to
     the RULE_PACKS shape and extracting it again (``_registry_lib.
     fixed_point_problems``) — so the authored file still obeys every rule
     the extraction enforces (``critical_of`` is not written in the file:
     ``_registry_lib.load_registry`` derives it and refuses an authored one),
     every ``_registry_lib.arming_problems`` rule (D-A A1), a ``metric_class`` on every
     key, no key in two tiers or two packs, aliases onto live keys only.
  3. SURFACE FRESHNESS: each generated block in every surface, and the
     generated RULE_PACKS module as a whole, must be byte-equal to a fresh
     render from the committed registry. STALE (or
     missing/duplicated delimiters) is a hard error; ``--regen`` re-splices
     every surface in one shot.
  4. HEADER-PROSE MEMBERSHIP (design F6): hand-written pack-header prose may
     only name conf.d threshold keys that exist in the contract — registry
     keys, their derived ``_critical`` opt-ins, or scaffold state-filter
     names. Dimensional
     tokens (``key{...}``) are exempt. This kills the "header-only claim"
     class where prose advertises keys that exist nowhere.
  5. PACK CATALOG: ``rule-packs/pack-catalog.yaml`` (each shipped pack's
     label, category, exporter short name, required / default_on, suggests;
     read through ``scripts/tools/_lib_pack_catalog.py``) validates against
     ``docs/schemas/pack-catalog.schema.json`` and its own cross-entry rules,
     its packs are exactly the shipped rule-pack files less the compiled ones
     (``_lib_consumer_read.COMPILED_PACKS``), every registry pack is one of
     them, every platform pack (``PLATFORM_PACKS``) is ``required``, every
     pack with an unset-notice key writes ``alert_prefix`` and only an
     exporter kind (a registry pack with ``presence:``) writes ``job_names``.
     The RULE_PACKS module takes each registry pack's display and default_on
     and the job-name map from it, and the shipped rule packs' metric_group
     labels and group names from the packs, so a catalog or rule-pack change
     is also a stale module until ``--regen``.

``--regen`` changes two conf.d files (the dev template and the try-local
seed ``_defaults.yaml``), so it follows ADR-203 §2: only Go writes conf.d.
Each changed one is a ``replace`` (its whole spliced text) in one ``da-guard
write`` batch per conf.d root (``_registry_lib.plan_surfaces``); every batch
is first asked as a dry run, before anything is written, and a refusal is
named file by file. On a refusal nothing is written — no surface and not the
RULE_PACKS module (the registry itself is never written) — and the run exits 2, as it does when a conf.d file would
change and there is no usable da-guard. A generated block whose
enclosing key is not the carrier its surface names (read back by
parse-tree) is refused the same way. A write that stops part-way — a
conf.d batch, a helm values / rule pack file, the RULE_PACKS module — names the file
that failed and the files already written (not rolled back), exit 2. The
check mode reads
every surface as bytes (a text compare of the generated blocks) and runs no
da-guard.

Exit codes (_lib_exitcodes): 0 clean / 1 violation (--ci) / 2 caller error
(including a refused or unconfirmable ``--regen``).
"""
from __future__ import annotations

import os
import sys

PROJECT_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
)

_OPS = os.path.join(PROJECT_ROOT, "scripts", "tools", "ops")
sys.path.insert(0, _OPS)
import _registry_lib as registry_lib  # noqa: E402

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_i18n import i18n_text  # noqa: E402
from _lib_io import safe_label  # noqa: E402
from _lib_parse_tree import ParseTreeError as _ParseTreeError  # noqa: E402
import _lib_consumer_read  # noqa: E402  (#3471: which files are rule packs)
import _lib_pack_catalog  # noqa: E402  (the pack catalog: its reader and own rules)
import yaml  # noqa: E402  (a catalog YAML cannot parse: reported, not a crash)

#: The pack catalog's shape contract.
PACK_CATALOG_SCHEMA = os.path.join(PROJECT_ROOT, "docs", "schemas", "pack-catalog.schema.json")

_REGEN_HINT = (
    "fix: edit rule-packs/threshold-registry.yaml (the SoT since D-A PR-3), "
    "then run `python3 scripts/tools/lint/check_threshold_registry.py "
    "--regen` to refresh every generated surface and the RULE_PACKS module."
)


def _state_filter_names() -> set[str]:
    """Scaffold-owned state-filter names (legit `key:` prose in K8s header)."""
    import scaffold_tenant  # noqa: E402 — _OPS already on sys.path

    return {
        name
        for pack in scaffold_tenant.RULE_PACKS.values()
        for name in (pack.get("state_filters") or {})
    }


#: Where a change to the built-in table is announced (#3832): the unreleased
#: changelog fragments, and the released CHANGELOG they are assembled into.
CHANGELOG_FRAGMENTS_DIR = os.path.join(PROJECT_ROOT, "changelog.d")
CHANGELOG_PATH = os.path.join(PROJECT_ROOT, "CHANGELOG.md")

#: The marker a breaking changelog fragment carries (changelog.d/README.md).
BREAKING_MARKER = "⚠️ breaking"


def _changelog_tool():
    """scripts/tools/dx/generate_changelog.py, imported on first use."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "_generate_changelog_for_registry",
        os.path.join(_THIS_DIR, "..", "dx", "generate_changelog.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check_builtin_digest_announced(
        doc: dict,
        fragments_dir: str | None = None,
        changelog_path: str | None = None) -> str | None:
    """None when the digest of *doc*'s built-in table is announced, else why not.

    A change to the built-in table — a value, a key armed or disarmed —
    changes what every reader of conf.d serves with no diff in the
    deployer's repo, so it is BREAKING (#3832, decision 5). Announced means:
    a changelog fragment under *fragments_dir* (a directory named
    ``changelog.d``, as the changelog tool lists it; not its README) carrying
    BREAKING_MARKER names the table's digest, or the released CHANGELOG at
    *changelog_path* names it (a fragment's text is assembled there at
    release, the digest with it). The digest binds the announcement to the
    exact table: the next change moves it, and the fragment naming the old
    one no longer counts."""
    digest = registry_lib.builtin_layer_digest(doc)
    fdir = fragments_dir or CHANGELOG_FRAGMENTS_DIR
    if fdir and os.path.isdir(fdir):
        # The fragments as the changelog tool itself enumerates them
        # (generate_changelog.fragment_paths: the directory's `*.md`, its
        # README excluded) — this module lists no directory of its own.
        from pathlib import Path
        for path in _changelog_tool().fragment_paths(Path(fdir).parent):
            text = path.read_text(encoding="utf-8")
            if digest in text and BREAKING_MARKER in text.lower():
                return None
    cpath = changelog_path or CHANGELOG_PATH
    if cpath and os.path.isfile(cpath):
        with open(cpath, encoding="utf-8") as fh:
            if digest in fh.read():
                return None
    return (f"the built-in defaults table (digest {digest}) is announced nowhere: "
            f"a change to it is breaking, so a changelog.d/ fragment marked "
            f"`{BREAKING_MARKER}` must name the digest {digest} (the released "
            "CHANGELOG.md naming it counts too)")


def pack_catalog_problems(
    doc: dict,
    catalog_path: str | None = None,
    rule_packs_dir: str | None = None,
    schema_path: str | None = None,
) -> list[str]:
    """What is wrong with the pack catalog at *catalog_path* (default: the
    repo's) next to the registry *doc* and the rule packs in
    *rule_packs_dir* (default: the repo's): its schema, its own rules
    (``_lib_pack_catalog.parse_pack_catalog``) and its pack set. Empty ==
    holds."""
    path = catalog_path or os.path.join(PROJECT_ROOT, *_lib_pack_catalog.SHIPS_WITH[0].split("/"))
    if not os.path.isfile(path):
        return [f"pack-catalog: {path} does not exist"]
    try:
        raw = _lib_pack_catalog.read_pack_catalog(path)
    except Exception as exc:  # noqa: BLE001 — unparseable YAML is a violation
        return [f"pack-catalog: {path} unparseable: {exc}"]
    # The registry's validator is schema-agnostic past its default path.
    problems = [f"pack-catalog: {msg}" for msg in
                registry_lib.validate_registry(raw, schema_path or PACK_CATALOG_SCHEMA)]
    try:
        catalog = _lib_pack_catalog.parse_pack_catalog(raw, source=path)
    except ValueError as exc:
        return problems + [f"pack-catalog: {exc}"]
    packs = catalog["packs"]
    shipped = {_lib_consumer_read.RULE_PACKS.member(f)
               for f in _lib_consumer_read.rule_pack_files(rule_packs_dir or os.path.join(
                   PROJECT_ROOT, _lib_consumer_read.RULE_PACKS.directory))}
    shipped -= _lib_consumer_read.COMPILED_PACKS
    for name in sorted(shipped - set(packs)):
        problems.append(f"pack-catalog: the rule pack {name!r} ships but has no "
                        "entry in the catalog")
    for name in sorted(set(packs) - shipped):
        try:
            expected = _lib_consumer_read.RULE_PACKS.file_name(name)
        except ValueError:  # a name no file can carry (the schema names it too)
            expected = "no rule-pack file name can carry it"
        problems.append(f"pack-catalog: {name!r} has an entry but no shipped rule "
                        f"pack file ({expected})")
    for name in sorted(set(doc.get("packs") or {}) - set(packs)):
        problems.append(f"pack-catalog: the threshold registry's pack {name!r} "
                        "is not in the catalog")
    for name in sorted(_lib_consumer_read.PLATFORM_PACKS):
        if not packs.get(name, {}).get("required"):
            problems.append(f"pack-catalog: the platform pack {name!r} must be "
                            "`required: true`")
    # The generated <prefix>ThresholdNotConfigured alert of a pack with an
    # unset-notice key is named from its alert_prefix (_lib_exporter_presence).
    for name in sorted(set(registry_lib.unset_notice_keys(doc).values())):
        if name in packs and packs[name]["alert_prefix"] is None:
            problems.append(f"pack-catalog: {name!r} has unset-notice keys in the "
                            "threshold registry, so it needs `alert_prefix:` (its "
                            "<prefix>ThresholdNotConfigured alert is named from it)")
    # blind_spot_discovery maps a job to a kind a tenant can declare: the
    # registry's packs with `presence:`.
    kinds = set(registry_lib.expected_exporter_kinds(doc))
    for name, entry in packs.items():
        if entry["job_names"] and name not in kinds:
            problems.append(f"pack-catalog: {name!r} writes `job_names:` but is no "
                            "exporter kind (its threshold-registry pack has no "
                            "`presence:`)")
    return problems


def run_check(
    registry_path: str | None = None,
    schema_path: str | None = None,
    rule_packs: dict | None = None,
    surface_paths: dict[str, str] | None = None,
    prose_files: list[str] | None = None,
    extra_allowed: set[str] | None = None,
    changelog_paths: tuple[str, str] | None = None,
    catalog_path: str | None = None,
) -> dict[str, list[str]]:
    """Return {errors}. Inputs default to the real artifacts; hermetic tests
    inject synthetic docs/packs/paths to exercise each branch.

    - ``surface_paths``: {surface_id: path} overrides for the freshness check
      (a missing id keeps the real path).
    - ``prose_files``: rule-pack files for the membership scan (defaults to
      every rule-packs/rule-pack-*.yaml).
    - ``extra_allowed``: membership-universe extras (defaults to the
      scaffold state-filter names).
    - ``changelog_paths``: (fragments dir, CHANGELOG path) the built-in
      table's digest must be announced in (defaults to changelog.d/ and
      CHANGELOG.md).
    - ``catalog_path``: the pack catalog (defaults to
      rule-packs/pack-catalog.yaml).
    """
    errors: list[str] = []

    path = registry_path or registry_lib.REGISTRY_PATH
    if not os.path.isfile(path):
        return {
            "errors": [
                f"registry file missing: {path} — run --regen to create it."
            ]
        }
    try:
        doc = registry_lib.load_registry(path)
    except Exception as exc:  # unparseable YAML is a violation, not a crash
        return {"errors": [f"registry unparseable: {exc}"]}

    # 1. schema — the pre-generation hard gate.
    for msg in registry_lib.validate_registry(doc, schema_path):
        errors.append(msg)

    # 2. self-consistency: a fixed point of project -> extract (D-A PR-3).
    for msg in registry_lib.fixed_point_problems(doc):
        errors.append(f"inconsistent: {msg}")

    # Surfaces + membership render FROM the doc; a schema-invalid or
    # inconsistent doc already failed above, but keep going so one run
    # reports everything.

    # 3. generated-surface freshness (helm values + dev template — `defaults`
    #    mapping AND `optional_overrides` list on each — plus 13 pack headers).
    for spec in registry_lib.surface_specs(doc):
        if surface_paths and spec["id"] in surface_paths:
            spec = {**spec, "path": surface_paths[spec["id"]]}
        if not os.path.isfile(spec["path"]):
            errors.append(
                f"stale-surface: {spec['path']} (surface {spec['id']!r}) does "
                "not exist"
            )
            continue
        with open(spec["path"], encoding="utf-8") as fh:
            text = fh.read()
        msg = registry_lib.check_surface(text, spec)
        if msg:
            errors.append(f"stale-surface: {msg}")

    # 3b. the generated RULE_PACKS module (the registry's packs with display /
    #     default_on from the pack catalog, the catalog's job-name map, the
    #     shipped rule packs' metric_group labels and group names).
    module_path = (surface_paths or {}).get(registry_lib.RULE_PACKS_MODULE_ID)
    try:
        catalog = (_lib_pack_catalog.load_pack_catalog(catalog_path)
                   if catalog_path else None)  # the one step 5 judges
        msg = registry_lib.check_rule_packs_module(doc, module_path, catalog)
    except (ValueError, OSError, yaml.YAMLError) as exc:  # a broken catalog: named in step 5 too
        msg = f"the RULE_PACKS module cannot be rendered: {exc}"
    if msg:
        errors.append(f"stale-surface: {msg}")

    # 3c. the generated Go table of `retired_keys:` (#3829), which the key
    #     verdict refuses every retired key from.
    go_path = (surface_paths or {}).get(registry_lib.RETIRED_KEYS_GO_ID)
    msg = registry_lib.check_retired_keys_go(doc, go_path)
    if msg:
        errors.append(f"stale-surface: {msg}")

    # 3d. the generated Go table of the default-armed thresholds (#3832), the
    #     values the readers of conf.d are compiled with.
    builtin_path = (surface_paths or {}).get(registry_lib.BUILTIN_DEFAULTS_GO_ID)
    msg = registry_lib.check_builtin_defaults_go(doc, builtin_path)
    if msg:
        errors.append(f"stale-surface: {msg}")

    # 3e. a change to the built-in table is breaking (#3832): its digest is
    #     named by a `⚠️ breaking` changelog fragment or the released
    #     CHANGELOG.
    msg = check_builtin_digest_announced(
        doc, *(changelog_paths or (None, None)))
    if msg:
        errors.append(f"unannounced: {msg}")

    # 3f. the generated Go table of the operator-supplied keys (#1200 D-A A3),
    #     the keys the exporter judges unset per tenant.
    unset_path = (surface_paths or {}).get(registry_lib.UNSET_KEYS_GO_ID)
    msg = registry_lib.check_unset_keys_go(doc, unset_path)
    if msg:
        errors.append(f"stale-surface: {msg}")

    # 3h. the generated Go table of the exporter kinds (#4097): the packs with
    #     `presence:`, the values the exporter admits in `_expected_exporters`.
    kinds_path = (surface_paths or {}).get(registry_lib.EXPECTED_KINDS_GO_ID)
    msg = registry_lib.check_expected_kinds_go(doc, kinds_path)
    if msg:
        errors.append(f"stale-surface: {msg}")
    for problem in registry_lib.presence_problems(doc):
        errors.append(f"inconsistent: {problem}")
    # #3833: `exporter:` is derived from `exporters:` where a pack has them.
    for problem in registry_lib.exporters_problems(doc):
        errors.append(f"inconsistent: {problem}")

    # 3i. the generated Go table of the namespace-keyed metric prefixes (#4178):
    #     the packs without `presence:`, whose series carry the tenant only as
    #     `namespace`; the recipe compiler derives `tenant` for them.
    ns_path = (surface_paths or {}).get(registry_lib.NAMESPACE_KEYED_GO_ID)
    msg = registry_lib.check_namespace_keyed_go(doc, ns_path)
    if msg:
        errors.append(f"stale-surface: {msg}")

    # 3g. the pack digest the promtool test of BuiltinDefaultsDigestMismatch
    #     expects (#3831): the platform pack's recording rule carries the
    #     table's digest (a surface above), and the test feeds it back.
    digest_test_path = (surface_paths or {}).get(registry_lib.PLATFORM_DIGEST_TEST_ID)
    msg = registry_lib.check_platform_digest_test(doc, digest_test_path)
    if msg:
        errors.append(f"stale-surface: {msg}")

    # 4. header-prose key membership (F6).
    if prose_files is None:
        # #3471: the rule packs are the one declaration's (rule-pack-*.yaml|yml;
        # an undeclared YAML beside them raises `SourcesUnlisted`, named).
        # #1595 D1a: TENANT packs only — a declared platform pack
        # (`PLATFORM_PACKS`) has no tenant threshold, so its prose (which
        # names alert labels such as `alert_source`) is no conf.d claim.
        prose_files = [str(p) for p in _lib_consumer_read.tenant_rule_pack_files(
            os.path.join(PROJECT_ROOT, _lib_consumer_read.RULE_PACKS.directory))]
    if extra_allowed is None:
        extra_allowed = _state_filter_names()
    universe = registry_lib.membership_universe(doc, extra_allowed)
    for pf in prose_files:
        with open(pf, encoding="utf-8") as fh:
            text = fh.read()
        for lineno, token in registry_lib.prose_key_tokens(text):
            if token not in universe:
                errors.append(
                    f"membership: {os.path.relpath(pf, PROJECT_ROOT)}:{lineno}: "
                    f"header prose claims conf.d key {token!r} which exists "
                    "nowhere in the threshold contract (not a registry key / "
                    "derived _critical / state "
                    "filter) — fix the prose or wire the key"
                )

    # 5. the pack catalog: schema, own rules, pack set.
    errors.extend(pack_catalog_problems(doc, catalog_path))

    return {"errors": errors}


def main(argv: list[str] | None = None) -> int:
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description=i18n_text(
            "threshold registry gate：schema 驗證 + 自身一致性 + 生成面（含 "
            "RULE_PACKS 生成模組）新鮮度 + header 手寫 prose key membership"
            "（TRK-339 WS1a / #1200）",
            "Threshold-registry gate: schema validation + self-consistency + "
            "generated-surface freshness (the RULE_PACKS module included) + "
            "header-prose key membership (TRK-339 WS1a / #1200)"))
    parser.add_argument(
        "--ci", action="store_true",
        help=i18n_text("schema violation／registry 自身不一致／生成面 stale／"
                       "prose 引用不存在 key 即 exit 1",
                       "exit 1 on schema violation, an inconsistent registry, a "
                       "stale generated surface, or a prose membership breach"))
    parser.add_argument(
        "--regen", action="store_true",
        help=i18n_text(
            "從 registry 重產所有生成面（helm values / dev 範本各含 defaults 與 "
            "optional_overrides 兩段 / pack headers / RULE_PACKS 生成模組）；"
            "registry 本身是手寫 SoT，不會被寫入",
            "re-generate every surface from the registry (helm values / dev "
            "templates / pack headers / the RULE_PACKS module); the registry "
            "itself is authored and never written"))
    args = parser.parse_args(argv)

    if args.regen:
        try:
            summary, touched = registry_lib.regen()
        except registry_lib.ConfdWriteRefused as exc:
            print(f"ERROR: regen refused: {exc}", file=sys.stderr)
            return EXIT_CALLER_ERROR
        except registry_lib.SurfaceWriteStopped as exc:  # ConfdWriteStopped too
            print(f"ERROR: regen stopped: {exc}", file=sys.stderr)
            return EXIT_CALLER_ERROR
        except _ParseTreeError as exc:
            print("ERROR: cannot write the generated conf.d surfaces through "
                  f"`da-guard write` (ADR-203 §2): {safe_label(' '.join(str(exc).split()))}"
                  "; nothing was written", file=sys.stderr)
            return EXIT_CALLER_ERROR
        except Exception as exc:  # noqa: BLE001 — caller error, not a violation
            print(f"ERROR: regen failed: {exc}", file=sys.stderr)
            return EXIT_CALLER_ERROR
        print(
            f"regenerated from {summary['path']} — {summary['packs']} packs, "
            f"{summary['keys']} keys; surfaces touched: {len(touched)}.",
            file=sys.stderr)
        for p in touched:
            print(f"  spliced {p}", file=sys.stderr)
        return EXIT_OK

    try:
        result = run_check()
    except _lib_consumer_read.ConsumerReadError as exc:
        # #3471: an undeclared YAML beside the rule packs, named.
        print(f"ERROR: {_lib_consumer_read.error_text(exc)}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    except Exception as exc:  # noqa: BLE001 — caller error, not a violation
        print(f"ERROR: registry check crashed: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    errors = result["errors"]
    for msg in errors:
        print(f"❌ {msg}", file=sys.stderr)

    if errors:
        print(
            f"\n{len(errors)} threshold-registry violation(s) — TRK-339 WS1a.\n"
            f"{_REGEN_HINT}\n"
            "See scripts/tools/lint/check_threshold_registry.py.",
            file=sys.stderr)
        return EXIT_VIOLATION if args.ci else EXIT_OK

    print(
        "✅ threshold registry OK — schema valid, self-consistent, all "
        "generated surfaces (RULE_PACKS module included) fresh, header prose "
        "membership clean.",
        file=sys.stderr)
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
