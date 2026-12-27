#!/usr/bin/env python3
"""Generate cicd-workflow.json, the portal wizard's workflow, from `da-tools init` (#5209).

The portal's CI/CD setup wizard shows the file ``da-tools init --ci github``
writes. The browser bundle cannot run the CLI, so this script renders each
deploy method with the CLI's own generator and commits the result as JSON for
``cicd-setup-wizard/utils/generators.js`` to import. Every version the wizard
shows (GitHub Actions, helm, the threshold-exporter chart, the da-tools image)
is therefore written once, in ``scripts/tools/ops/_init_pins.py`` and the
da-tools VERSION. Only the da-tools image depends on the customer's input: the
template carries IMAGE_PLACEHOLDER for it, and ``daToolsImage`` is the default.

The deploy methods' workflows are mostly the same lines, and the page that
imports this has a size budget, so a shared line is written once: ``lines``
holds strings, and where the methods differ an object with each method's lines.

Renovate and ``stamp_release.py`` rewrite the versions in the JSON as text, next to
the source line they move; ``--check`` is what proves the two still agree.

    python gen_cicd_workflow_json.py            # write the copy
    python gen_cicd_workflow_json.py --check    # exit 1 if the committed copy drifted

Exit codes: 0 wrote / in-sync · 1 drift (--check) · 2 caller error (no readable
da-tools VERSION, or a target that cannot be read or written).
"""
from __future__ import annotations

import difflib
import json
import os
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
# scripts/tools (shared libs) and scripts/tools/ops (the init generator).
for _p in (os.path.dirname(_THIS_DIR), os.path.join(os.path.dirname(_THIS_DIR), "ops")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import _lib_compat  # noqa: E402,F401  (import-time side effect; see _lib_compat)
from _lib_compat import require_project_root  # noqa: E402  (#2852)
from _lib_output import (  # noqa: E402
    OutputWriteError, is_special_file, write_repo_artifacts)
import _init_ci_github  # noqa: E402
import _init_pins  # noqa: E402

OUT_REL = "tools/portal/src/interactive/tools/_common/data/cicd-workflow.json"
IMAGE_PLACEHOLDER = "@@DA_TOOLS_IMAGE@@"

_HEADER = (
    "GENERATED from `da-tools init --ci github` (scripts/tools/ops/_init_ci_github.py, "
    "_init_pins.py) by gen_cicd_workflow_json.py — DO NOT EDIT. Run `make cicd-workflow-json`."
)


def _repo_root() -> Path:
    """This tree's root, never an enclosing project's (#2852)."""
    return require_project_root(_THIS_DIR)


def fold(variants: dict[str, list[str]]) -> list:
    """Two deploy methods' lines as one list: a shared line is a string, a run
    where they differ is ``{method: its lines}``. ``unfold`` is the inverse."""
    if len(variants) != 2:
        raise ValueError(f"fold() compares two deploy methods, got {sorted(variants)}")
    (name_a, a), (name_b, b) = variants.items()
    out: list = []
    for tag, a0, a1, b0, b1 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        out += a[a0:a1] if tag == "equal" else [{name_a: a[a0:a1], name_b: b[b0:b1]}]
    return out


def unfold(lines: list, deploy: str) -> list[str]:
    """One deploy method's lines, as ``generators.js`` reads them."""
    return [ln for part in lines for ln in ([part] if isinstance(part, str) else part[deploy])]


def render() -> str:
    """The JSON text: one array element per workflow line, so that an edit to
    the template reads as a line diff.

    Raises ValueError when the da-tools VERSION is not readable: the CLI has no
    default image then, and neither may the wizard.
    """
    if not _init_pins.DA_TOOLS_IMAGE:
        raise ValueError("no readable da-tools VERSION, so there is no default image to write")
    workflows = {
        # The deploy methods the CLI has an apply stage for.
        # One trailing newline, as `_init_generate._write_file` leaves it.
        deploy: [*_init_ci_github._gen_github_actions(
            "monitoring", IMAGE_PLACEHOLDER, deploy).rstrip("\n").split("\n"), ""]
        for deploy in sorted(_init_pins._GITLAB_APPLY_IMAGES)
    }
    doc = {
        "_generated": _HEADER,
        "daToolsImage": _init_pins.DA_TOOLS_IMAGE,
        "deployMethods": list(workflows),
        "lines": fold(workflows),
    }
    return json.dumps(doc, indent=1, ensure_ascii=False) + "\n"


def main() -> int:
    from _lib_exitcodes import ToolArgumentParser  # noqa: PLC0415  (#4056)
    parser = ToolArgumentParser(
        description="Generate the portal's cicd-workflow.json from `da-tools init --ci github`")
    parser.add_argument("--check", action="store_true",
                        help="verify the committed json copy matches the CLI; exit 1 on drift")
    args = parser.parse_args()

    path = _repo_root() / OUT_REL
    try:
        generated = render()
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    try:
        if args.check:
            if is_special_file(path):
                raise OutputWriteError(path, OSError(None, "not a regular file"), action="read")
            # Bytes, not read_text(): that would normalize a CRLF copy away.
            if not path.exists() or path.read_bytes() != generated.encode("utf-8"):
                print(f"DRIFT: {OUT_REL} is not what `da-tools init --ci github` renders; "
                      "run `make cicd-workflow-json`", file=sys.stderr)
                return 1
            print(f"OK: {OUT_REL} matches `da-tools init --ci github`.")
            return 0
        write_repo_artifacts([(path, generated)], make_dirs=True)
    except OutputWriteError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"WROTE: {OUT_REL}")
    return 0


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
