#!/usr/bin/env python3
"""Guard: every `configmap-rules-*.yaml` must be mounted into Prometheus.

The `rules` projected volume in `k8s/03-monitoring/deployment-prometheus.yaml`
is a hand-maintained **by-name** list of `configMap` sources. A new rule-pack
ConfigMap (e.g. `configmap-rules-liveness.yaml`) that is NOT added to that list
is silently never projected into `/etc/prometheus/rules/*.yml` → its alert/
recording rules are dead code in the actual deployment, even though promtool
unit tests (which point straight at the rule YAML) stay green.

This burned #869: `prometheus-rules-liveness` shipped but unmounted →
`TenantExporterAbsent` never loaded in prod. No existing check caught it
(promtool tests expr semantics; check_doc_k8s_refs validates doc→manifest
paths; the copy gate compares rule-pack↔configmap — none verify
configmap→projected-volume mount completeness).

Checks (per configmap-rules-*.yaml):
  1. its `metadata.name` MUST appear as a `configMap.name` in the deployment's
     `rules` projected volume — else the whole pack is unmounted (VIOLATION).
  2. every `items[].key` the deployment projects for that ConfigMap MUST be a
     real `data:` key (else the path projects nothing → rule file missing).
  3. every `data:` key in the ConfigMap MUST be projected by some `items[].key`
     (else that rule file is silently dropped even though the pack is mounted).
  4. a pack the catalog marks `required: true` (rule-packs/pack-catalog.yaml)
     MUST NOT be projected with `optional: true` — an optional source whose
     ConfigMap is missing projects nothing and Prometheus starts anyway, so
     Silent Mode or `TenantExporterAbsent` would vanish without an error.
  5. every ConfigMap the volume projects MUST be one of these files', or the
     compiled custom-alert rules' (`da-guard confd-split` writes it from the
     deployment's own conf.d; checks 1-3 apply to it too, and its source MUST
     be `optional: true`).

Exit codes: 0 ok / 1 violation / 2 caller error (see _lib_exitcodes).

Usage:
    python3 scripts/tools/lint/check_configmap_mount_completeness.py            # human
    python3 scripts/tools/lint/check_configmap_mount_completeness.py --ci       # CI
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict, List, Set

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # scripts/tools
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
# ADR-203 §12 (#3206): every manifest is read the way kubectl reads it.
import _lib_consumer_read  # noqa: E402
import _lib_pack_catalog  # noqa: E402  (which packs are required)

MONITOR_DIR = Path(_lib_consumer_read.CONFIGMAP_RULES.directory)
DEPLOYMENT = MONITOR_DIR / "deployment-prometheus.yaml"
RULES_VOLUME_NAME = "rules"

# Prometheus loads rules via `rule_files: /etc/prometheus/rules/*.yml`
# (configmap-prometheus.yaml:33). A projected `path:` (or, for whole-ConfigMap
# projection, a data key) that does NOT end with this suffix is mounted but never
# globbed → silently dead code — one layer deeper than "is it mounted at all".
RULE_FILE_GLOB_SUFFIX = ".yml"


class ConfigMapShapeError(ValueError):
    """A ConfigMap the API server would refuse
    (`_lib_consumer_read.rule_object_problem`, the one judgement of its
    shape: no string `metadata.name`, a `data` that is not a mapping —
    #3426). It cannot be read as a pack, so it is named — never taken for a
    pack with no keys."""


def configmap_rule_packs(monitor_dir: Path) -> Dict[str, Set[str]]:
    """{metadata.name: {data keys}} for every ConfigMap in every
    configmap-rules-*.yaml, as kubectl reads the files (da-crdecode). A
    ConfigMap without a `data` has no keys; one the API server would refuse
    (`rule_object_problem`) raises ConfigMapShapeError naming every such
    document."""
    bad: List[str] = []
    out: Dict[str, Set[str]] = {}
    # #3471: which files are rules ConfigMaps is the one declaration
    # (`CONFIGMAP_RULES`, configmap-rules-*.yaml|yml; an undeclared YAML in
    # the directory raises `SourcesUnlisted`, named).
    source = _lib_consumer_read.CONFIGMAP_RULES
    for path, docs in _lib_consumer_read.kubernetes_documents_of(source.files_in(monitor_dir)).items():
        for i, doc in enumerate(docs, start=1):   # each a Kubernetes object (#3426)
            if doc["kind"] != "ConfigMap":
                continue
            problem = _lib_consumer_read.rule_object_problem(doc)
            if problem is not None:
                bad.append(f"{path} (object {i}): {problem}")
                continue
            out[doc["metadata"]["name"]] = set(doc.get("data") or {})
    if bad:
        raise ConfigMapShapeError("; ".join(bad))
    return out


def deployment_mounts(deployment_path: Path) -> Dict[str, Dict[str, str]]:
    """{configMap.name: {projected items[].key: path}} from the `rules` projected volume.

    An empty inner dict means no `items:` → the whole ConfigMap is projected.
    """
    out: Dict[str, Dict[str, str]] = {}
    for doc in _lib_consumer_read.kubernetes_documents(str(deployment_path)):
        if doc["kind"] != "Deployment":   # every doc an object (#3426)
            continue
        volumes = (((doc.get("spec") or {}).get("template") or {}).get("spec") or {}).get("volumes") or []
        for vol in volumes:
            if not isinstance(vol, dict) or vol.get("name") != RULES_VOLUME_NAME:
                continue
            sources = ((vol.get("projected") or {}).get("sources")) or []
            for src in sources:
                cm = (src or {}).get("configMap") if isinstance(src, dict) else None
                if not isinstance(cm, dict):
                    continue
                name = cm.get("name")
                if not name:
                    continue
                items = cm.get("items") or []
                # {key: projected path}; path defaults to key when omitted.
                key_paths = {
                    str(it["key"]): str(it.get("path", it["key"]))
                    for it in items
                    if isinstance(it, dict) and it.get("key")
                }
                out[str(name)] = key_paths
    return out


def optional_mounts(deployment_path: Path) -> Set[str]:
    """configMap names the `rules` projected volume marks `optional: true`."""
    out: Set[str] = set()
    for doc in _lib_consumer_read.kubernetes_documents(str(deployment_path)):
        if doc["kind"] != "Deployment":
            continue
        volumes = (((doc.get("spec") or {}).get("template") or {}).get("spec") or {}).get("volumes") or []
        for vol in volumes:
            if not isinstance(vol, dict) or vol.get("name") != RULES_VOLUME_NAME:
                continue
            for src in ((vol.get("projected") or {}).get("sources")) or []:
                cm = (src or {}).get("configMap") if isinstance(src, dict) else None
                if isinstance(cm, dict) and cm.get("name") and cm.get("optional") is True:
                    out.add(str(cm["name"]))
    return out


def required_pack_configmaps(catalog: dict) -> Set[str]:
    """`prometheus-rules-<pack>` for every pack the catalog marks required."""
    return {f"prometheus-rules-{name}"
            for name, entry in catalog["packs"].items() if entry["required"]}


def check_required_not_optional(required: Set[str], optional: Set[str]) -> List[str]:
    """Check 4: a required pack's source is not `optional: true`."""
    return [
        f"ConfigMap '{name}' is a required pack (pack-catalog.yaml) but its source in "
        f"{DEPLOYMENT.name}'s '{RULES_VOLUME_NAME}' volume is `optional: true` → if the "
        f"ConfigMap is missing, Prometheus starts without its rules and nothing errors. "
        f"Drop `optional: true` for it."
        for name in sorted(required & optional)
    ]


def compiled_rules_problems(mounts: Dict[str, Dict[str, str]], optional: Set[str]) -> List[str]:
    """The compiled custom-alert rules' ConfigMap (`CUSTOM_ALERT_RULES_CONFIGMAP`)
    must be mounted `optional: true`: no file of this tree holds it (each
    deployment writes its own), so a deployment before its first
    `configmap-assemble` has none and Prometheus must still start."""
    name, _key = _lib_consumer_read.CUSTOM_ALERT_RULES_CONFIGMAP
    if name in mounts and name not in optional:
        return [f"ConfigMap '{name}' is written by `da-guard confd-split`, not by this tree, but its "
                f"source is not `optional: true` → Prometheus does not start until it exists. "
                f"Add `optional: true`."]
    return []


def check(packs: Dict[str, Set[str]], mounts: Dict[str, Set[str]]) -> List[str]:
    """Return a list of human-readable violation strings (empty = ok).

    `packs` / `mounts` are precomputed by the caller (configmap_rule_packs /
    deployment_mounts) so each manifest is parsed exactly once.
    """
    violations: List[str] = []

    for name in sorted(set(mounts) - set(packs)):
        violations.append(
            f"'{RULES_VOLUME_NAME}' projects ConfigMap '{name}', which no configmap-rules-*.yaml "
            f"defines → it projects nothing, or keeps the pod from starting. Remove the source or "
            f"add the ConfigMap."
        )
    for name, data_keys in sorted(packs.items()):
        if name not in mounts:
            violations.append(
                f"ConfigMap '{name}' (configmap-rules-*.yaml) is NOT mounted in "
                f"{DEPLOYMENT.name}'s '{RULES_VOLUME_NAME}' projected volume → its rules "
                f"are never loaded by Prometheus (dead code). Add a configMap source for it."
            )
            continue
        key_paths = mounts[name]
        if not key_paths:
            # whole-ConfigMap projection: each data key becomes a file named after the
            # key, so each key must itself end with the rule_files glob suffix.
            for k in sorted(data_keys):
                if not k.endswith(RULE_FILE_GLOB_SUFFIX):
                    violations.append(
                        f"ConfigMap '{name}': data: key '{k}' (whole-ConfigMap projection → "
                        f"filename) does not end with '{RULE_FILE_GLOB_SUFFIX}' → Prometheus "
                        f"rule_files glob ignores it (dead code)."
                    )
            continue
        item_keys = set(key_paths)
        for k in sorted(item_keys - data_keys):
            violations.append(
                f"ConfigMap '{name}': projected items[].key '{k}' has no matching data: "
                f"key → that path projects nothing (rule file missing). Fix the key/path."
            )
        for k in sorted(data_keys - item_keys):
            violations.append(
                f"ConfigMap '{name}': data: key '{k}' is not projected by any items[].key → "
                f"that rule file is silently dropped. Add an items entry (key+path)."
            )
        for k in sorted(item_keys):
            path = key_paths[k]
            if path and not path.endswith(RULE_FILE_GLOB_SUFFIX):
                violations.append(
                    f"ConfigMap '{name}': projected items[].path '{path}' (key '{k}') does not "
                    f"end with '{RULE_FILE_GLOB_SUFFIX}' → mounted but Prometheus rule_files "
                    f"glob ignores it (dead code). Fix the path extension."
                )
    return violations


def main(argv: List[str] | None = None) -> int:
    parser = ToolArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ci", action="store_true", help="CI mode (machine-terse output)")
    parser.add_argument("--monitor-dir", type=Path, default=MONITOR_DIR)
    parser.add_argument("--deployment", type=Path, default=None,
                        help="override deployment manifest (default: <monitor-dir>/deployment-prometheus.yaml)")
    args = parser.parse_args(argv)

    monitor_dir: Path = args.monitor_dir
    deployment: Path = args.deployment or (monitor_dir / "deployment-prometheus.yaml")

    if not monitor_dir.is_dir():
        print(f"Error: monitor dir not found: {monitor_dir}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    if not deployment.is_file():
        print(f"Error: deployment manifest not found: {deployment}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    try:
        packs = configmap_rule_packs(monitor_dir)
        mounts = deployment_mounts(deployment)
        name, key = _lib_consumer_read.CUSTOM_ALERT_RULES_CONFIGMAP
        violations = check({**packs, name: {key}}, mounts)
        violations += compiled_rules_problems(mounts, optional_mounts(deployment))
        violations += check_required_not_optional(
            required_pack_configmaps(_lib_pack_catalog.load_pack_catalog()),
            optional_mounts(deployment))
    except _lib_consumer_read.ConsumerReadError as exc:
        print(f"Error: cannot read a manifest the way kubectl does: {exc}", file=sys.stderr)
        for line in exc.stderr_lines:
            print(f"  {line}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    except ConfigMapShapeError as exc:
        print(f"Error: a rules ConfigMap cannot be read as a pack: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    n_packs = len(packs)
    if violations:
        print(f"ConfigMap mount completeness: {len(violations)} violation(s) "
              f"across {n_packs} configmap-rules-* pack(s):", file=sys.stderr)
        for v in violations:
            print(f"  - {v}", file=sys.stderr)
        return EXIT_VIOLATION

    if not args.ci:
        print(f"ConfigMap mount completeness: {n_packs} configmap-rules-* pack(s) "
              f"all mounted in {deployment.name} with matching keys.")
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
