"""References to one side of the json module, per file — ONE counter, shared
by the two ledgers that ask "who reaches json's encoder / decoder by itself":
`JSON_CALLS` in test_single_json_encoder.py (#4206: `json.dump(s)`) and
`JSON_DECODE_CALLS` in test_json_decode_ledger.py (#4695: `json.load(s)`).

A side is `Side(attrs, submodule, names)`: the json attributes that are it
(`dumps`, `JSONEncoder`, the `encoder` submodule …), the submodules a
`from <submodule> import X` / `import <submodule> as S` reaches, and which
of their names are it (`None`: every one).

A reference, not a call: `json.dumps(x)`, `q = json.dumps`,
`map(json.dumps, ...)` and `class E(json.JSONEncoder)` count one each, as
does each use of a name imported from json for the side, and each use of
the json module that is not one of its other attributes (`getattr(json,
...)`, the module passed on) — the latter on both sides.

⚠️ It reads names, not values: json reached without importing it by name
(`importlib`, `__import__`, `sys.modules`) is not seen. Each use of a
submodule imported under its own name (`import json.decoder as D`) counts,
whatever attribute it reaches.

The checkout is read as git lists it (`tests/_tree.repo_files`): an
ignored scratch file under scripts/tools is no tool (#4695 review). A root
outside the checkout (a test's tmp_path) is walked as it is.
"""
from __future__ import annotations

import ast
import importlib
import inspect
import pathlib
import sys
from typing import NamedTuple, Optional

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from _tree import REPO_ROOT, repo_files  # noqa: E402
from _pysource import parse_py  # noqa: E402


class Side(NamedTuple):
    attrs: "tuple[str, ...]"
    submodule: "tuple[str, ...]"
    names: "Optional[frozenset[str]]" = None


ENCODE = Side(("dump", "dumps", "JSONEncoder", "encoder"), ("json.encoder",))
#: Imported by name, `JSONDecodeError` is no decoding; the decoder's and the
#: scanner's parsing names are. ⚠️ Reached through the submodule
#: (`json.decoder.JSONDecodeError`, `from json import decoder` …
#: `decoder.JSONDecodeError`) it counts: the submodule is the decoder.
DECODE = Side(("load", "loads", "JSONDecoder", "decoder", "scanner"),
              ("json.decoder", "json.scanner"),
              frozenset({"JSONDecoder", "JSONObject", "JSONArray", "scanstring",
                         "py_scanstring", "c_scanstring", "make_scanner",
                         "py_make_scanner", "c_make_scanner"}))


class Ref(NamedTuple):
    path: str   # relative to the root, posix
    scope: str  # qualname of the innermost def / class, or "<module>"
    lineno: int


def _star(node: ast.ImportFrom) -> "list[ast.alias]":
    """*node*'s names, with `*` spelled out as Python binds it: the module's
    `__all__`, else its public names — read from the module itself, so
    `from json import *` binds `dumps` here exactly when it does at run time."""
    if [a.name for a in node.names] != ["*"]:
        return node.names
    mod = importlib.import_module(node.module)
    public = getattr(mod, "__all__", None)
    if public is None:  # json.encoder: its functions and classes, not `re` or constants
        public = [n for n, v in vars(mod).items() if not n.startswith("_")
                  and callable(v) and not inspect.ismodule(v)]
    return [ast.alias(name=n) for n in public]


def _scope(node: ast.AST, parent: "dict[ast.AST, ast.AST]") -> str:
    names = []
    while node in parent:
        node = parent[node]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.append(node.name)
    return ".".join(reversed(names)) or "<module>"


def _py_files(root: pathlib.Path) -> "list[pathlib.Path]":
    """The `.py` files under *root*: git's listing inside the checkout."""
    if not root.is_relative_to(REPO_ROOT):
        return list(root.rglob("*.py"))
    return [p for p in repo_files(".py") if p.is_relative_to(root)]


def json_refs(root: pathlib.Path, side: Side, *, skip: str = "") -> "list[Ref]":
    """Every reference to *side* under *root* (not the file *skip*)."""
    out: "list[Ref]" = []
    root = root.resolve()
    for path in sorted(_py_files(root)):
        rel = path.relative_to(root).as_posix()
        if rel == skip:
            continue
        tree = parse_py(path)
        mods, names = set(), set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    if a.name == "json" or (a.name.startswith("json.") and not a.asname):
                        mods.add(a.asname or "json")
                    elif a.name.startswith(side.submodule):
                        names.add(a.asname)
            elif isinstance(n, ast.ImportFrom) and n.module == "json":
                names.update(a.asname or a.name for a in _star(n) if a.name in side.attrs)
            elif isinstance(n, ast.ImportFrom) and (n.module or "").startswith(side.submodule):
                names.update(a.asname or a.name for a in _star(n)
                             if side.names is None or a.name in side.names)
        parent = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
        for n in ast.walk(tree):
            if not isinstance(n, ast.Name) or not isinstance(n.ctx, ast.Load):
                continue
            hit = n.id in names
            if not hit and n.id in mods:
                up = parent.get(n)
                hit = not (isinstance(up, ast.Attribute) and up.value is n) or up.attr in side.attrs
            if hit:
                out.append(Ref(rel, _scope(n, parent), n.lineno))
    return out


def json_counts(root: pathlib.Path, side: Side, *, skip: str = "") -> "dict[str, int]":
    """References to *side* per file under *root* (not *skip*)."""
    counts: "dict[str, int]" = {}
    for r in json_refs(root, side, skip=skip):
        counts[r.path] = counts.get(r.path, 0) + 1
    return counts
