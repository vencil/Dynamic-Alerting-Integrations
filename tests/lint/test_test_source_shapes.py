"""Shapes the test suite has one shared way of doing, kept from coming back (#4966).

Each rule names a hand-rolled copy of something tests/ already does in one
place. The copies were removed; these rules keep the count where it is.

  * ``sys-path`` — putting on ``sys.path`` a directory tests/conftest.py
    already puts there (``SYS_PATH_DIRS``): ``insert`` / ``append`` /
    ``extend``, ``sys.path[:0] = [...]``, ``sys.path += [...]``. Only in
    ``test_*.py`` files with no ``__main__`` block: a file meant to be run on
    its own needs its own path.
  * ``ast-parse`` — parsing a file's text with ``ast.parse`` instead of
    ``_pysource.parse_py``: the bare form refuses a UTF-8 BOM the interpreter
    accepts and says ``<unknown>`` for the file it could not read (#1632).
    Caught: the read inline (``ast.parse(p.read_text())``, ``.read_bytes()``,
    ``open(...).read()``, ``f.read()`` on a ``with open(...) as f``) or bound
    to a name in the same function first (``src = p.read_text();
    ast.parse(src)``), with ``ast.parse`` spelled through any import of it
    (``import ast as a``, ``from ast import parse [as p]``). A caller that
    needs the text as well uses ``_pysource.read_py`` and parses that.
  * ``helm-template`` — a helm argv outside tests/_helm.py, the one place a
    render is spelled and the place that asks tests/_helm_gate.py whether a
    missing helm skips or fails: a list or tuple whose first element is helm
    (the literal, or anything computed — ``_HELM``, ``_helm()``,
    ``shutil.which("helm")``, a ``*splat``) and whose second is
    ``"template"``, or ``<helm> + ["template", ...]``. An argv inside a
    comparison or a decorator is what a test EXPECTS other code to build
    (``assert cmd == [...]``, a ``parametrize`` row) and is not a finding.
  * ``symlink-try`` — ``symlink_or_skip`` inside a ``try`` with handlers. It
    already skips exactly when the host lacks the capability; a handler around
    it turns any OTHER failure into a skip or a fallback. Use
    ``_platform_fs.can_symlink`` / ``symlink_or_else``.

⛔ Read as the AST, never as text: comments, docstrings and strings such as
this one name every one of these shapes. Paths in ``sys.path`` calls are
resolved statically (``__file__``, ``Path``/``os.path`` arithmetic, names
bound once in the file).

Known limits — shapes these rules do NOT see, so a clean run is "none of the
modelled shapes", not "no copy at all":
  * a path, a file's text or an argv that crosses a function boundary: a
    parameter, a return value, an attribute, a container (``ast.parse(src)``
    where ``src`` is an argument is a parse of TEXT, and is left alone on
    purpose; so is a text read in one function and parsed in another);
  * ``compile(..., ast.PyCF_ONLY_AST)``, ``getattr(ast, "parse")``, an argv
    built by ``.append`` / ``.extend`` or a list comprehension, a helm path
    reached through ``*args`` past the first element, a ``sys.path`` entry
    spelled any way ``_resolve`` does not model;
  * anything outside ``git ls-files tests/``.

``_PENDING`` holds the files that still carry a shape on purpose, with the
reason. It only shrinks: a listed file with no finding left is stale and
fails, so the entry goes when the last copy does.
"""
from __future__ import annotations

import ast
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from _pysource import parse_py_cached, walk

REPO_ROOT = Path(__file__).resolve().parents[2]
_TENANT_API_LINE = ("tenant-api's own tests: the tenant-api refactor line (#4967) "
                    "owns them")

#: rule -> {repo-relative file: why it still has the shape}
_PENDING: dict[str, dict[str, str]] = {
    "sys-path": {},
    "ast-parse": {},
    "helm-template": {
        "tests/federation-e2e/render_vmauth.py": (
            "a script the federation E2E driver runs in its own venv, outside "
            "the pytest session that puts tests/ on sys.path"),
        "tests/helm/test_tenant_api_confdir.py": _TENANT_API_LINE,
        "tests/helm/test_tenant_api_image_schema.py": _TENANT_API_LINE,
        "tests/helm/test_tenant_api_machine_identity_removed.py": _TENANT_API_LINE,
        "tests/helm/test_tenant_api_portal_container.py": _TENANT_API_LINE,
        "tests/helm/test_tenant_api_scope_switches_removed.py": _TENANT_API_LINE,
        "tests/helm/test_tenant_api_settings_are_env.py": _TENANT_API_LINE,
    },
    "symlink-try": {},
}

#: The files that ARE the one place, per rule.
_HOME = {"ast-parse": "tests/_pysource.py", "helm-template": "tests/_helm.py"}


@dataclass(frozen=True)
class Finding:
    rule: str
    path: str
    line: int

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}"


# ── static path resolution (sys-path) ─────────────────────────────────

def _bindings(nodes: list[ast.AST]) -> dict[str, ast.expr]:
    """Names bound exactly once in the file by a plain ``name = <expr>``."""
    seen: dict[str, list[ast.expr]] = {}
    for node in nodes:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name):
            seen.setdefault(node.targets[0].id, []).append(node.value)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) \
                and node.value is not None:
            seen.setdefault(node.target.id, []).append(node.value)
    return {name: values[0] for name, values in seen.items() if len(values) == 1}


def _dotted(node: ast.expr) -> str:
    try:
        return ast.unparse(node)
    except Exception:  # pragma: no cover - unparse handles every expr
        return ""


def _resolve(node: ast.expr, file: str, env: dict[str, ast.expr], depth: int = 0) -> str | None:
    """The absolute path *node* evaluates to, or None when it is not one of
    the modelled forms."""
    if depth > 20:
        return None
    again = lambda n: _resolve(n, file, env, depth + 1)  # noqa: E731
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        if node.id == "__file__":
            return file
        return again(env[node.id]) if node.id in env else None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        left, right = again(node.left), again(node.right)
        return os.path.join(left, right) if left is not None and right is not None else None
    if isinstance(node, ast.Attribute) and node.attr == "parent":
        inner = again(node.value)
        return os.path.dirname(inner) if inner is not None else None
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) \
            and node.value.attr == "parents" and isinstance(node.slice, ast.Constant) \
            and isinstance(node.slice.value, int):
        inner = again(node.value.value)
        if inner is None:
            return None
        for _ in range(node.slice.value + 1):
            inner = os.path.dirname(inner)
        return inner
    if isinstance(node, ast.Call):
        name = _dotted(node.func)
        if isinstance(node.func, ast.Attribute) and node.func.attr in ("resolve", "absolute") \
                and not node.args:
            inner = again(node.func.value)
            return os.path.abspath(inner) if inner is not None else None
        if name in ("str", "os.fspath", "Path", "pathlib.Path", "os.path.abspath",
                    "os.path.realpath", "os.path.normpath") and len(node.args) == 1:
            inner = again(node.args[0])
            if inner is None or name in ("str", "os.fspath", "Path", "pathlib.Path"):
                return inner
            return os.path.abspath(inner)
        if name == "os.path.dirname" and len(node.args) == 1:
            inner = again(node.args[0])
            return os.path.dirname(inner) if inner is not None else None
        if name in ("os.path.join", "Path", "pathlib.Path") and node.args:
            parts = [again(a) for a in node.args]
            return os.path.join(*parts) if all(p is not None for p in parts) else None
    return None


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def _has_main_block(tree: ast.Module) -> bool:
    return any(isinstance(n, ast.If) and "__main__" in _dotted(n.test) for n in tree.body)


# ── the rules ─────────────────────────────────────────────────────────

def _call_name(call: ast.Call) -> str | None:
    f = call.func
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None


def _opened_names(nodes: list[ast.AST]) -> set[str]:
    """Names bound by ``with open(...) as <name>``."""
    return {item.optional_vars.id for node in nodes
            if isinstance(node, (ast.With, ast.AsyncWith)) for item in node.items
            if isinstance(item.optional_vars, ast.Name)
            and isinstance(item.context_expr, ast.Call)
            and _call_name(item.context_expr) == "open"}


def _reads_a_file(node: ast.expr, opened: set[str] = frozenset()) -> bool:
    """``<path>.read_text()`` / ``.read_bytes()``, ``open(...).read()``, or
    ``<f>.read()`` on a name a ``with open(...) as f`` bound."""
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
        return False
    if node.func.attr in ("read_text", "read_bytes"):
        return True
    inner = node.func.value
    return node.func.attr == "read" and (
        (isinstance(inner, ast.Call) and _call_name(inner) == "open")
        or (isinstance(inner, ast.Name) and inner.id in opened))


_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def _own_nodes(scope: ast.AST):
    """The nodes of *scope* itself, not those of a function or class nested
    in it."""
    stack = list(ast.iter_child_nodes(scope))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, _SCOPES):
            stack.extend(ast.iter_child_nodes(node))


def _params(scope: ast.AST) -> set[str]:
    if not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        return set()
    a = scope.args
    return {x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs,
                            *filter(None, (a.vararg, a.kwarg)))}


def _file_text_names(scope: ast.AST, opened: set[str]) -> set[str]:
    """Names a ``name = <file read>`` binds in *scope* itself (not a nested
    function, not a parameter of it): the two-step
    ``src = p.read_text(); ast.parse(src)``."""
    out: set[str] = set()
    for node in _own_nodes(scope):
        if isinstance(node, ast.Assign) and _reads_a_file(node.value, opened):
            out |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None \
                and _reads_a_file(node.value, opened) and isinstance(node.target, ast.Name):
            out.add(node.target.id)
    return out - _params(scope)


def _ast_parse_spellings(nodes: list[ast.AST]) -> tuple[set[str], set[str]]:
    """(names the ``ast`` module is bound to, names ``ast.parse`` itself is
    bound to) by the file's imports: ``import ast as a``, ``from ast import
    parse [as p]``."""
    modules, funcs = {"ast"}, set()
    for node in nodes:
        if isinstance(node, ast.Import):
            modules |= {a.asname or a.name for a in node.names if a.name == "ast"}
        elif isinstance(node, ast.ImportFrom) and node.module == "ast" and not node.level:
            funcs |= {a.asname or a.name for a in node.names if a.name == "parse"}
    return modules, funcs


def _is_ast_parse(call: ast.Call, modules: set[str], funcs: set[str]) -> bool:
    f = call.func
    if isinstance(f, ast.Name):
        return f.id in funcs
    return (isinstance(f, ast.Attribute) and f.attr == "parse"
            and isinstance(f.value, ast.Name) and f.value.id in modules)


def _is_helm(node: ast.expr) -> bool:
    """A first argv element that can be helm: the literal (a bare name or a
    path ending in it), or anything computed — a ``_HELM`` constant, a
    ``_helm()`` lookup, ``shutil.which("helm")``, a ``*HELM`` splat."""
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str) and os.path.basename(node.value) == "helm"
    return isinstance(node, (ast.Name, ast.Attribute, ast.Call, ast.Subscript, ast.Starred))


def _is_template(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value == "template"


def _helm_template_argv(node: ast.AST) -> bool:
    """A list or tuple whose first two elements are helm and ``"template"``,
    or ``<anything> + [ "template", ...]`` (the argv glued from two parts)."""
    if isinstance(node, (ast.List, ast.Tuple)) and len(node.elts) >= 3:
        return _is_helm(node.elts[0]) and _is_template(node.elts[1])
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) \
            and isinstance(node.right, (ast.List, ast.Tuple)) and node.right.elts:
        left = node.left
        head = left.elts[-1] if isinstance(left, (ast.List, ast.Tuple)) and left.elts else left
        return _is_template(node.right.elts[0]) and _is_helm(head)
    return False


def _expected_values(nodes: list[ast.AST]) -> set[int]:
    """ids of the nodes inside a comparison or a decorator: an argv a test
    expects some other code to build (``assert cmd == ["helm", "template",
    ...]``) or a ``parametrize`` row, neither of which runs helm."""
    roots = [n for n in nodes if isinstance(n, ast.Compare)]
    roots += [d for n in nodes if isinstance(n, _SCOPES) and not isinstance(n, ast.Lambda)
              for d in n.decorator_list]
    return {id(x) for r in roots for x in walk(r)}


def _sys_path_targets(node: ast.AST) -> list[ast.expr]:
    """The directories one statement or call puts on ``sys.path``:
    ``insert`` / ``append`` / ``extend``, ``sys.path[:0] = [...]``,
    ``sys.path += [...]``."""
    def elts(value: ast.expr) -> list[ast.expr]:
        return list(value.elts) if isinstance(value, (ast.List, ast.Tuple)) else [value]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args:
        func = _dotted(node.func)
        if func in ("sys.path.insert", "sys.path.append"):
            return [node.args[-1]]
        if func == "sys.path.extend":
            return elts(node.args[0])
    if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Subscript) and _dotted(t.value) == "sys.path"
            for t in node.targets):
        return elts(node.value)
    if isinstance(node, ast.AugAssign) and _dotted(node.target) == "sys.path":
        return elts(node.value)
    return []


def scan(rel: str, tree: ast.Module, conftest_dirs: frozenset[str],
         file: str | None = None) -> list[Finding]:
    """Every finding of every rule in one parsed file."""
    found: list[Finding] = []
    name = rel.rsplit("/", 1)[-1]
    path_rule = (name.startswith("test_") and not rel.startswith("tests/federation-e2e/")
                 and not _has_main_block(tree))
    nodes = walk(tree)
    # What a rule needs beyond the node itself is built only for a file that has
    # a candidate for that rule: most have none, and there are about a thousand.
    env: dict[str, ast.expr] | None = None
    expected: set[int] | None = None
    modules, funcs = _ast_parse_spellings(nodes)
    parses = any(isinstance(n, ast.Call) and _is_ast_parse(n, modules, funcs) for n in nodes)
    opened = _opened_names(nodes) if parses else set()
    for scope in (tree, *(n for n in nodes if isinstance(n, _SCOPES))) if parses else ():
        file_texts = _file_text_names(scope, opened)
        for node in _own_nodes(scope):
            if isinstance(node, ast.Call) and node.args and _is_ast_parse(node, modules, funcs):
                arg = node.args[0]
                if _reads_a_file(arg, opened) or (isinstance(arg, ast.Name)
                                                  and arg.id in file_texts):
                    found.append(Finding("ast-parse", rel, node.lineno))
    for node in nodes:
        if path_rule:
            for target in _sys_path_targets(node):
                env = _bindings(nodes) if env is None else env
                resolved = _resolve(target, file or str(REPO_ROOT / rel), env)
                if resolved is not None and _norm(resolved) in conftest_dirs:
                    found.append(Finding("sys-path", rel, node.lineno))
                    break
        if _helm_template_argv(node):
            expected = _expected_values(nodes) if expected is None else expected
            if id(node) not in expected:
                found.append(Finding("helm-template", rel, node.lineno))
        if isinstance(node, ast.Try) and node.handlers and any(
                isinstance(c, ast.Call) and _call_name(c) == "symlink_or_skip"
                for stmt in node.body for c in walk(stmt)):
            found.append(Finding("symlink-try", rel, node.lineno))
    return [f for f in found if _HOME.get(f.rule) != rel]


def _tracked_test_sources() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z", "--", "tests/*.py", "tests/**/*.py"], cwd=REPO_ROOT,
        capture_output=True, text=True, encoding="utf-8", errors="surrogateescape",
        check=True, timeout=120, stdin=subprocess.DEVNULL).stdout
    return sorted(p for p in out.split("\0") if p)


def _conftest_dirs(pytestconfig) -> frozenset[str]:
    want = REPO_ROOT / "tests" / "conftest.py"
    [conftest] = [m for m in pytestconfig.pluginmanager.get_plugins()
                  if getattr(m, "__file__", None) and Path(m.__file__).resolve() == want]
    return frozenset(_norm(d) for d in conftest.SYS_PATH_DIRS)


@pytest.fixture(scope="module")
def findings(pytestconfig) -> list[Finding]:
    dirs = _conftest_dirs(pytestconfig)
    files = _tracked_test_sources()
    assert len(files) > 500, f"only {len(files)} tracked test sources: the listing is broken"
    out: list[Finding] = []
    for rel in files:
        out += scan(rel, parse_py_cached(REPO_ROOT / rel), dirs)
    return out


@pytest.mark.parametrize("rule", sorted(_PENDING))
def test_no_new_copy_of_a_shared_shape(findings, rule) -> None:
    pending = _PENDING[rule]
    new = [str(f) for f in findings if f.rule == rule and f.path not in pending]
    assert not new, (
        f"{rule}: a hand-rolled copy of what tests/ does in one place (see this "
        "file's docstring for the shared helper):\n  " + "\n  ".join(new))


@pytest.mark.parametrize("rule", sorted(_PENDING))
def test_no_stale_pending_entry(findings, rule) -> None:
    hit = {f.path for f in findings if f.rule == rule}
    stale = sorted(set(_PENDING[rule]) - hit)
    assert not stale, (f"{rule}: these files no longer have the shape; delete their "
                       f"_PENDING entries: {stale}")


# ── the rules on constructed sources (each must catch its shape) ─────

_DIRS = frozenset({_norm(str(REPO_ROOT / "scripts" / "tools")),
                   _norm(str(REPO_ROOT / "scripts" / "tools" / "ops"))})


def _scan_text(src: str, rel: str = "tests/x/test_probe.py") -> list[str]:
    return sorted({f.rule for f in scan(rel, ast.parse(src), _DIRS, str(REPO_ROOT / rel))})


@pytest.mark.parametrize("src", [
    "import sys\nfrom pathlib import Path\n"
    "sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts' / 'tools'))\n",
    "import os, sys\nT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..',"
    " 'scripts', 'tools', 'ops')\nsys.path.insert(0, T)\n",
    "import sys\nfrom pathlib import Path\nR = Path(__file__).parent.parent.parent\n"
    "sys.path.append(str(R / 'scripts/tools'))\n",
])
def test_the_sys_path_rule_resolves_the_usual_spellings(src) -> None:
    assert _scan_text(src) == ["sys-path"]


def test_the_sys_path_rule_leaves_other_dirs_and_runnable_files_alone() -> None:
    other = ("import sys\nfrom pathlib import Path\n"
             "sys.path.insert(0, str(Path(__file__).resolve().parent))\n")
    assert _scan_text(other) == []
    dup = ("import sys\nfrom pathlib import Path\n"
           "sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts/tools'))\n")
    assert _scan_text(dup + "if __name__ == '__main__':\n    pass\n") == []
    assert _scan_text(dup, rel="tests/x/helper.py") == []


@pytest.mark.parametrize("src, rule", [
    ("import ast\nast.parse(p.read_text(encoding='utf-8'))\n", "ast-parse"),
    ("import ast\nast.parse(open(p, encoding='utf-8').read(), filename='x')\n", "ast-parse"),
    ("cmd = ['helm', 'template', 't', chart]\n", "helm-template"),
    ("try:\n    symlink_or_skip(a, b)\nexcept OSError:\n    pass\n", "symlink-try"),
])
def test_each_rule_catches_its_shape(src, rule) -> None:
    assert _scan_text(src) == [rule]


@pytest.mark.parametrize("src, rule", [
    # the spellings review found getting past the first version of the rules
    ("import ast\ndef f(p):\n    src = p.read_text()\n    return ast.parse(src)\n",
     "ast-parse"),
    ("from ast import parse\nparse(p.read_text())\n", "ast-parse"),
    ("from ast import parse as P\ndef f(p):\n    s = p.read_bytes()\n    P(s)\n",
     "ast-parse"),
    ("import ast as a\na.parse(p.read_text())\n", "ast-parse"),
    ("import ast\nwith open(p) as fh:\n    ast.parse(fh.read())\n", "ast-parse"),
    ("cmd = [_HELM, 'template', 'r', chart]\n", "helm-template"),
    ("subprocess.run([_helm(), 'template', 'r', chart])\n", "helm-template"),
    ("subprocess.run([helm, 'template', 'r', chart])\n", "helm-template"),
    ("cmd = ('helm', 'template', 'r', chart)\n", "helm-template"),
    ("cmd = ['/usr/local/bin/helm', 'template', 'r', chart]\n", "helm-template"),
    ("cmd = ['helm'] + ['template', 'r', chart]\n", "helm-template"),
    ("cmd = BASE + ['template', 'r', chart]\n", "helm-template"),
    ("import sys\nfrom pathlib import Path\nT = Path(__file__).resolve().parents[2] / 'scripts'"
     "\nsys.path[:0] = [str(T / 'tools')]\n", "sys-path"),
    ("import sys\nfrom pathlib import Path\nT = Path(__file__).resolve().parents[2] / 'scripts'"
     "\nsys.path.extend([str(T / 'tools')])\n", "sys-path"),
    ("import sys\nfrom pathlib import Path\nT = Path(__file__).resolve().parents[2] / 'scripts'"
     "\nsys.path += [str(T / 'tools')]\n", "sys-path"),
])
def test_each_rule_catches_the_spellings_that_got_past_it(src, rule) -> None:
    assert _scan_text(src) == [rule]


@pytest.mark.parametrize("src", [
    "import ast\nast.parse('x = read()')\n",           # a string, not a file read
    "x = ('helm', 'template')\n",                       # a tuple key, not an argv
    "# ['helm', 'template', 't', chart]\n",             # a comment
    "try:\n    symlink_or_skip(a, b)\nfinally:\n    pass\n",  # no handler
    # text handed in: a parameter, or a name bound to something other than a read
    "import ast\ndef f(src):\n    return ast.parse(src)\n",
    "import ast\ndef f(p):\n    src = p.read_text()\n    return g(src)\n"
    "def g(src):\n    return ast.parse(src)\n",
    "import ast\ndef f(p):\n    src = read_py(p)\n    return ast.parse(src, filename=str(p))\n",
    "import json\njson.parse(p.read_text())\n",       # some other module's parse
    # an argv the test expects some other code to build
    "assert capture == {'cmd': ['/opt/bin/helm', 'template', 'r', chart]}\n",
    "@pytest.mark.parametrize('e, s, c', [('helm', 'template', 'pipe')])\ndef test_x(e, s, c):"
    "\n    pass\n",
    "cmd = [kubectl, 'apply', '-f', f]\n",             # not template
])
def test_lookalikes_are_not_findings(src) -> None:
    assert _scan_text(src) == []
