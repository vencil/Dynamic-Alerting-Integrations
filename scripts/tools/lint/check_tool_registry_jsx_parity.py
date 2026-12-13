#!/usr/bin/env python3
"""check_tool_registry_jsx_parity.py — every tool-registry.yaml entry must have a backing .jsx file (and vice versa).

Why this exists
---------------
docs/assets/tool-registry.yaml is the SSOT for the portal tools
(Hub cards, search, journey-phase routing all key off it). When a JSX file gets renamed / deleted but the
registry isn't updated, or when a new JSX file lands in
tools/portal/src/interactive/tools/ but never gets a registry entry, the Hub
silently drops the tool from the catalog.

This lint catches both directions:

  1. **Registry-orphan**: registry entry whose `file:` (relative to the
     repo root) doesn't resolve on disk, or lies outside tools/portal/src/.
     The portal build bundles each tool from its `file:` and refuses such
     an entry, so every consumer's build fails.

  2. **JSX-orphan**: a `.jsx` file under tools/portal/src/interactive/tools/ that
     isn't referenced by any registry entry. Either it should be
     registered (forgotten step) or it's an internal helper that
     should sit under a known opt-out path.

Internal opt-out paths (not flagged as JSX-orphans)
---------------------------------------------------
  - `_common/`           — PR-portal-1 shared library
  - `tenant-manager/`    — PR-2d (#153) sub-component subdirectory
  - `operator-setup-wizard/` — PR-portal-4 sub-component subdirectory
  - `health-dashboard/`  — sub-component subdirectory (mirrors
    tenant-manager/; the tool entry is top-level health-dashboard.jsx)
  - top-level files matching `portal-shared.jsx` / `*Tab.jsx` —
    consumed via window.__portalShared by the Self-Service Portal
    tabs, not directly via the Hub

Anything else under tools/portal/src/interactive/tools/ is expected to have a
registry entry.

Usage
-----
  python3 scripts/tools/lint/check_tool_registry_jsx_parity.py

Exit codes:
  0 = all entries resolve + no JSX orphans
  1 = at least one parity violation
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_yaml_strict import strict_safe_load  # noqa: E402  (#4111: duplicate keys refused)
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)

REPO_ROOT = Path(__file__).resolve().parents[3]
REGISTRY = REPO_ROOT / "docs" / "assets" / "tool-registry.yaml"
# The portal source tree; the registry's `file:` paths point into it.
JSX_ROOT = REPO_ROOT / "tools" / "portal" / "src"

# Paths under <JSX_ROOT>/interactive/tools/ that are NOT user-facing tools
# and therefore should NOT have a registry entry.
INTERNAL_DIR_PREFIXES = (
    "_common/",
    "tenant-manager/",
    "operator-setup-wizard/",
    "health-dashboard/",
)
INTERNAL_FILE_PATTERNS = {
    "portal-shared.jsx",
}
INTERNAL_FILE_SUFFIXES = (
    "Tab.jsx",
)


def load_registry() -> list[dict]:
    with REGISTRY.open(encoding="utf-8") as f:
        data = strict_safe_load(f)
    return data.get("tools", [])


def is_internal_jsx(rel_path: str) -> bool:
    """Files that intentionally have no registry entry."""
    parts = rel_path.replace("\\", "/")
    if not parts.startswith("interactive/tools/"):
        # wizard.jsx etc. — registry references via getting-started/...
        return False
    inner = parts[len("interactive/tools/"):]
    if any(inner.startswith(p) for p in INTERNAL_DIR_PREFIXES):
        return True
    if inner in INTERNAL_FILE_PATTERNS:
        return True
    if any(inner.endswith(s) for s in INTERNAL_FILE_SUFFIXES):
        return True
    return False


def main() -> int:
    # argparse with no flags — its purpose here is to enforce the
    # repo-wide CLI contract (test_help_exits_zero /
    # test_invalid_args_exits_nonzero in
    # tests/shared/test_tool_exit_codes.py): `--help` exits 0; unknown
    # flags exit 2 (argparse default behaviour).
    parser = ToolArgumentParser(
        description=(
            "Validate that every tool-registry.yaml entry has a backing "
            ".jsx file (and vice versa, except internal opt-out paths)."
        ),
    )
    parser.parse_args()

    if not REGISTRY.exists():
        print(f"ERROR: {REGISTRY} not found", file=sys.stderr)
        return EXIT_CALLER_ERROR

    tools = load_registry()
    issues: list[str] = []

    # Direction 1: every registry `file:` resolves to an actual JSX
    registered_paths: set[str] = set()
    for entry in tools:
        key = entry.get("key", "<no-key>")
        rel = entry.get("file")
        if not rel:
            issues.append(f"registry entry '{key}' has no `file:` field")
            continue
        registered_paths.add(rel.replace("\\", "/"))
        full = (REPO_ROOT / rel).resolve()
        if not full.is_relative_to(JSX_ROOT.resolve()):
            issues.append(
                f"registry-orphan: '{key}' file: '{rel}' is not under "
                f"tools/portal/src/ (paths are relative to the repo root)"
            )
        elif not full.is_file():
            issues.append(
                f"registry-orphan: '{key}' file: '{rel}' does not exist on disk"
            )

    # Direction 2: every .jsx under tools/portal/src/interactive/tools/
    # appears in the registry, except internal opt-outs.
    tools_dir = JSX_ROOT / "interactive" / "tools"
    if tools_dir.exists():
        for jsx in tools_dir.rglob("*.jsx"):
            rel = jsx.relative_to(REPO_ROOT).as_posix()
            if is_internal_jsx(jsx.relative_to(JSX_ROOT).as_posix()):
                continue
            if rel not in registered_paths:
                issues.append(
                    f"jsx-orphan: '{rel}' is not referenced by any "
                    f"tool-registry.yaml `file:` entry"
                )

    if not issues:
        print(
            f"OK: tool-registry.yaml has {len(tools)} entries; "
            f"all resolve and no JSX orphans."
        )
        return EXIT_OK

    print(f"FAIL: {len(issues)} parity violation(s):")
    for issue in issues:
        print(f"  - {issue}")
    print(
        "\nFix: point the entry's `file:` at its tool under tools/portal/src/ "
        "(relative to the repo root); for a JSX orphan, either add a registry "
        "entry under docs/assets/tool-registry.yaml OR move the file under one "
        "of the internal opt-out paths (_common/, tenant-manager/, "
        "operator-setup-wizard/, health-dashboard/, *Tab.jsx, portal-shared.jsx)."
    )
    return EXIT_VIOLATION


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
