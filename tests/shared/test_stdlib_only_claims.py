"""A shipped module that says it is standard library only, is.

"Stdlib only" / "standard library only" in a shipped module's docstring is a
promise to the tools that import it without PyYAML or jsonschema (pr-preflight,
the no-PyYAML run of rule-pack-split, the entrypoint's escape hatch). This
holds each such module to it: what it imports at import time — module level,
class bodies, ``try`` / ``if`` blocks, NOT function bodies (a lazy import is
the documented way to reach PyYAML only on the path that needs it) — and the
same for every ``scripts/tools`` module that pulls in, is the standard
library or another module of the shipped set.

The modules are found by their docstrings, so a new claim is tested the day
it is written; CLAIMED_ELSEWHERE adds the modules another file vouches for.
"""
from __future__ import annotations

import ast
import os
import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "tools" / "lint"))
from _shipped_set import compute_tree  # noqa: E402

ENTRYPOINT = "components/da-tools/app/entrypoint.py"
#: The claim as a module makes it of itself: a sentence that starts with it
#: ("Stdlib only.", "Standard library only, so …", "Standard library and
#: `_lib_x` …"). "`_lib_input` is standard library only" in another module's
#: docstring is about _lib_input, and does not match.
CLAIM_RE = re.compile(r"(?im)(?:^|[.!?]\s+)(?:stdlib|standard[- ]library)(?:[- ]only\b| and )")

#: Modules whose claim is written in another file: module → where.
CLAIMED_ELSEWHERE = {
    "_lib_exitcodes": "scripts/tools/_lib_io.py (the require-yaml decorator's docstring)",
    "_lib_validation": "scripts/tools/ops/generate_rule_pack_split.py (its import comment)",
}

_SHIPPED = {os.path.basename(p)[:-3]: p for p in compute_tree(REPO_ROOT).python}


def _eager_imports(path: str) -> "set[str]":
    """Top-level names *path* imports when it is imported."""
    tree = ast.parse((REPO_ROOT / path).read_text(encoding="utf-8"))
    out: set[str] = set()

    def walk(nodes):
        for n in nodes:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            if isinstance(n, ast.Import):
                out.update(a.name.split(".")[0] for a in n.names)
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                out.add(n.module.split(".")[0])
            walk(ast.iter_child_nodes(n))

    walk(tree.body)
    return out


def _not_stdlib(module: str) -> "list[str]":
    """``importer: name`` for every non-stdlib import in *module*'s closure."""
    bad: list[str] = []
    seen: set[str] = set()
    stack = [module]
    while stack:
        m = stack.pop()
        if m in seen:
            continue
        seen.add(m)
        for name in sorted(_eager_imports(_SHIPPED[m])):
            if name in _SHIPPED:
                stack.append(name)
            elif name not in sys.stdlib_module_names and name != "__future__":
                bad.append(f"{m}: {name}")
    return bad


def _claimed_in_docstring() -> "list[str]":
    out = []
    for name, path in sorted(_SHIPPED.items()):
        doc = ast.get_docstring(ast.parse((REPO_ROOT / path).read_text(encoding="utf-8")))
        if doc and CLAIM_RE.search(doc):
            out.append(name)
    return out


CLAIMED = sorted(set(_claimed_in_docstring()) | set(CLAIMED_ELSEWHERE))


def test_claims_are_found():
    """The detection is not vacuous: the modules known to claim it are found."""
    assert {"_lib_i18n", "_lib_label", "_lib_paths", "_lib_tool_fault", "_lib_input",
            "_lib_shadow_report"} <= set(CLAIMED)
    assert "_lib_yaml_strict" not in CLAIMED  # it names _lib_input's claim, not its own
    assert set(CLAIMED_ELSEWHERE) <= set(_SHIPPED)


@pytest.mark.parametrize("module", CLAIMED)
def test_a_stdlib_only_module_imports_only_the_standard_library(module):
    assert _not_stdlib(module) == [], (
        f"{module} says it is standard library only; drop the import, make it lazy "
        f"(inside the function that needs it), or drop the claim")


def test_the_entrypoint_imports_only_the_standard_library():
    """entrypoint.py is zero-import from scripts/tools (a raw local run has
    only its own directory on sys.path) and stdlib-only."""
    names = _eager_imports(ENTRYPOINT)
    assert names <= set(sys.stdlib_module_names) | {"__future__"}, sorted(names)
