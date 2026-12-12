"""entrypoint.py's private copies of _lib_* helpers must not drift (AST-equal).

components/da-tools/app/entrypoint.py imports nothing from ``_lib_*``: a raw
local-dev run (`python3 components/da-tools/app/entrypoint.py`) has only its
own directory on sys.path, so it carries copies of the few helpers it needs.
A copy is a second source, so each one is compared here with its canonical
original — as code, not as behaviour on a handful of inputs.

The comparison is of the AST after a small, fixed normalisation that removes
only what the zero-import rule forces to differ:

  * the docstring, the function's name and its type annotations
    (``x: str = …`` becomes ``x = …``);
  * function-level ``import`` of a standard-library module (the canonical may
    import ``os`` at module level, the copy in the function, or the reverse);
  * a name bound by a module-level constant of its own module is replaced by
    that constant's value (``_CRASH_MESSAGE_MAX`` → ``500``), and an f-string
    part that becomes a literal is merged into its neighbours (so
    ``f"{PREFIX}{x}"`` with ``PREFIX = "ERROR: ("`` equals ``f"ERROR: ({x}"``).

Anything else — a changed literal, comparison, branch, call or local name —
is a difference. The canonical is found by name among ``scripts/tools/_lib_*.py``
(exactly one top-level definition), so moving it between libraries does not
break the pin; deleting or duplicating it does.
"""
from __future__ import annotations

import ast
import copy
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ENTRYPOINT = REPO_ROOT / "components" / "da-tools" / "app" / "entrypoint.py"
LIBS = REPO_ROOT / "scripts" / "tools"

#: (function in entrypoint.py, function of that name in a scripts/tools/_lib_*.py)
PAIRS = (
    ("sanitize_std_fds", "sanitize_std_fds"),
    ("_crash_message", "crash_message"),
    ("_crash_exit_code_from_env", "crash_exit_code_from_env"),
    ("_to_null", "_to_null"),
    ("detect_cli_lang", "detect_cli_lang"),
)
#: (constant in entrypoint.py, constant of that name in a scripts/tools/_lib_*.py)
CONSTANTS = (
    ("EXIT_CALLER_ERROR", "EXIT_CALLER_ERROR"),
    ("_CRASH_MESSAGE_MAX", "_CRASH_MESSAGE_MAX"),
    ("TEST_CRASH_EXIT_CODE_ENV", "TEST_CRASH_EXIT_CODE_ENV"),
)


# ── the normalisation ──────────────────────────────────────────────────────

def module_constants(tree: ast.Module) -> "dict[str, object]":
    """Module-level ``NAME = <literal>`` (or annotated) bindings, assigned once."""
    seen: "dict[str, list]" = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        else:
            continue
        if isinstance(target, ast.Name):
            seen.setdefault(target.id, []).append(value)
    out = {}
    for name, values in seen.items():
        if len(values) != 1:
            continue
        try:
            out[name] = ast.literal_eval(values[0])
        except ValueError:
            continue
    return out


class _Normalise(ast.NodeTransformer):

    def __init__(self, constants: "dict[str, object]"):
        self.constants = constants

    def visit_FunctionDef(self, node):
        node = copy.deepcopy(node)
        node.name = "_"
        node.returns = None
        node.decorator_list = []
        for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs,
                    node.args.vararg, node.args.kwarg):
            if arg is not None:
                arg.annotation = None
        body = node.body
        if (body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            body = body[1:]
        body = [stmt for stmt in body if not _is_stdlib_import(stmt)]
        node.body = [self.visit(stmt) for stmt in body] or [ast.Pass()]
        return node

    def visit_AnnAssign(self, node):
        if node.value is None:
            return None
        return ast.copy_location(
            ast.Assign(targets=[self.visit(node.target)], value=self.visit(node.value)),
            node)

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load) and node.id in self.constants:
            return ast.copy_location(ast.Constant(self.constants[node.id]), node)
        return node

    def visit_JoinedStr(self, node):
        parts = []
        for part in node.values:
            part = self.visit(part)
            if (isinstance(part, ast.FormattedValue) and part.conversion == -1
                    and part.format_spec is None
                    and isinstance(part.value, ast.Constant)
                    and isinstance(part.value.value, str)):
                part = ast.Constant(part.value.value)
            if (parts and isinstance(part, ast.Constant)
                    and isinstance(parts[-1], ast.Constant)):
                parts[-1] = ast.Constant(parts[-1].value + part.value)
            else:
                parts.append(part)
        return ast.JoinedStr(values=parts)


def _is_stdlib_import(stmt: ast.stmt) -> bool:
    if isinstance(stmt, ast.Import):
        return all(a.name.split(".")[0] in sys.stdlib_module_names for a in stmt.names)
    if isinstance(stmt, ast.ImportFrom):
        return (stmt.level == 0 and stmt.module is not None
                and stmt.module.split(".")[0] in sys.stdlib_module_names)
    return False


def normalised(func: ast.FunctionDef, constants: "dict[str, object]") -> str:
    return ast.dump(_Normalise(constants).visit(func), annotate_fields=False,
                    include_attributes=False)


# ── finding the two sides ──────────────────────────────────────────────────

def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))


def _top_level(tree: ast.Module, name: str, kind=ast.FunctionDef):
    found = [n for n in tree.body if isinstance(n, kind) and n.name == name]
    return found[0] if len(found) == 1 else None


def _lib_trees() -> "dict[Path, ast.Module]":
    return {p: _parse(p) for p in sorted(LIBS.glob("_lib_*.py"))}


def canonical(name: str) -> "tuple[Path, ast.FunctionDef, ast.Module]":
    hits = [(p, f, t) for p, t in _lib_trees().items()
            if (f := _top_level(t, name)) is not None]
    assert len(hits) == 1, (
        f"the canonical {name}() must be defined in exactly one "
        f"scripts/tools/_lib_*.py; found {[str(p.relative_to(REPO_ROOT)) for p, _, _ in hits]}")
    return hits[0]


def canonical_constant(name: str) -> "tuple[Path, object]":
    hits = [(p, c[name]) for p, t in _lib_trees().items()
            if name in (c := module_constants(t))]
    assert len(hits) == 1, (
        f"the canonical {name} must be a literal in exactly one scripts/tools/_lib_*.py; "
        f"found {[str(p.relative_to(REPO_ROOT)) for p, _ in hits]}")
    return hits[0]


# ── the pins ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("mine,theirs", PAIRS, ids=[p[0] for p in PAIRS])
def test_each_copy_equals_its_canonical(mine, theirs):
    entry = _parse(ENTRYPOINT)
    copy_fn = _top_level(entry, mine)
    assert copy_fn is not None, f"entrypoint.py no longer defines {mine}()"
    path, canon_fn, canon_tree = canonical(theirs)
    assert normalised(copy_fn, module_constants(entry)) == \
        normalised(canon_fn, module_constants(canon_tree)), (
        f"entrypoint.py {mine}() has drifted from "
        f"{path.relative_to(REPO_ROOT)} {theirs}(). Copy the canonical body "
        f"over (entrypoint.py may not import _lib_*), or change both.")


@pytest.mark.parametrize("mine,theirs", CONSTANTS, ids=[c[0] for c in CONSTANTS])
def test_each_copied_constant_equals_its_canonical(mine, theirs):
    entry = module_constants(_parse(ENTRYPOINT))
    assert mine in entry, f"entrypoint.py no longer binds {mine} to a literal"
    path, value = canonical_constant(theirs)
    assert entry[mine] == value, (
        f"entrypoint.py {mine} = {entry[mine]!r}, "
        f"{path.relative_to(REPO_ROOT)} {theirs} = {value!r}")


def test_the_entrypoint_still_imports_no_lib():
    """The reason the copies exist; if it stops being true, delete them."""
    for node in ast.walk(_parse(ENTRYPOINT)):
        names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                 else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
        assert not any(n.split(".")[0].startswith("_lib_") for n in names), names


# ── the comparison itself catches drift (negative controls) ────────────────

_CANON = '''
import os
LIMIT: int = 500
PREFIX = "ERROR: ("

def crash_message(exc: BaseException) -> str:
    """Doc."""
    text = str(exc)
    if len(text) > LIMIT:
        text = text[:LIMIT] + "..."
    return f"{PREFIX}{type(exc).__name__}): {text}"

def code_from_env() -> "int | None":
    import os
    raw: str = os.environ.get("X", "")
    return int(raw) if 3 <= len(raw) <= 255 else None
'''

_COPY = '''
_LIMIT = 500

def _crash_message(exc):
    text = str(exc)
    if len(text) > _LIMIT:
        text = text[:_LIMIT] + "..."
    return f"ERROR: ({type(exc).__name__}): {text}"

def _code_from_env():
    raw = os.environ.get('X', '')
    return int(raw) if 3 <= len(raw) <= 255 else None
'''


def _pair(copy_src: str, name: str, canon_name: str) -> "tuple[str, str]":
    ct, kt = ast.parse(copy_src), ast.parse(_CANON)
    return (normalised(_top_level(ct, name), module_constants(ct)),
            normalised(_top_level(kt, canon_name), module_constants(kt)))


def test_what_the_zero_import_rule_forces_is_not_a_difference():
    a, b = _pair(_COPY, "_crash_message", "crash_message")
    assert a == b
    a, b = _pair(_COPY, "_code_from_env", "code_from_env")
    assert a == b


@pytest.mark.parametrize("old,new,name,canon", [
    ("text[:_LIMIT]", "text[:_LIMIT - 1]", "_crash_message", "crash_message"),
    ("_LIMIT = 500", "_LIMIT = 400", "_crash_message", "crash_message"),
    ('f"ERROR: (', 'f"ERROR (', "_crash_message", "crash_message"),
    ("text = str(exc)\n    if", "msg = str(exc)\n    text = msg\n    if",
     "_crash_message", "crash_message"),
    ("3 <= len(raw)", "2 <= len(raw)", "_code_from_env", "code_from_env"),
    ("'X', ''", "'Y', ''", "_code_from_env", "code_from_env"),
    ("    raw =", "    import yaml\n    raw =", "_code_from_env", "code_from_env"),
])
def test_a_drifted_copy_is_a_difference(old, new, name, canon):
    assert old in _COPY
    a, b = _pair(_COPY.replace(old, new), name, canon)
    assert a != b
