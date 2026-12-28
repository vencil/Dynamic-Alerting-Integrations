#!/usr/bin/env python3
"""
blind_spot_discovery.py — Scan Prometheus targets and cross-reference tenant configs
to find cluster instances of an exporter kind no tenant declares
(`_expected_exporters`, the declaration per-tenant exporter liveness pages from).

Complements analyze_rule_pack_gaps.py (custom rule vs Rule Pack coverage).
Blind Spot Discovery analyzes infrastructure coverage vs tenant config coverage.

Limitation: the kind of a live target is inferred from its job name
(`JOB_KIND_MAP`, generated from the pack catalog's `job_names`), which covers
the database-like kinds only. A live nginx or jvm exporter is reported as
`unrecognized` and is never a blind spot; a DECLARED nginx / jvm still counts
as covered. No `nginx` job keyword is written on purpose: it would match the
platform's ingress-nginx jobs; a jvm is not told by its job name.

Usage:
  python3 scripts/tools/ops/blind_spot_discovery.py --prometheus http://localhost:9090 --config-dir conf.d/
  python3 scripts/tools/ops/blind_spot_discovery.py --config-dir conf.d/ --json-output
"""
import argparse
import os
import re
import sys
import textwrap

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, '..'))  # Repo subdir layout
from _lib_i18n import i18n_text  # noqa: E402
from _lib_io import safe_label  # noqa: E402  (#1538 output-layer escaping)
from _lib_io import add_prometheus_arg, prometheus_url, exit_on_yaml_file_error  # noqa: E402
# #4026, #4097: the exporter kinds a tenant is monitored for are the ones its
# `_expected_exporters` declares, as the exporter reads it
# (`da-guard served-values --config-facts`) — the declaration the exporter
# turns into `tenant_expected_exporter{tenant,pack}` (#869, #2737). No
# instant, schedule or gather enters it.
from _lib_tenant_values import (  # noqa: E402
    ServedValuesError,
    exit_on_served_values_error,
    expected_exporter_kinds,
    load_served_facts,
    print_load_warnings,
)
from _lib_validation import shown_key  # noqa: E402  (#3961: a key from the tree, shown)
from _lib_exitcodes import EXIT_OK, Report  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_prometheus import prometheus_targets  # noqa: E402
import _lib_input  # noqa: E402
import _lib_parse_cache  # noqa: E402
# The kinds a tenant may declare: the registry's packs with a presence metric,
# as the generated module carries them (no repo tree needed, #4097).
from _rule_packs_generated import EXPECTED_EXPORTER_KINDS  # noqa: E402
# Job name or keyword -> kind: the pack catalog's `job_names`, in catalog
# order, generated beside the kinds (#4989).
from _rule_packs_generated import JOB_KIND_MAP  # noqa: E402


def query_prometheus_targets(prom_url):
    """Fetch active targets from Prometheus /api/v1/targets.

    Returns list of dicts: [{job, instance, namespace, labels}].

    Raises ``QueryError`` (#3133) when Prometheus did not answer with a list of
    targets — uncaught, it ends the run at rc 2. It used to come back as ``[]``
    and the report listed every tenant's DB as unseen at rc 0.
    """
    targets = []
    for target in prometheus_targets(prom_url):
        labels = target.get("labels", {})
        targets.append({
            "job": labels.get("job", ""),
            "instance": labels.get("instance", ""),
            "namespace": labels.get("namespace", ""),
            "labels": labels,
        })
    return targets


def extract_db_instances(targets, exclude_jobs=None):
    """Map targets to exporter kinds by job name.

    Returns {kind: set(instance_ids)} where instance_id is "namespace/instance".
    Unrecognized jobs are grouped under "unknown".
    """
    exclude = set(exclude_jobs or [])
    result = {}
    for t in targets:
        job = t["job"]
        if job in exclude:
            continue

        # Try exact match, then prefix match
        kind = _infer_kind_from_job(job)
        instance_id = f"{t['namespace']}/{t['instance']}" if t["namespace"] else t["instance"]
        result.setdefault(kind, set()).add(instance_id)

    return result


def _infer_kind_from_job(job):
    """Infer the exporter kind from a job name using JOB_KIND_MAP.

    Matching strategy (in order):
    1. Exact match against full job name
    2. Segment match — split job name by separators; the first segment, in
       the job name's own order, that is a known name decides
    This avoids false positives like 'es' matching 'prometheus', and the
    answer for a job with two known segments (``kafka-es``) does not depend
    on the order of JOB_KIND_MAP.
    """
    job_lower = job.lower()
    # Exact match
    if job_lower in JOB_KIND_MAP:
        return JOB_KIND_MAP[job_lower]
    # Segment match (split by common separators: -, _, ., /)
    for segment in re.split(r'[-_.\s/]+', job_lower):
        if segment in JOB_KIND_MAP:
            return JOB_KIND_MAP[segment]
    return "unknown"


def load_declared_kinds(config_dir):
    """Which tenants declare each exporter kind.

    Returns {kind: set(tenant_ids)}.

    A tenant is monitored for the kinds its `_expected_exporters` declares
    (#4026, #4097), wherever the exporter reads it from — the tenant file (at
    any depth), a root platform file's `tenants.<id>` entry, a profile the
    tenant binds; a subdirectory `_defaults.yaml` is not one —
    (`load_served_facts`, `da-guard served-values --config-facts`). That is
    the declaration the exporter emits `tenant_expected_exporter{tenant,
    pack}` from, so a tenant counted here is one `TenantExporterAbsent`
    pages for when no exporter of that kind is up (#869, #2737). The
    threshold keys a tenant is served do not enter: every tenant is served
    the built-in layer's keys (#3832), so a key's prefix says what the
    platform ships, not what the tenant runs. No instant is read, so neither
    the time the run starts at nor a schedule changes the answer.

    Files the load serves no tenant from are named on stderr, after whatever
    da-guard prints on stderr (line by line, each behind `DA_GUARD_PREFIX`).
    da-guard missing or failing, a file the load cannot decode, or declared
    kinds that are not a list of strings raises (the CLI exits 2). An entry
    may be `kind@cluster` (#4097): the kind it declares is the part before
    `@` — this tool compares kinds, and a kind declared for one cluster is
    a kind the tenant is monitored for. So does
    a *config_dir* that is not there or not a directory (#3392) — judged by
    `main` (`_lib_parse_cache.declared_trees`, #3751), never again here.
    """
    result = {}
    facts = load_served_facts(config_dir)
    print_load_warnings(facts)
    for t_name, tenant in facts.tenants.items():
        declared = tenant.expected_exporters
        if not (isinstance(declared, (list, tuple)) and all(isinstance(d, str) for d in declared)):
            raise ServedValuesError(
                f"da-guard served-values: tenant '{shown_key(t_name)}' carries "
                f"expected_exporters that are not a list of strings "
                f"({type(declared).__name__})", None, "")
        for kind in expected_exporter_kinds(declared):
            result.setdefault(kind, set()).add(t_name)

    return result


def find_blind_spots(live_instances, declared_kinds):
    """Compare live cluster instances vs what tenants declare.

    Returns list of dicts: [{kind, live_count, monitored_tenants, status}].

    A declared kind the registry does not have (not one of
    `EXPECTED_EXPORTER_KINDS`) is `unknown_declaration`, never `covered`: it
    has no presence metric, so `TenantExporterAbsent` could never clear for
    it (#4026). The exporter refuses such a value itself (#4097: it serves no
    kind it does not know), so this only shows a da-guard and a tool of
    different versions.
    """
    known = frozenset(EXPECTED_EXPORTER_KINDS)
    all_kinds = ((set(live_instances) - {"unknown"})
                 | (set(declared_kinds) & known))

    results = []
    for kind in sorted(all_kinds):
        live = live_instances.get(kind, set())
        tenants = declared_kinds.get(kind, set())
        status = "covered" if tenants else "blind_spot"
        results.append({
            "kind": kind,
            "live_count": len(live),
            "live_instances": sorted(live),
            "monitored_tenants": sorted(tenants),
            "monitored_count": len(tenants),
            "status": status,
        })

    for kind in sorted(set(declared_kinds) - known):
        tenants = declared_kinds[kind]
        results.append({
            "kind": kind,
            "live_count": 0,
            "live_instances": [],
            "monitored_tenants": sorted(tenants),
            "monitored_count": len(tenants),
            "status": "unknown_declaration",
        })

    # Add unknown targets summary
    unknown = live_instances.get("unknown", set())
    if unknown:
        results.append({
            "kind": "unknown",
            "live_count": len(unknown),
            "live_instances": sorted(unknown),
            "monitored_tenants": [],
            "monitored_count": 0,
            "status": "unrecognized",
        })

    return results


def render_report(results):
    """Render a text report of blind spot analysis."""
    lines = []
    lines.append("=" * 60)
    lines.append("  Blind Spot Discovery Report")
    lines.append("=" * 60)
    lines.append("")

    blind_spots = [r for r in results if r["status"] == "blind_spot"]
    covered = [r for r in results if r["status"] == "covered"]
    unknown = [r for r in results if r["status"] == "unrecognized"]
    undeclarable = [r for r in results if r["status"] == "unknown_declaration"]

    if blind_spots:
        lines.append("BLIND SPOTS (cluster instances of an exporter kind no tenant declares in _expected_exporters):")
        lines.append("")
        for r in blind_spots:
            lines.append(f"  ⚠ {safe_label(r['kind'])}: {r['live_count']} instance(s) in cluster, "
                         "0 tenants declare it")
            for inst in r["live_instances"][:5]:
                lines.append(f"      - {safe_label(inst)}")
            if r["live_count"] > 5:
                lines.append(f"      ... and {r['live_count'] - 5} more")
        lines.append("")

    if covered:
        lines.append("COVERED (instances of an exporter kind a tenant declares in _expected_exporters):")
        lines.append("")
        for r in covered:
            lines.append(f"  ✓ {safe_label(r['kind'])}: {r['live_count']} instance(s), "
                         f"{r['monitored_count']} tenant(s) declaring it "
                         f"({safe_label(', '.join(r['monitored_tenants']))})")
        lines.append("")

    if undeclarable:
        lines.append("UNKNOWN DECLARATIONS (a declared kind this tool's registry does not have; "
                     "TenantExporterAbsent never clears for it):")
        lines.append("")
        for r in undeclarable:
            lines.append(f"  ✗ {safe_label(r['kind'])}: declared by {r['monitored_count']} tenant(s) "
                         f"({safe_label(', '.join(r['monitored_tenants']))})")
        lines.append("")

    if unknown:
        lines.append("UNRECOGNIZED (job names not mapped to any exporter kind):")
        lines.append("")
        for r in unknown:
            for inst in r["live_instances"][:5]:
                lines.append(f"  ? {safe_label(inst)}")
            if r["live_count"] > 5:
                lines.append(f"  ... and {r['live_count'] - 5} more")
        lines.append("")

    # Summary
    total_blind = sum(r["live_count"] for r in blind_spots)
    total_covered = sum(r["live_count"] for r in covered)
    lines.append("-" * 60)
    lines.append(f"Summary: {len(covered)} kind(s) covered, "
                 f"{len(blind_spots)} blind spot(s), "
                 f"{len(undeclarable)} unknown declaration(s), "
                 f"{total_covered} monitored instance(s), "
                 f"{total_blind} unmonitored instance(s)")

    return "\n".join(lines)


def build_parser():
    """Build CLI argument parser."""
    parser = ToolArgumentParser(
        description=i18n_text(
            "找出叢集裡有、但沒有租戶宣告的 exporter 種類",
            "Find exporter kinds that run in the cluster but that no tenant declares"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent("""
            Examples:
              %(prog)s --prometheus http://localhost:9090 --config-dir conf.d/
              %(prog)s --config-dir conf.d/ --json-output
              %(prog)s --config-dir conf.d/ --exclude-jobs prometheus,node-exporter

            Limitation:
              A live target's kind is inferred from its job name, for the
              database-like kinds only. A live nginx or jvm exporter is reported
              as "unrecognized" and is never a blind spot; a declared nginx / jvm
              (_expected_exporters) still counts as covered.
        """),
    )
    add_prometheus_arg(parser,
                       help_text=i18n_text(
                           "Prometheus 的位址（預設：$PROMETHEUS_URL，否則 http://localhost:9090）",
                           "Prometheus address (default: $PROMETHEUS_URL, else http://localhost:9090)"))
    # #3751: an empty conf.d is refused naming the flag (it was da-guard's
    # "no .yaml files found in <path>", rc 2, the flag unnamed).
    _lib_input.add_input(parser, "--config-dir", select=_lib_input.DA_GUARD_LISTS,
                         empty=_lib_input.EMPTY_REFUSED, required=True, metavar="DIR",
                         help=i18n_text("要檢查的 conf.d 目錄", "The conf.d directory to check"))
    parser.add_argument("--json-output", action="store_true",
                        help=i18n_text("輸出 JSON", "Print JSON"))
    parser.add_argument("--exclude-jobs", default=None, metavar="LIST",
                        help=i18n_text("不檢查的 job 名稱，以逗號分隔",
                                       "Job names to leave out, comma-separated"))
    return parser


@exit_on_yaml_file_error  # #1654: unreadable tenant file → rc 2, named
@exit_on_served_values_error  # #2115: da-guard missing or failing → rc 2, named
@_lib_parse_cache.exit_on_parse_tree_error  # #3751: no usable parse-tree → rc 2
def main():
    """Entry point."""
    parser = build_parser()
    args = parser.parse_args()
    # One reader of --config-dir for the run: the one `declared_trees` judged.
    with _lib_parse_cache.session():
        return _main(args)


def _main(args):
    # #3751: judged once, before anything else is asked — the path, a root
    # da-guard cannot list, a tree with no config file — each refusal
    # naming --config-dir (a CallerError: rc 2 through `run()`).
    [config_dir] = _lib_parse_cache.declared_trees(args, "config_dir", lang="en")
    exclude_jobs = [j.strip() for j in args.exclude_jobs.split(",")] if args.exclude_jobs else []

    # 1. Load the declared exporter kinds from tenant configs — FIRST (#3206): a
    # conf.d da-guard validation names paths on ends the run through the
    # shared refusal before anything else is asked (Prometheus included).
    monitored = load_declared_kinds(config_dir)

    # 2. Query Prometheus targets
    # #3528: --prometheus, else $PROMETHEUS_URL judged here (empty = unset)
    targets = query_prometheus_targets(prometheus_url(args.prometheus))
    if not targets:
        print("WARN: No active targets found (Prometheus answered with none)",
              file=sys.stderr)

    # 3. Extract DB instances from targets
    live_instances = extract_db_instances(targets, exclude_jobs=exclude_jobs)

    # 4. Find blind spots
    results = find_blind_spots(live_instances, monitored)

    # 5. Output
    if args.json_output:
        return Report(results)  # #3216: run() encodes it
    print(render_report(results))
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
