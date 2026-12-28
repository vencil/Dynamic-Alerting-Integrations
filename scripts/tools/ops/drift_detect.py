#!/usr/bin/env python3
"""drift_detect.py — Cross-Cluster Configuration Drift Detection

Compare multiple config-dir directories (from different clusters or GitOps
branches) and detect unexpected configuration drift.

Produces a structured report of added/removed/modified files with per-file
diff summaries and reconciliation suggestions.

Usage:
    da-tools drift-detect --dirs cluster-a/conf.d,cluster-b/conf.d
    da-tools drift-detect --dirs dir-a,dir-b --json
    da-tools drift-detect --dirs dir-a,dir-b,dir-c --ci --markdown

Exit codes:
    0  no unexpected drift (or --dry-run)
    1  unexpected drift detected (CI mode)
"""

import argparse
import hashlib
import json
import os
import stat
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Library imports
# ---------------------------------------------------------------------------
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
from _lib_i18n import detect_cli_lang, i18n_text  # noqa: E402
from _lib_i18n import in_lang  # noqa: E402  (the one text-table lookup)
from _lib_exitcodes import add_json_arg  # noqa: E402  (--json, one definition)
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR, Report  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
import _lib_parse_cache  # noqa: E402  (#3206: da-guard's listing)
import _lib_input  # noqa: E402
from _lib_kubectl import KubectlError, kubectl_list, printable_stderr  # noqa: E402  (#3539)

# ---------------------------------------------------------------------------
# Bilingual help text
# ---------------------------------------------------------------------------
_HELP: Dict[str, Dict[str, str]] = {
    "description": {
        "zh": "比較多個 conf.d 目錄，或本機目錄與叢集上的 Prometheus"
              "Rule，找出不一致的檔案",
        "en": "Compare several conf.d directories, or a local directory with the "
              "PrometheusRules in a cluster, and find the files that differ",
    },
    "dirs": {
        "zh": "要比較的目錄，以逗號分隔。configmap 模式至少 2 個，oper"
              "ator 模式恰好 1 個",
        "en": "Directories to compare, comma-separated. At least 2 in configmap "
              "mode, exactly 1 in operator mode",
    },
    "labels": {
        "zh": "報告上每個目錄的名稱，以逗號分隔，順序與數量同 --dirs（預設：di"
              "r-1,dir-2,…）",
        "en": "Name of each directory in the report, comma-separated, in the order "
              "and number of --dirs (default: dir-1,dir-2,…)",
    },
    "ignore_prefix": {
        "zh": "檔名以這些字開頭時，不一致算預期內，以逗號分隔（預設：_cluster_"
              ",_local_）",
        "en": "Files whose name starts with one of these are expected to differ, "
              "comma-separated (default: _cluster_,_local_)",
    },
    "mode": {
        "zh": "configmap：比較多個目錄；operator：比較一個目錄與叢集上"
              "的 PrometheusRule（預設：configmap）",
        "en": "configmap: compare directories; operator: compare one directory with"
              " the PrometheusRules in a cluster (default: configmap)",
    },
    "kubeconfig": {
        "zh": "kubeconfig 的路徑。只用在 operator 模式",
        "en": "Path to the kubeconfig. Only in operator mode",
    },
    "context": {
        "zh": "Kubernetes context 的名稱。只用在 operator "
              "模式",
        "en": "Name of the Kubernetes context. Only in operator mode",
    },
    "namespace": {
        "zh": "PrometheusRule 所在的 namespace。只用在 ope"
              "rator 模式（預設：monitoring）",
        "en": "Namespace of the PrometheusRules. Only in operator mode (default: "
              "monitoring)",
    },
}

# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

EXPECTED_PREFIXES = ("_cluster_", "_local_")


@dataclass
class FileManifest:
    """SHA-256 manifest for a single config directory."""

    label: str
    path: str
    files: Dict[str, str] = field(default_factory=dict)  # filename → sha256


@dataclass
class DriftItem:
    """A single drift finding between two directories."""

    filename: str
    drift_type: str  # "added" | "removed" | "modified"
    source_label: str
    target_label: str
    expected: bool = False  # True if file matches EXPECTED_PREFIXES
    source_sha: str = ""
    target_sha: str = ""


@dataclass
class DriftReport:
    """Comparison result between a pair of directories."""

    source_label: str
    target_label: str
    items: List[DriftItem] = field(default_factory=list)

    @property
    def unexpected_count(self) -> int:
        return sum(1 for i in self.items if not i.expected)

    @property
    def expected_count(self) -> int:
        return sum(1 for i in self.items if i.expected)


# ---------------------------------------------------------------------------
# Core logic
# ---------------------------------------------------------------------------

def _file_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a file. A file da-guard listed under a
    judged ``--dirs`` tree that is gone now is the tree changed since: rc 2,
    the flag named (#3724), never a crash."""
    h = hashlib.sha256()
    try:
        h.update(path.read_bytes())
    except OSError as e:
        _lib_parse_cache.refuse_gone(path, e)
        raise
    return h.hexdigest()


def compute_dir_manifest(dir_path: str, label: str = "") -> FileManifest:
    """Build a SHA-256 manifest for every config file of a directory tree,
    as da-guard lists them (the exporter's walk), keyed by the POSIX path
    relative to the directory: `a/t.yaml` and `b/t.yaml` are two files, and a
    tenant file moved between sub-directories is one removed and one added.

    ⛔ #3751: "is it there" is never asked again here — `main` judged
    ``--dirs`` once (`_lib_parse_cache.declared_trees`). An ``is_dir`` of its
    own read a directory gone since as one holding no file: every file of
    the other side reported as drift. da-guard's listing of a directory
    that is gone fails closed (ParseTreeError, rc 2)."""
    p = Path(dir_path)
    manifest = FileManifest(
        label=label or p.name,
        path=str(p.resolve()),
    )

    # The whole tree, as the exporter reads it (ADR-200 mixed mode). #3206:
    # which files there are is da-guard's listing, one reader per
    # directory — a tree Go names paths on ends the run there, every such
    # path named, exit 2.
    listing = _lib_parse_cache.reader_for(p).listing()
    for e in listing.config_files():
        manifest.files[e.path] = _file_sha256(p / e.path)

    return manifest


def compare_manifests(
    source: FileManifest,
    target: FileManifest,
    ignore_prefixes: Tuple[str, ...] = EXPECTED_PREFIXES,
) -> DriftReport:
    """Compare two directory manifests and classify drift.

    Returns a DriftReport with items categorized as added/removed/modified.
    """
    report = DriftReport(
        source_label=source.label,
        target_label=target.label,
    )

    all_files = sorted(set(source.files) | set(target.files))

    for filename in all_files:
        in_source = filename in source.files
        in_target = filename in target.files
        # A prefix names a file, wherever in the tree it is.
        is_expected = any(PurePosixPath(filename).name.startswith(p)
                          for p in ignore_prefixes)

        if in_source and not in_target:
            report.items.append(DriftItem(
                filename=filename,
                drift_type="removed",
                source_label=source.label,
                target_label=target.label,
                expected=is_expected,
                source_sha=source.files[filename],
            ))
        elif not in_source and in_target:
            report.items.append(DriftItem(
                filename=filename,
                drift_type="added",
                source_label=source.label,
                target_label=target.label,
                expected=is_expected,
                target_sha=target.files[filename],
            ))
        elif source.files[filename] != target.files[filename]:
            report.items.append(DriftItem(
                filename=filename,
                drift_type="modified",
                source_label=source.label,
                target_label=target.label,
                expected=is_expected,
                source_sha=source.files[filename],
                target_sha=target.files[filename],
            ))

    return report


def analyze_drift(
    dirs: List[str],
    labels: Optional[List[str]] = None,
    ignore_prefixes: Tuple[str, ...] = EXPECTED_PREFIXES,
) -> List[DriftReport]:
    """Pairwise comparison of all config directories.

    Returns list of DriftReports (one per pair).
    """
    if labels is None:
        labels = [f"dir-{i + 1}" for i in range(len(dirs))]

    manifests = [
        compute_dir_manifest(d, label=labels[i])
        for i, d in enumerate(dirs)
    ]

    reports = []
    for i in range(len(manifests)):
        for j in range(i + 1, len(manifests)):
            report = compare_manifests(
                manifests[i], manifests[j],
                ignore_prefixes=ignore_prefixes,
            )
            reports.append(report)

    return reports


def _copy_command(src: str, dst: str, path: str) -> str:
    """`cp` of *path* (relative to each side) from *src* to *dst*; a file
    in a sub-directory may land where the other side has no such directory
    yet, so that one is made first."""
    parent = PurePosixPath(path).parent
    mkdir = f"mkdir -p {dst}/{parent} && " if str(parent) != "." else ""
    return f"{mkdir}cp {src}/{path} {dst}/{path}"


def suggest_reconcile(item: DriftItem, is_operator: bool = False) -> str:
    """Generate a reconciliation suggestion for a drift item."""
    if is_operator:
        return _operator_suggest_reconcile(item)

    # ConfigMap mode
    if item.drift_type == "added":
        return (
            f"Copy {item.filename} from {item.target_label} to "
            f"{item.source_label}, or remove from {item.target_label} "
            f"if unintended: "
            f"{_copy_command(item.target_label, item.source_label, item.filename)}"
        )
    elif item.drift_type == "removed":
        return (
            f"Copy {item.filename} from {item.source_label} to "
            f"{item.target_label}, or remove from {item.source_label} "
            f"if deprecated: "
            f"{_copy_command(item.source_label, item.target_label, item.filename)}"
        )
    else:  # modified
        return (
            f"Review diff for {item.filename} between "
            f"{item.source_label} and {item.target_label}: "
            f"diff {item.source_label}/{item.filename} "
            f"{item.target_label}/{item.filename}"
        )


def _operator_suggest_reconcile(item: DriftItem) -> str:
    """Generate CRD-specific reconciliation suggestions."""
    if item.drift_type == "added":
        return (
            f"CRD exists in cluster but no local source: "
            f"review PrometheusRule {item.filename} in cluster"
        )
    elif item.drift_type == "removed":
        return (
            f"CRD missing from cluster: "
            f"kubectl apply -f {item.filename}"
        )
    else:  # modified
        return (
            f"Drift detected in PrometheusRule {item.filename}: "
            f"review and re-apply from local source"
        )


# ---------------------------------------------------------------------------
# Operator mode: CRD manifest & comparison
# ---------------------------------------------------------------------------

#: Seconds the one `kubectl get prometheusrules` of operator mode may take.
_KUBECTL_TIMEOUT_S = 30


def compute_crd_manifest(
    namespace: str,
    kubeconfig: Optional[str] = None,
    context: Optional[str] = None,
) -> FileManifest:
    """Build manifest from in-cluster PrometheusRule CRDs.

    Runs: kubectl get prometheusrules -n {namespace} -o json
    For each CRD, computes SHA-256 of spec.groups JSON.

    Returns FileManifest with label="cluster-crd" and files={name: sha256}.
    A read kubectl did not answer — not on PATH, not startable, out of time,
    a non-zero exit, output that is not a list of objects — is
    ``KubectlError`` (``_lib_kubectl``, #3539): rc 2, an ``ERROR:`` line.
    When kubectl exited non-zero its whole stderr follows that line (client-go
    logs the reason for an unreachable cluster before kubectl's own last
    line), control characters replaced.
    """
    try:
        # kubectl keeps this tool's stdin, as before #3539: an exec
        # credential plugin may prompt on the terminal.
        items = kubectl_list("prometheusrules", namespace=namespace,
                             kubeconfig=kubeconfig, context=context,
                             timeout=_KUBECTL_TIMEOUT_S, inherit_stdin=True)
    except KubectlError as exc:
        said = printable_stderr(exc.stderr)
        # Nothing to add when the message already holds all of it (one short
        # line). One LONG line is cut to 300 characters in the message, so it
        # is printed too — "one line" was the wrong test (review of #3539).
        if said in str(exc):
            raise
        raise KubectlError(f"{exc}\nkubectl's stderr:\n{said}") from exc
    manifest = FileManifest(label="cluster-crd", path=f"kubernetes:{namespace}")
    for item in items:
        name = item.get("metadata", {}).get("name", "unknown")
        spec_groups = item.get("spec", {}).get("groups", [])
        spec_json = json.dumps(spec_groups, sort_keys=True, separators=(',', ':'))
        sha = hashlib.sha256(spec_json.encode()).hexdigest()
        manifest.files[f"{name}.yaml"] = sha

    return manifest


def compare_local_vs_crd(
    local_dir: str,
    crd_manifest: FileManifest,
    ignore_prefixes: Tuple[str, ...] = EXPECTED_PREFIXES,
) -> DriftReport:
    """Compare local directory vs in-cluster CRD manifest.

    Builds local manifest using compute_dir_manifest, then compares
    using existing compare_manifests logic.

    Returns DriftReport showing drift between local and cluster CRD state.
    """
    local_manifest = compute_dir_manifest(local_dir, label="local")
    return compare_manifests(local_manifest, crd_manifest,
                             ignore_prefixes=ignore_prefixes)


# ---------------------------------------------------------------------------
# Report builders
# ---------------------------------------------------------------------------

def build_summary(reports: List[DriftReport], is_operator: bool = False) -> dict:
    """Build a structured summary from all pairwise reports."""
    total_unexpected = sum(r.unexpected_count for r in reports)
    total_expected = sum(r.expected_count for r in reports)
    total_items = sum(len(r.items) for r in reports)

    pairs = []
    for r in reports:
        pair_data = {
            "source": r.source_label,
            "target": r.target_label,
            "total_drift": len(r.items),
            "unexpected": r.unexpected_count,
            "expected": r.expected_count,
            "items": [],
        }
        for item in r.items:
            item_data = {
                "filename": item.filename,
                "type": item.drift_type,
                "expected": item.expected,
                "suggestion": (
                    suggest_reconcile(item, is_operator=is_operator)
                    if not item.expected else ""
                ),
            }
            if item.source_sha:
                item_data["source_sha"] = item.source_sha[:12]
            if item.target_sha:
                item_data["target_sha"] = item.target_sha[:12]
            pair_data["items"].append(item_data)
        pairs.append(pair_data)

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "pair_count": len(reports),
        "total_drift": total_items,
        "unexpected_drift": total_unexpected,
        "expected_drift": total_expected,
        "drift_free": total_unexpected == 0,
        "pairs": pairs,
    }


def format_text_report(summary: dict) -> str:
    """Format a human-readable text report."""
    lines = []
    lines.append("=" * 60)
    lines.append("Cross-Cluster Configuration Drift Report")
    lines.append("=" * 60)
    lines.append(f"Pairs compared: {summary['pair_count']}")
    lines.append(f"Total drift:    {summary['total_drift']}")
    lines.append(f"  Unexpected:   {summary['unexpected_drift']}")
    lines.append(f"  Expected:     {summary['expected_drift']}")
    lines.append("")

    if summary["drift_free"]:
        lines.append("✓ No unexpected drift detected.")
        return "\n".join(lines)

    for pair in summary["pairs"]:
        if not pair["items"]:
            continue
        lines.append(f"--- {pair['source']} ↔ {pair['target']} ---")
        for item in pair["items"]:
            marker = "  " if item["expected"] else "✗ "
            sha_info = ""
            if item.get("source_sha") and item.get("target_sha"):
                sha_info = (
                    f" [{item['source_sha']}→{item['target_sha']}]"
                )
            lines.append(
                f"  {marker}{item['type']:10s} {item['filename']}{sha_info}"
            )
            if item.get("suggestion"):
                lines.append(f"    → {item['suggestion']}")
        lines.append("")

    return "\n".join(lines)


def format_markdown_report(summary: dict) -> str:
    """Format a Markdown report."""
    lines = []
    lines.append("# Cross-Cluster Configuration Drift Report")
    lines.append("")
    lines.append(f"**Generated**: {summary['timestamp']}")
    lines.append(f"**Pairs**: {summary['pair_count']} | "
                 f"**Drift**: {summary['total_drift']} "
                 f"({summary['unexpected_drift']} unexpected, "
                 f"{summary['expected_drift']} expected)")
    lines.append("")

    if summary["drift_free"]:
        lines.append("> ✅ No unexpected drift detected.")
        return "\n".join(lines)

    for pair in summary["pairs"]:
        if not pair["items"]:
            continue
        lines.append(f"## {pair['source']} ↔ {pair['target']}")
        lines.append("")
        lines.append("| File | Type | Expected | SHA (source→target) |")
        lines.append("|------|------|----------|---------------------|")
        for item in pair["items"]:
            expected_str = "✅" if item["expected"] else "❌"
            sha_str = ""
            if item.get("source_sha") and item.get("target_sha"):
                sha_str = f"`{item['source_sha']}`→`{item['target_sha']}`"
            elif item.get("source_sha"):
                sha_str = f"`{item['source_sha']}`→(none)"
            elif item.get("target_sha"):
                sha_str = f"(none)→`{item['target_sha']}`"
            lines.append(
                f"| {item['filename']} | {item['type']} "
                f"| {expected_str} | {sha_str} |"
            )
        lines.append("")

        # Suggestions for unexpected
        unexpected = [i for i in pair["items"] if not i["expected"]]
        if unexpected:
            lines.append("### Reconciliation Suggestions")
            lines.append("")
            for item in unexpected:
                if item.get("suggestion"):
                    lines.append(f"- **{item['filename']}**: {item['suggestion']}")
            lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    """Build argparse parser with bilingual help."""
    lang = detect_cli_lang()
    h = in_lang(_HELP, lang)

    parser = ToolArgumentParser(
        description=h["description"],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    # #3751: each item is a directory judged on its own; an empty item is
    # refused, an item is not stripped (the rule of every list flag).
    _lib_input.add_input(
        parser, "--dirs", select=_lib_input.DA_GUARD_LISTS, separator=",",
        required=True, metavar="LIST", help=h["dirs"],
    )
    parser.add_argument(
        "--mode", default="configmap", choices=["configmap", "operator"],
        help=h["mode"],
    )
    parser.add_argument(
        "--labels", default=None, metavar="LIST",
        help=h["labels"],
    )
    parser.add_argument(
        "--ignore-prefix", default="_cluster_,_local_", metavar="LIST",
        help=h["ignore_prefix"],
    )
    parser.add_argument(
        "--kubeconfig", default=None, metavar="FILE",
        help=h["kubeconfig"],
    )
    parser.add_argument(
        "--context", default=None, metavar="NAME",
        help=h["context"],
    )
    parser.add_argument(
        "--namespace", default="monitoring", metavar="NAME",
        help=h["namespace"],
    )
    add_json_arg(parser, i18n_text("輸出 JSON", "Print JSON"))
    parser.add_argument("--markdown", action="store_true",
                        help=i18n_text("輸出 Markdown", "Print Markdown"))
    parser.add_argument("--ci", action="store_true",
                        help=i18n_text("有預期外的不一致時，結束碼是 1",
                                       "Exit 1 when files differ unexpectedly"))
    return parser


@_lib_parse_cache.session()  # one reader per directory for the run
@_lib_parse_cache.exit_on_parse_tree_error  # #3206: the listing is da-guard's — rc 2, named
def main():
    """CLI entry point for drift detection."""
    parser = build_parser()
    args = parser.parse_args()

    # #3751: judged once — each directory, a root da-guard cannot list —
    # naming --dirs; nothing below asks again.
    dirs = [str(d) for d in _lib_parse_cache.declared_trees(args, "dirs", lang="en")]
    ignore_prefixes = tuple(
        p.strip() for p in args.ignore_prefix.split(",") if p.strip()
    )

    # Operator mode: compare local vs in-cluster CRDs
    if args.mode == "operator":
        if len(dirs) != 1:
            print("ERROR: operator mode requires exactly 1 directory",
                  file=sys.stderr)
            sys.exit(EXIT_CALLER_ERROR)

        local_dir = dirs[0]

        crd_manifest = compute_crd_manifest(
            namespace=args.namespace,
            kubeconfig=args.kubeconfig,
            context=args.context,
        )
        report = compare_local_vs_crd(
            local_dir, crd_manifest,
            ignore_prefixes=ignore_prefixes
        )
        summary = build_summary([report], is_operator=True)

    # ConfigMap mode: multi-directory comparison
    else:
        if len(dirs) < 2:
            print("ERROR: configmap mode requires at least 2 directories",
                  file=sys.stderr)
            sys.exit(EXIT_CALLER_ERROR)

        labels = None
        if args.labels is not None:  # #3751: `--labels ''` is an empty item, not none given
            # #3751: the rule of --dirs, whose items it pairs with: an empty
            # item refused, an item not stripped.
            labels = args.labels.split(",")
            if "" in labels:
                parser.error(f"argument --labels: an empty item in {args.labels!r} "
                             "(','-separated labels)")
            if len(labels) != len(dirs):
                print("ERROR: --labels count must match --dirs count",
                      file=sys.stderr)
                sys.exit(EXIT_CALLER_ERROR)

        reports = analyze_drift(dirs, labels=labels,
                                ignore_prefixes=ignore_prefixes)
        summary = build_summary(reports, is_operator=False)

    failed = args.ci and not summary["drift_free"]
    # Output (same for both modes)
    if args.json:
        # #3216: run() encodes it
        return Report(summary, EXIT_VIOLATION if failed else EXIT_OK)
    if args.markdown:
        print(format_markdown_report(summary))
    else:
        print(format_text_report(summary))
    return EXIT_VIOLATION if failed else EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
