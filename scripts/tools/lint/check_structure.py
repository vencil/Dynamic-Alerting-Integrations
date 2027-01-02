#!/usr/bin/env python3
"""check_structure.py — Project structure enforcement.

Pre-commit hook that validates the repository's directory layout stays
normalised.  Catches common drift scenarios:

  1. scripts/tools/ root should only contain allowed files (shared lib,
     validate_all)
  2. Test files (test_*.py) should only live under tests/
  3. Test output directories should not be tracked
  4. Script placement (#5021, #5197): see "Where a script lives" below

Where a script lives (#5021):

  scripts/ops/          CI / ops runners: what a workflow, the Makefile or a
                        git / session hook calls to DO something — build, run
                        an e2e, mirror an image, download a pinned binary,
                        ask a registry — plus their shell wrappers and env
                        files. A check that needs the network or a release
                        moment may live here (check_image_refs_resolve.py,
                        check_promtool_matches_image.sh, ...).
  scripts/tools/lint/   read-only verdicts over the tree (pass / fail), the
                        kind pre-commit gates a commit with.
  scripts/tools/dx/     contributor tooling: generators, release helpers,
                        checks of state outside the tree.
  scripts/tools/ops/    the operator-facing da-tools CLIs.
  scripts/bench/        the Go micro-benchmarks: the scripts that measure,
                        compare and report them, and their Go modules. Other
                        performance scripts go by what they do: a runner in
                        scripts/ops/, a contributor tool in scripts/tools/dx/.
  scripts/tools/        (root) shared libraries, allowlisted below.

  What is enforced mechanically (the rest is review):
    a. no shared Python library (`_lib_*.py`) under scripts/ops/ — the shared
       libraries are scripts/tools/ root files (ALLOWED_TOOLS_ROOT);
    b. a pre-commit hook that runs a `check_*.py` / `check_*.sh` from
       scripts/ runs it from scripts/tools/lint/ — a verdict that gates a
       commit is a lint, and lives with the lints, not in scripts/ops/ or
       scripts/tools/dx/;
    c. no `bench_*` / `bench-*` file or directory under scripts/tools/ops/:
       a benchmark is not an operator-facing CLI.

(A docs/-root `.jsx` placement rule lived here until #5021: the portal's JSX
moved to tools/portal/ and docs/ has none, so it guarded nothing.)

Usage:
    python3 scripts/tools/lint/check_structure.py          # report mode
    python3 scripts/tools/lint/check_structure.py --ci      # exit 1 on violations

Exit codes:
    0 = clean
    1 = violations found (--ci mode)
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

# cp950-console --help hardening (da-tools ROI r4 W7): importing a root lib
# reconfigures stdout errors at import time — before argparse can print
# --help — so unencodable help chars degrade instead of crashing on a
# legacy Windows console. scripts/tools is one level up from lint/.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _lib_compat  # noqa: E402,F401  (import-time side effect; see _lib_compat)

# ── Config ──────────────────────────────────────────────────────────

# Files allowed directly in scripts/tools/ (not in a subdirectory)
ALLOWED_TOOLS_ROOT = {
    "_lib_constants.py",
    "_lib_io.py",
    "_lib_output.py",      # #4223: the output entries, no PyYAML / _lib_constants (_lib_io re-exports them)
    "_lib_validation.py",
    "_lib_prometheus.py",
    "_lib_cluster_identity.py",  # #4097: the one reading of a Prometheus' cluster identity, stdlib only
    "_lib_adr_refs.py",  # #5054: the one ADR-reference parser (the section-ref lint, adr_refs.py)
    "_lib_adr_topics.py",  # #5054: ADR topic ranges, issued numbers, slug (generate_adr_index.py, adr_refs.py new)
    "_lib_atomic_write.py",  # #3107: the one atomic writer (was dx/_atomic_write.py)
    "_lib_kubectl.py",     # #3207/#3210: the one cluster reader (kubectl get -o json)
    "_lib_engine.py",      # #3611: external-engine locate/run + proof of running
    "_lib_registry.py",    # #3611: does an image ref resolve, asked of its registry's v2 API
    "_lib_label.py",       # #3276: safe_label, stdlib only (_lib_io re-exports it)
    "_lib_paths.py",       # #3276: the one judgement of a caller-given path, stdlib only
    "_lib_input.py",       # #3446: what a caller-given value selects + the one listing, stdlib only
    "_lib_yaml_strict.py",  # #4064: the one strict YAML loader, PyYAML only (_lib_io re-exports it)
    "_lib_prompt.py",      # #3822: the one read of an interactive answer (unreadable stdin is rc 2)
    "_lib_checks.py",      # the checklist tools' exit rule and rendering (byo/federation/shadow/grafana/operator)
    "_lib_policy_rules.py",  # Policy-as-Code rules as written (model, loader, refusals); policy_engine and _lib_key_verdict
    "_lib_i18n.py",        # the CLI language (detect_cli_lang) and the bilingual text lookups; a leaf
    "_lib_shadow_report.py",  # #3662: the one definition of validation-report.csv, stdlib only
    "_lib_godispatch.py",  # v2.8.0 PR-2: shared dispatcher for guard / parser
    "_lib_compat.py",      # v2.8.0 PR #432: cross-platform compat helpers (try_utf8_stdout)
    "_lib_exitcodes.py",   # #452 Track A: canonical 0/1/2 exit-code contract (SSOT)
    "_lib_site_pages.py",  # the site pages outside docs/: the mkdocs bridge's list (#4251)
    "_lib_confd.py",       # #1911: single answer to "what is in a conf.d/" (recursive read + flat-reader guard)
    "_lib_makefile.py",   # #5021: the one reader of the Makefile (the files make reads, their text, make's rule database)
    "_lib_toolchain.py",  # #5052: reads toolchain/<tool>.env, the one pin of each tool binary
    "_lib_toolcount.py",   # #1511: single answer to "what counts as a Python tool" (tool-map writer + its coverage lint)
    "_lib_tenant_uniqueness.py",  # #1794: one answer to "does this artifact declare a tenant twice" (two producers)
    "_lib_tenant_values.py",  # #2115/#2564: per-tenant values from Go (runs da-guard served-values / effective)
    "_lib_key_verdict.py",  # #3016 (ADR-205): the shared verdict on keys no reader reads
    "_lib_redact.py",  # #1516: receiver credential fields (mirror of tenant-api credmask) and how reports print them
    "_lib_parse_tree.py",  # #1516: runs `da-guard parse-tree` and reads its document (ADR-203 §2)
    "_lib_tenant_state.py",  # #2883 / ADR-203 §12: reads `tenant-api state show`'s JSON (groups, views, federation subsets)
    "_lib_parse_cache.py",  # #2901: the generator's conf.d parse entry point + content-addressed cache (ADR-203 §3)
    "_lib_write_check.py",  # #3206: a writer's fail-closed check of the tree it writes into
    "_lib_confedit.py",  # #3206: a tool's change of an existing conf.d file, sent to `da-guard write` (ADR-203 §2)
    "_lib_consumer_read.py",  # #3206: a manifest / Alertmanager config read the consumer's way (da-crdecode / da-read, ADR-203 §12)
    "_lib_tool_fault.py",  # #3862: the record of da-guard / da-read / da-crdecode not running (the service's 503 tool_fault)
    "_lib_delegated_metrics.py",  # metric families the packs leave to kube-prometheus (#5089)
    "_lib_metric_sources.py",  # #1595 D1b: metric family → source table; operator-generate's portability derivation
    "_lib_tenant_read.py",  # ADR-402: how a rule pack reads the tenant of an exporter's series (the writer and every checker of it)
    "_lib_exporter_presence.py",  # #3771, #4097: exporter kind → presence metric (read from the registry); the inline presence exprs of 3 alerts
    "_lib_partition_owner.py",  # #4391: the partition-owner join of the Oracle / DB2 tablespace records and its alerts (ADR-110)
    "_lib_doc_yaml_inventory.py",  # #3416: the one inventory of the docs' ```yaml examples (drift / unit-sanity lints, Go loader test)
    "_lib_pack_catalog.py",  # #4989: rule-packs/pack-catalog.yaml read and checked (each pack's label / category / required)
    "_lib_portal_bundle.py",  # #4402: the portal files the production bundle ships (esbuild metafile inputs; both codename lints)
    "_lib_portal_pages.py",  # #4984: which host page loads which tools/portal/src/pages script (the lints that read page JS)
    "metric_labels.json",  # #4387: generated beside _lib_metric_sources.py (same-dir lookup; the image ships tools flat)
    "validate_all.py",
    "__init__.py",       # in case it's ever added
}

# Directories that should never be tracked in git
BANNED_TRACKED_DIRS = [
    "tests/_test_output",
    "tests/_test_multidb_output",
]

# The pre-commit config whose hooks rule (b) reads, repo-relative.
PRECOMMIT_CONFIG = ".pre-commit-config.yaml"

# A `check_*` program named by its path under scripts/ in a hook's entry or
# args. A `files:` regex spells the dot `\.`, so it does not match: only a
# path a hook runs does.
_HOOK_CHECK_PATH = re.compile(r"(?<![\w.-])(?:\./)?(scripts/(?:[\w.-]+/)*check[_-][\w-]+\.(?:py|sh))\b")
LINT_DIR = "scripts/tools/lint/"


def strip_yaml_comment(line: str) -> str:
    """``line`` without its YAML comment: a ``#`` that opens the line or
    follows whitespace, outside a quoted scalar (``'…'`` with ``''`` for a
    quote, ``"…"`` with backslash escapes). PURE."""
    quote, i = "", 0
    while i < len(line):
        ch = line[i]
        if quote == '"' and ch == "\\":
            i += 2
            continue
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i]
        i += 1
    return line

# ── Helpers ─────────────────────────────────────────────────────────

def _git_tracked(project_root: Path) -> list[str]:
    """Return list of git-tracked file paths (relative to project root)."""
    import subprocess
    result = subprocess.run(
        ["git", "ls-files"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=project_root,
        timeout=30,
    )
    if result.returncode != 0:
        return []
    return [line for line in result.stdout.splitlines() if line]


def check_tools_root(project_root: Path, tracked: list[str]) -> list[str]:
    """Ensure scripts/tools/ root has no stray files."""
    violations = []
    prefix = "scripts/tools/"
    for f in tracked:
        if not f.startswith(prefix):
            continue
        rest = f[len(prefix):]
        # Files in subdirs are fine
        if "/" in rest:
            continue
        basename = os.path.basename(rest)
        if basename not in ALLOWED_TOOLS_ROOT:
            # ⛔ #1511: naming only the "move it" outlet steers shared
            # libraries into ops/dx/lint, where they are skipped by the
            # tool scan AND missed by generate_tool_map's shared-library
            # footer (root-only glob) — i.e. invisible in tool-map.md.
            # ⚠️ Naming both outlets does not make the check able to tell
            # them apart: a genuine TOOL parked here and allowlisted is
            # cheaper than moving it. The message says which answer belongs
            # to which case; nothing verifies the author picked the true one.
            violations.append(
                f"  STRAY   {f}  (a tool → move to ops/, dx/, or lint/; "
                f"a shared library → add it to ALLOWED_TOOLS_ROOT here)"
            )
    return violations


def check_test_placement(project_root: Path, tracked: list[str]) -> list[str]:
    """Ensure test_*.py files live under tests/."""
    violations = []
    for f in tracked:
        basename = os.path.basename(f)
        if not basename.startswith("test_") or not basename.endswith(".py"):
            continue
        if f.startswith("tests/"):
            continue
        violations.append(
            f"  MISPLACED  {f}  (move to tests/)"
        )
    return violations


def check_banned_dirs(project_root: Path, tracked: list[str]) -> list[str]:
    """Ensure test output directories are not tracked."""
    violations = []
    for d in BANNED_TRACKED_DIRS:
        prefix = d + "/"
        for f in tracked:
            if f.startswith(prefix) or f == d:
                violations.append(
                    f"  TRACKED  {f}  (add {d}/ to .gitignore)"
                )
    return violations


def check_ops_placement(project_root: Path, tracked: list[str]) -> list[str]:
    """Rule (a): scripts/ops/ holds runners, never a shared Python library."""
    violations = []
    for f in tracked:
        if not f.startswith("scripts/ops/"):
            continue
        basename = os.path.basename(f)
        if basename.startswith("_lib_") and basename.endswith(".py"):
            violations.append(
                f"  MISPLACED  {f}  (a shared library → scripts/tools/ root, "
                f"listed in ALLOWED_TOOLS_ROOT here)"
            )
    return violations


def check_lint_hooks_run_lints(project_root: Path, tracked: list[str]) -> list[str]:
    """Rule (b): a pre-commit hook that runs a `check_*` runs it from lint/."""
    config = project_root / PRECOMMIT_CONFIG
    try:
        text = config.read_text(encoding="utf-8")
    except OSError as exc:
        # Fail closed: an unread config would read as "no hook breaks it".
        return [f"  UNREADABLE  {PRECOMMIT_CONFIG}  ({exc.__class__.__name__}: {exc})"]
    violations = []
    for lineno, line in enumerate(text.splitlines(), 1):
        # A YAML comment starts at a `#` that opens the line or follows
        # whitespace; a path named only there (`# was scripts/ops/check_d.py`)
        # is history, not what the hook runs.
        line = strip_yaml_comment(line)
        for match in _HOOK_CHECK_PATH.finditer(line):
            path = match.group(1)
            if path.startswith(LINT_DIR) and "/../" not in path:
                continue
            violations.append(
                f"  NOT-A-LINT-HOME  {PRECOMMIT_CONFIG}:{lineno}  runs {path}  "
                f"(a check pre-commit gates a commit with is a lint → move it "
                f"to {LINT_DIR})"
            )
    return violations


def check_bench_placement(project_root: Path, tracked: list[str]) -> list[str]:
    """Rule (c): scripts/tools/ops/ holds the da-tools CLIs, no benchmark."""
    prefix = "scripts/tools/ops/"
    return [
        f"  MISPLACED  {f}  (a benchmark is not a da-tools CLI → scripts/bench/ "
        f"for the Go micro-benchmarks, else see \"Where a script lives\" in "
        f"scripts/tools/lint/check_structure.py)"
        for f in tracked
        if f.startswith(prefix)
        and any(part.startswith(("bench_", "bench-")) for part in f[len(prefix):].split("/"))
    ]


# ── Main ────────────────────────────────────────────────────────────

def main() -> int:
    """CLI entry point: Project structure enforcement."""
    from _lib_exitcodes import ToolArgumentParser  # noqa: PLC0415  (#4056)
    parser = ToolArgumentParser(
        description="Validate project directory structure",
    )
    parser.add_argument(
        "--ci", action="store_true",
        help="Exit with code 1 on violations (for CI/pre-commit)",
    )
    args = parser.parse_args()

    project_root = Path(__file__).resolve().parent.parent.parent.parent
    tracked = _git_tracked(project_root)

    all_violations: list[str] = []
    checks = [
        ("scripts/tools/ root cleanliness", check_tools_root),
        ("Test file placement", check_test_placement),
        ("Banned tracked directories", check_banned_dirs),
        ("scripts/ops placement", check_ops_placement),
        ("pre-commit check_* hooks run lints", check_lint_hooks_run_lints),
        ("Benchmark placement", check_bench_placement),
    ]

    for label, check_fn in checks:
        violations = check_fn(project_root, tracked)
        if violations:
            all_violations.append(f"\n▸ {label}:")
            all_violations.extend(violations)

    if not all_violations:
        print("✓ Project structure OK")
        return 0

    print("✗ Structure violations found:")
    for line in all_violations:
        print(line)

    if args.ci:
        return 1
    return 0


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
