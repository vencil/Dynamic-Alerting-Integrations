"""No test or tool reads the root Makefile itself; it asks scripts/tools/_lib_makefile.py (#5021 PR-6a).

The Makefile is to be split into `make/*.mk` files that it `include`s. A
reader that opens `<root>/Makefile` would then see only what is left in that
one file and would stay green on the rules that moved: a guard over a part of
the rules reads as a guard over all of them. `_lib_makefile` gives the text of
every file make reads (and make's own rule database), so a reader that goes
through it needs no change when the file is split.

What counts as a direct read (per `.py` file under scripts/ and tests/, the
library and its own test excepted), by walking the file's syntax tree:

- a path to a file named `Makefile`: `<x> / "Makefile"`, `Path(…, "Makefile")`,
  `<x>.joinpath(…, "Makefile")`, `os.path.join(…, "Makefile")`, a string
  ending in `/Makefile` (also handed to one of those: `Path("sub/Makefile")`),
  and any of them through `str()` / `os.fspath()` / `Path()` /
  `os.path.abspath()` and the like. The library's own name for the file
  counts as the literal: `_lib_makefile.MAKEFILE` (under any alias of the
  module) and `from _lib_makefile import MAKEFILE`. So does ONE item of
  `_lib_makefile.sources()` (`sources(…)[0]` is the root file alone);
- a name that holds one — assigned it (`MAKEFILE = REPO / "Makefile"`), a loop
  variable over a literal that lists `"Makefile"` (`for rel in ("Makefile",
  …)`, also through a name bound to such a literal), a list it was appended
  to (or a dict keyed by it, or a class attribute of either), the result of a
  function of the same file that returns one, a parameter of a function or
  method of the same file that is handed one or is `parametrize`d over one;
- READ: `.read_text()` / `.read_bytes()` / `.open()` / `.readlines()` on such
  a path, or `open(…)` / `Path.read_text(…)` given one — except a read OF THE
  COMPARED NAME in the branch of an `if <name> == "Makefile"` (or `!=`) where
  the name is not "Makefile", or after an `if <name> == "Makefile": return …`
  (the shape of a reader that sends the Makefile to the library and reads its
  other files itself). A read there that names a Makefile of its own (a
  literal, the library's constant) is still a read.

Writing a Makefile (`(tmp_path / "Makefile").write_text(…)`, the fixtures of
tests that run a tool on a tree of their own) is not a read, and neither is
asking whether one exists (`.is_file()`, a project-root marker).

⚠️ Not seen (for review):

- a path handed to a function of another module, and a read through a
  subprocess (`cat`, `grep`, `git show`);
- a file name assembled at run time, also by string formatting:
  `"%s/Makefile" % root`, `"{}/Makefile".format(root)`, `root + "/Makefile"`
  (an f-string ending in `/Makefile` is seen);
- a pytest fixture that returns a path: the test that takes it gets it by
  parameter name, through pytest, not through a call of this file;
- a closure: a function nested in another sees the module's names, not the
  names of the function around it;
- an item of `sources()` taken other than by subscript (`next(iter(…))`, an
  unpacking `root, *_ = sources()`).
"""
from __future__ import annotations

import ast
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LIBRARY = "scripts/tools/_lib_makefile.py"
#: The library, and its own test (which compares its answer with the file).
EXEMPT = {LIBRARY, "tests/ops/test_lib_makefile.py"}
NAME = "Makefile"

_READ_METHODS = {"read_text", "read_bytes", "open", "readlines"}
_JOINERS = {"Path", "PurePath", "PosixPath", "joinpath", "join"}
#: Calls that give the path they are handed, in another form.
_WRAPPERS = {"str", "fspath", "abspath", "realpath", "normpath", "expanduser"}
_LIB_MODULE = "_lib_makefile"


def _is_name_const(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and node.value == NAME


def _is_path_const(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str) \
        and node.value.endswith("/" + NAME)


def _call_name(func: ast.AST) -> str:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _own_nodes(scope: ast.AST):
    """The nodes of `scope`, not descending into the functions it defines."""
    stack = list(ast.iter_child_nodes(scope))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            stack.extend(ast.iter_child_nodes(node))


class _Taint:
    """What one scope knows: names holding the string "Makefile", names
    holding a path to a Makefile, names holding a collection of either."""

    def __init__(self, parent: "_Taint | None" = None) -> None:
        self.names: set[str] = set(parent.names) if parent else set()
        self.paths: set[str] = set(parent.paths) if parent else set()
        self.lists: set[str] = set(parent.lists) if parent else set()

    def size(self) -> int:
        return len(self.names) + len(self.paths) + len(self.lists)


class _Scan:
    def __init__(self, tree: ast.Module) -> None:
        self.tree = tree
        self.functions: set[str] = set()   # functions returning a Makefile path (or a list of)
        self.scopes: dict[int, _Taint] = {}
        # functions of this file by name, their parameters in order; and the
        # (function, parameter) pairs a Makefile path is handed to
        self.defs = {n.name: [a.arg for a in (*n.args.posonlyargs, *n.args.args,
                                              *n.args.kwonlyargs)]
                     for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.params: set[tuple[str, str]] = set()
        # the library's module under the names this file gives it, and the
        # names this file imports its `sources` / `MAKEFILE` under
        self.lib_modules: set[str] = set()
        self.lib_sources: set[str] = set()
        lib_names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self.lib_modules |= {a.asname or a.name for a in node.names if a.name == _LIB_MODULE}
            elif isinstance(node, ast.ImportFrom) and node.module == _LIB_MODULE:
                lib_names |= {a.asname or a.name for a in node.names if a.name == "MAKEFILE"}
                self.lib_sources |= {a.asname or a.name for a in node.names if a.name == "sources"}
        self.scopes[id(tree)] = _Taint()
        self.scopes[id(tree)].names |= lib_names
        self._propagate()

    # -- what an expression is -------------------------------------------
    def is_name(self, node: ast.AST, t: _Taint) -> bool:
        return _is_name_const(node) or (isinstance(node, ast.Name) and node.id in t.names) \
            or self._is_lib_attr(node, "MAKEFILE")

    def _is_lib_attr(self, node: ast.AST, attr: str) -> bool:
        return isinstance(node, ast.Attribute) and node.attr == attr \
            and isinstance(node.value, ast.Name) and node.value.id in self.lib_modules

    def _is_sources_call(self, node: ast.AST) -> bool:
        """`lm.sources(…)` / `sources(…)` imported from the library /
        `lm.database(…).sources()`: the list of the files make reads."""
        if not isinstance(node, ast.Call):
            return False
        f = node.func
        return self._is_lib_attr(f, "sources") \
            or (isinstance(f, ast.Name) and f.id in self.lib_sources) \
            or (isinstance(f, ast.Attribute) and f.attr == "sources"
                and isinstance(f.value, ast.Call) and self._is_lib_attr(f.value.func, "database"))

    def is_path(self, node: ast.AST, t: _Taint) -> bool:
        """Does `node` evaluate to a path to a Makefile?"""
        if isinstance(node, ast.Name):
            return node.id in t.paths
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
                and node.value.id in {"self", "cls"}:
            return node.attr in t.paths
        if _is_path_const(node):
            return True
        if isinstance(node, ast.JoinedStr):
            return bool(node.values) and _is_path_const(node.values[-1])
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return self.is_name(node.right, t)
        if isinstance(node, ast.Subscript):
            # one item of the library's list of files is ONE file: the root
            # Makefile, or whichever an index picks — never all of them
            return self.is_list(node.value, t) or self._is_sources_call(node.value)
        if isinstance(node, ast.Call):
            name = _call_name(node.func)
            if name in _JOINERS:
                return any(self.is_name(a.value if isinstance(a, ast.Starred) else a, t)
                           or (isinstance(a, ast.Starred) and self.is_list(a.value, t))
                           or _is_path_const(a) or self.is_path(a, t)
                           for a in node.args)
            if name in _WRAPPERS:
                return any(self.is_path(a, t) for a in node.args)
            if name in {"resolve", "absolute"} and isinstance(node.func, ast.Attribute):
                return self.is_path(node.func.value, t)
        return False

    def is_list(self, node: ast.AST, t: _Taint) -> bool:
        """A collection that holds "Makefile" or a path to one."""
        if isinstance(node, ast.Name):
            return node.id in t.lists
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
                and node.value.id in {"self", "cls"}:
            return node.attr in t.lists
        if isinstance(node, ast.Dict):  # iterating a dict gives its keys
            return any(k is not None and (self.is_name(k, t) or self.is_path(k, t))
                       for k in node.keys)
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            return any(self.is_name(e, t) or self.is_path(e, t) or self.is_list(e, t)
                       for e in node.elts)
        if isinstance(node, ast.Call):
            if _call_name(node.func) in self.functions:
                return True
            if _call_name(node.func) in {"sorted", "list", "tuple", "set", "reversed"}:
                return any(self.is_list(a, t) for a in node.args)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return self.is_list(node.left, t) or self.is_list(node.right, t)
        return False

    # -- propagation -------------------------------------------------------
    @staticmethod
    def _bound(target: ast.AST) -> list[str]:
        return [n.id for n in ast.walk(target) if isinstance(n, ast.Name)]

    def _scope_pass(self, scope: ast.AST, t: _Taint) -> None:
        for node in _own_nodes(scope):
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr)):
                value = node.value
                if value is None:
                    continue
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    names = self._bound(target)
                    if self.is_path(value, t):
                        t.paths.update(names)
                    elif self.is_list(value, t):
                        t.lists.update(names)
                    elif self.is_name(value, t):
                        t.names.update(names)
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                if self.is_list(node.iter, t):
                    # each item is "Makefile", a path to it, or a tuple of those
                    for name in self._bound(node.target):
                        t.names.add(name)
                        t.paths.add(name)
                        t.lists.add(name)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and node.func.attr in {"append", "extend", "add", "insert"} \
                    and isinstance(node.func.value, ast.Name) \
                    and any(self.is_path(a, t) or self.is_list(a, t) for a in node.args):
                t.lists.add(node.func.value.id)
            elif isinstance(node, ast.Call) and _call_name(node.func) in self.defs \
                    and (isinstance(node.func, ast.Name) or (
                        isinstance(node.func, ast.Attribute)
                        and isinstance(node.func.value, ast.Name)
                        and node.func.value.id in {"self", "cls"})):
                name = _call_name(node.func)
                params = self.defs[name]
                if isinstance(node.func, ast.Attribute) and params[:1] in (["self"], ["cls"]):
                    params = params[1:]
                handed = list(zip(params, node.args)) + [
                    (k.arg, k.value) for k in node.keywords if k.arg in params]
                for param, arg in handed:
                    if self.is_path(arg, t) or self.is_list(arg, t) or self.is_name(arg, t):
                        self.params.add((name, param))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # @pytest.mark.parametrize("rel", <a literal listing "Makefile">)
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Call) and _call_name(dec.func) == "parametrize" \
                            and len(dec.args) >= 2 and isinstance(dec.args[0], ast.Constant) \
                            and isinstance(dec.args[0].value, str) \
                            and self.is_list(dec.args[1], t):
                        for param in dec.args[0].value.replace(" ", "").split(","):
                            self.params.add((node.name, param))
            elif isinstance(node, ast.Return) and node.value is not None \
                    and isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                    and (self.is_path(node.value, t) or self.is_list(node.value, t)):
                self.functions.add(scope.name)

    def _all_scopes(self):
        yield self.tree, None
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                yield node, self.tree

    def _propagate(self) -> None:
        while True:
            before = len(self.functions) + len(self.params) + sum(t.size() for t in self.scopes.values())
            module = self.scopes.setdefault(id(self.tree), _Taint())
            self._scope_pass(self.tree, module)
            for scope, _ in list(self._all_scopes())[1:]:
                t = self.scopes.setdefault(id(scope), _Taint())
                # names the module binds are seen inside (a module constant)
                t.names |= module.names
                t.paths |= module.paths
                t.lists |= module.lists
                if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    handed = {p for f, p in self.params if f == scope.name}
                    t.names |= handed
                    t.paths |= handed
                    t.lists |= handed
                self._scope_pass(scope, t)
            after = len(self.functions) + len(self.params) + sum(t.size() for t in self.scopes.values())
            if after == before:
                return

    def _not_makefile_names(self, node: ast.AST) -> set[str]:
        """The names `node` sits where they are NOT "Makefile": the branch of
        an `if <name> == "Makefile"` (or `!=`) the name is not "Makefile" in,
        or after an `if <name> == "Makefile": … return` in the same block."""
        out: set[str] = set()
        child = node
        parent = self.parents.get(child)
        while parent is not None:
            if isinstance(parent, (ast.If, ast.IfExp)) and isinstance(parent.test, ast.Compare) \
                    and len(parent.test.ops) == 1 \
                    and isinstance(parent.test.ops[0], (ast.Eq, ast.NotEq)) \
                    and _is_name_const(parent.test.comparators[0]) \
                    and isinstance(parent.test.left, ast.Name):
                in_body = (child in parent.body) if isinstance(parent, ast.If) \
                    else child is parent.body
                in_else = (child in parent.orelse) if isinstance(parent, ast.If) \
                    else child is parent.orelse
                is_eq = isinstance(parent.test.ops[0], ast.Eq)
                if (is_eq and in_else) or (not is_eq and in_body):
                    out.add(parent.test.left.id)
            for field in ("body", "orelse", "finalbody"):
                block = getattr(parent, field, None)
                if isinstance(block, list) and child in block:
                    out |= {s.test.left.id for s in block[:block.index(child)]
                            if self._makefile_case_returns(s)}
            child, parent = parent, self.parents.get(parent)
        return out

    def _exempt(self, node: ast.Call, read: ast.AST) -> bool:
        """The read is of the compared name, where that name is not
        "Makefile", and names no Makefile of its own (a literal, the
        library's constant)."""
        names = self._not_makefile_names(node)
        inside = list(ast.walk(read))
        return any(isinstance(n, ast.Name) and n.id in names for n in inside) \
            and not any(_is_name_const(n) or _is_path_const(n)
                        or self._is_lib_attr(n, "MAKEFILE") for n in inside)

    @staticmethod
    def _makefile_case_returns(stmt: ast.stmt) -> bool:
        return isinstance(stmt, ast.If) and not stmt.orelse \
            and isinstance(stmt.test, ast.Compare) and len(stmt.test.ops) == 1 \
            and isinstance(stmt.test.left, ast.Name) \
            and isinstance(stmt.test.ops[0], ast.Eq) \
            and _is_name_const(stmt.test.comparators[0]) \
            and bool(stmt.body) \
            and isinstance(stmt.body[-1], (ast.Return, ast.Raise, ast.Continue, ast.Break))

    def reads(self) -> list[int]:
        self.parents = {c: p for p in ast.walk(self.tree) for c in ast.iter_child_nodes(p)}
        out = set()
        for scope, _ in self._all_scopes():
            t = self.scopes[id(scope)]
            for node in _own_nodes(scope):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                if isinstance(func, ast.Attribute) and func.attr in _READ_METHODS \
                        and self.is_path(func.value, t):
                    read = func.value
                elif _call_name(func) in {"open", "read_text", "read_bytes"} and node.args \
                        and (self.is_path(node.args[0], t) or self.is_name(node.args[0], t)):
                    read = node.args[0]
                else:
                    continue
                if not self._exempt(node, read):
                    out.add(node.lineno)
        return sorted(out)


def direct_reads(source: str) -> list[int]:
    """Line numbers of `source` that read a Makefile by path. PURE.

    Every path the rule follows starts at the literal "Makefile" or at the
    library (its `MAKEFILE`, its `sources()`), so a source with neither has
    none (and is not parsed)."""
    if NAME not in source and _LIB_MODULE not in source:
        return []
    return _Scan(ast.parse(source)).reads()


def _python_files() -> list[str]:
    out = subprocess.run(["git", "ls-files", "--", "scripts/*.py", "tests/*.py"],
                         cwd=REPO, capture_output=True, text=True, encoding="utf-8", check=True,
                         timeout=60).stdout.split()
    return [f for f in out if f not in EXEMPT]


def test_no_python_file_reads_the_makefile_itself() -> None:
    files = _python_files()
    # Anti-vacuity: the population is the tree, and the library is not in it.
    assert len(files) > 500 and "tests/ops/test_makefile_recipe_paths.py" in files, len(files)
    found = []
    for rel in files:
        path = REPO / rel
        if not path.is_file():  # deleted in the working tree, not yet in the index
            continue
        found += [f"{rel}:{n}" for n in direct_reads(path.read_text(encoding="utf-8"))]
    assert not found, (
        "these lines read a Makefile by its path:\n  " + "\n  ".join(found) + "\n"
        "Ask scripts/tools/_lib_makefile.py instead: `text()` / `lines()` for the text of "
        "every file make reads, `recipes()` / `rules()` / `variables()` for make's rule "
        "database. The Makefile is split into included `make/*.mk` files (#5021), and a "
        "reader of the root file alone sees only part of the rules.")


# --- the rule on planted sources --------------------------------------------

_READS = {
    "join then read": 'from pathlib import Path\nR = Path(".")\nt = (R / "Makefile").read_text()\n',
    "constant then read": 'MK = REPO / "Makefile"\n\ndef f():\n    return MK.read_text(encoding="utf-8")\n',
    "constant of constant": 'MK = REPO / "Makefile"\nM2 = MK\nM2.read_text()\n',
    "open()": 'MK = REPO / "Makefile"\nwith open(MK, encoding="utf-8") as f:\n    f.read()\n',
    "os.path.join": 'import os\nopen(os.path.join(ROOT, "Makefile")).read()\n',
    "Path(...)": 'from pathlib import Path\nPath(ROOT, "Makefile").read_text()\n',
    "joinpath": 'ROOT.joinpath("Makefile").read_bytes()\n',
    "loop over literal": 'for rel in (".pre-commit-config.yaml", "Makefile"):\n    (ROOT / rel).read_text()\n',
    "loop over a named literal": 'CALLERS = ["Makefile"]\nfor rel in CALLERS:\n    t = (ROOT / rel).read_text()\n',
    "joinpath(*rel)": 'for rel in (("Makefile",),):\n    ROOT.joinpath(*rel).read_text()\n',
    "comprehension": 'xs = [(ROOT / r).read_text() for r in ("a", "Makefile")]\n',
    "appended": 'files = []\nfiles.append(ROOT / "Makefile")\nfor f in files:\n    f.read_text()\n',
    "returned": 'def paths():\n    return [ROOT / "a", ROOT / "Makefile"]\n\nfor p in paths():\n    p.read_text()\n',
    "f-string": 'open(f"{ROOT}/Makefile").read()\n',
    "path open": '(ROOT / "Makefile").open(encoding="utf-8")\n',
    "handed to a function": ('def read(p):\n    return p.read_text()\n\n'
                             'read(ROOT / "Makefile")\n'),
    "parametrized": ('import pytest\nCALLERS = ("Makefile", "ci.yml")\n\n'
                     '@pytest.mark.parametrize("rel", sorted(CALLERS))\n'
                     'def test_x(rel):\n    (ROOT / rel).read_text()\n'),
    "dict keys": ('CALLERS = {"Makefile": 1, "ci.yml": 2}\nfor rel in CALLERS:\n'
                  '    (ROOT / rel).read_text()\n'),
    "class attribute and method": ('class T:\n    CALLERS = ["Makefile"]\n\n'
                                   '    def _read(self, rel):\n        return (ROOT / rel).read_text()\n\n'
                                   '    def test(self):\n        for rel in self.CALLERS:\n'
                                   '            self._read(rel)\n'),
    "same branch": ('def read(rel):\n    if rel != "Makefile":\n        return 1\n'
                    '    return (ROOT / rel).read_text()\n\nread("Makefile")\n'),
    "str() of a path": 'MK = ROOT / "Makefile"\nopen(str(MK)).read()\n',
    "os.fspath() of a path": 'import os\nMK = ROOT / "Makefile"\nopen(os.fspath(MK)).read()\n',
    "Path() of a path": 'from pathlib import Path\nMK = ROOT / "Makefile"\nPath(MK).read_text()\n',
    "Path() of a sub path": 'from pathlib import Path\nPath("sub/Makefile").read_text()\n',
    "the library's name for it": 'import _lib_makefile\n(ROOT / _lib_makefile.MAKEFILE).read_text()\n',
    "the library's name, aliased": 'import _lib_makefile as lm\n(ROOT / lm.MAKEFILE).read_text()\n',
    "the library's name, imported": ('from _lib_makefile import MAKEFILE as MK\n'
                                     'open(ROOT / MK).read()\n'),
    "the first file make reads": 'import _lib_makefile as lm\nlm.sources(ROOT)[0].read_text()\n',
    "a read that is not of the compared name": (
        'def f(rel):\n    if rel == "Makefile":\n        return 1\n'
        '    return (REPO / "Makefile").read_text()\n'),
}

_NOT_READS = {
    "fixture written": '(tmp_path / "Makefile").write_text("all:\\n", encoding="utf-8")\n',
    "root marker": 'MARKERS = (".git", "Makefile")\nok = any((d / m).exists() for m in MARKERS)\n',
    "is_file": 'if not (root / "Makefile").is_file():\n    pass\n',
    "file-name table": 'NAMES = ("Makefile", "Dockerfile")\nok = Path(f).name in NAMES\n',
    "the other files": 'for rel in (".pre-commit-config.yaml",):\n    (ROOT / rel).read_text()\n',
    "a .mk name": '(ROOT / "make" / "x.mk").read_text()\n',
    "the other branch": ('def read(rel):\n    if rel == "Makefile":\n        return lib.text()\n'
                         '    return (ROOT / rel).read_text()\n\nfor r in ("Makefile", "a"):\n'
                         '    read(r)\n'),
    "the other branch (!=)": ('def read(rel):\n    return (ROOT / rel).read_text() '
                              'if rel != "Makefile" else lib.text()\n\nread("Makefile")\n'),
    "every file make reads": ('import _lib_makefile as lm\nfor p in lm.sources(ROOT):\n'
                              '    p.read_text()\nt = lm.text(ROOT)\n'),
}


def test_the_rule_sees_every_planted_read() -> None:
    missed = [k for k, src in _READS.items() if not direct_reads(src)]
    assert not missed, missed


def test_the_rule_leaves_writes_and_markers_alone() -> None:
    flagged = {k: direct_reads(src) for k, src in _NOT_READS.items()}
    assert not any(flagged.values()), flagged


def test_a_planted_read_in_the_tree_turns_it_red(tmp_path: Path) -> None:
    """The scan of a real file in the tree, with one read planted: red, and at
    the planted line; the file as it is: clean."""
    rel = "tests/ops/test_makefile_recipe_paths.py"
    src = (REPO / rel).read_text(encoding="utf-8")
    assert direct_reads(src) == []
    planted = src + '\n\ndef _planted():\n    return (REPO / "Makefile").read_text(encoding="utf-8")\n'
    assert direct_reads(planted) == [len(planted.splitlines())]
