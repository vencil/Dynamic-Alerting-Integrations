#!/usr/bin/env python3
"""check_dev_bypass_manifest.py — ADR-303 Layer 4 (deploy-time guard).

Forbids the tenant-api dev-auth-bypass switch (``TA_DEV_BYPASS_AUTH`` /
``--dev-bypass-auth``) from EVER appearing in a deploy manifest. The switch is
a LOCAL-DEV-ONLY identity bypass (it injects a dev identity when no oauth2-proxy
header is present); if it reaches a deployment it disables the identity
requirement.

This is the deploy-time complement to the runtime poison pill (the binary
panics if ``--dev-bypass-auth`` is set inside a Kubernetes cluster). SAST
catches it earlier — in the PR that would introduce it — and also covers
NON-k8s manifests the runtime k8s-detection cannot see.

HARD block: there is no bypass tag. The switch must never be committed to a
manifest. (A README, or a line starting with ``#``, may *mention* it.)

Scope:   every file under helm/ and k8s/ except README.md. A chart renders more than
         its .yaml files: a named template lives in a .tpl, and .Files.Get reads
         any extension.
Forbid:  TA_DEV_BYPASS_AUTH | --dev-bypass-auth | dev-bypass-auth: (case-insensitive)

Usage:   python3 scripts/tools/lint/check_dev_bypass_manifest.py [--ci]
Exit:    0 clean | 1 findings (with --ci) | 2 a file could not be read

Lint class: (b) negative pattern (docs/internal/lint-policy.md). #448 / ADR-303.
A Vibe wrapper — no kube-linter/trivy rule exists for a project-specific
forbidden env var name.
"""

import argparse
import os
import re
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)

REPO_ROOT = Path(__file__).resolve().parents[3]
SCAN_DIRS = ("helm", "k8s")
# tenant-api's local-dev escape hatch is TA_DEV_BYPASS_AUTH / --dev-bypass-auth.
# PREVIEW_DEV_BYPASS_AUTH is recipe-preview's old one: the service no longer reads
# it (#1040), but an image from before that does, so it stays forbidden too.
# None of them may appear in a deployable manifest (ADR-303 L4).
FORBIDDEN = re.compile(r"(?i)(TA_DEV_BYPASS_AUTH|PREVIEW_DEV_BYPASS_AUTH|dev-bypass-auth)")


def find_violations(root: Path | None = None) -> list[tuple[str, int, str]]:
    """Return (relpath, line_no, line) for each forbidden occurrence.

    ``root`` defaults to the repo root; tests pass a temp dir.
    """
    base = root if root is not None else REPO_ROOT
    out: list[tuple[str, int, str]] = []
    for d in SCAN_DIRS:
        scan_root = base / d
        if not scan_root.is_dir():
            continue
        for p in sorted(scan_root.rglob("*")):
            if p.name == "README.md" or not p.is_file():
                continue
            # A byte that is not UTF-8 must not hide the rest of the file; an
            # unreadable file is an error, not a clean one.
            text = p.read_text(encoding="utf-8", errors="replace")
            for i, line in enumerate(text.splitlines(), 1):
                # A comment that merely mentions the switch (e.g. a "# never
                # set this here" warning) is allowed — only an actual setting
                # is a violation.
                if line.lstrip().startswith("#"):
                    continue
                if FORBIDDEN.search(line):
                    out.append((p.relative_to(base).as_posix(), i, line.strip()))
    return out


def main() -> int:
    ap = ToolArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--ci", action="store_true", help="exit 1 on findings")
    args = ap.parse_args()

    violations = find_violations()
    if not violations:
        print("OK no dev-auth-bypass switch in deploy manifests.")
        return EXIT_OK

    print(
        "❌ ADR-303 Layer 4: tenant-api dev-auth-bypass switch found in deploy "
        "manifest(s)."
    )
    print(
        "   TA_DEV_BYPASS_AUTH / --dev-bypass-auth is LOCAL-DEV-ONLY and must NEVER "
        "be deployed (it disables the oauth2-proxy identity requirement)."
    )
    for rel, ln, content in violations:
        print(f"  {rel}:{ln}: {content}")
    return EXIT_VIOLATION if args.ci else EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
