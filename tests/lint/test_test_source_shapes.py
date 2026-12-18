"""Shapes the test suite has one shared way of doing, kept from coming back (#4966).

Each rule names a hand-rolled copy of something tests/ already does in one
place. The copies were removed; these rules keep the count where it is.

  * ``sys-path`` — ``sys.path.insert`` / ``append`` of a directory
    tests/conftest.py already puts there (``SYS_PATH_DIRS``). Only in
    ``test_*.py`` files with no ``__main__`` block: a file meant to be run on
    its own needs its own path.
  * ``ast-parse`` — ``ast.parse(<file>.read_text())`` (or ``.read_bytes()``,
    ``open(...).read()``) instead of ``_pysource.parse_py``: the bare form
    refuses a UTF-8 BOM the interpreter accepts and says ``<unknown>`` for the
    file it could not read (#1632).
  * ``helm-template`` — a ``["helm", "template", ...]`` list outside
    tests/_helm.py, the one place a render is spelled and the place that asks
    tests/_helm_gate.py whether a missing helm skips or fails.
  * ``symlink-try`` — ``symlink_or_skip`` inside a ``try`` with handlers. It
    already skips exactly when the host lacks the capability; a handler around
    it turns any OTHER failure into a skip or a fallback. Use
    ``_platform_fs.can_symlink`` / ``symlink_or_else``.

⛔ Read as the AST, never as text: comments, docstrings and strings such as
this one name every one of these shapes. Paths in ``sys.path`` calls are
resolved statically (``__file__``, ``Path``/``os.path`` arithmetic, names
bound once in the file); a path built some other way is not resolved, and
that is this rule's known limit, not a pass.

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

from _pysource import parse_py_cached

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

def _bindings(tree: ast.Module) -> dict[str, ast.expr]:
    """Names bound exactly once in the file by a plain ``name = <expr>``."""
    seen: dict[str, list[ast.expr]] = {}
    for node in ast.walk(tree):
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


def _reads_a_file(node: ast.expr) -> bool:
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
        return False
    if node.func.attr in ("read_text", "read_bytes"):
        return True
    inner = node.func.value
    return (node.func.attr == "read" and isinstance(inner, ast.Call)
            and _call_name(inner) == "open")


def scan(rel: str, tree: ast.Module, conftest_dirs: frozenset[str],
         file: str | None = None) -> list[Finding]:
    """Every finding of every rule in one parsed file."""
    found: list[Finding] = []
    name = rel.rsplit("/", 1)[-1]
    path_rule = (name.startswith("test_") and not rel.startswith("tests/federation-e2e/")
                 and not _has_main_block(tree))
    env = _bindings(tree) if path_rule else {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            func = _dotted(node.func)
            if path_rule and func in ("sys.path.insert", "sys.path.append") and node.args:
                target = _resolve(node.args[-1], file or str(REPO_ROOT / rel), env)
                if target is not None and _norm(target) in conftest_dirs:
                    found.append(Finding("sys-path", rel, node.lineno))
            if func == "ast.parse" and node.args and _reads_a_file(node.args[0]):
                found.append(Finding("ast-parse", rel, node.lineno))
        if isinstance(node, ast.List) and len(node.elts) >= 2 \
                and all(isinstance(e, ast.Constant) for e in node.elts[:2]) \
                and tuple(e.value for e in node.elts[:2]) == ("helm", "template"):
            found.append(Finding("helm-template", rel, node.lineno))
        if isinstance(node, ast.Try) and node.handlers and any(
                isinstance(c, ast.Call) and _call_name(c) == "symlink_or_skip"
                for stmt in node.body for c in ast.walk(stmt)):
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


@pytest.mark.parametrize("src", [
    "import ast\nast.parse('x = read()')\n",           # a string, not a file read
    "x = ('helm', 'template')\n",                       # a tuple key, not an argv
    "# ['helm', 'template', 't', chart]\n",             # a comment
    "try:\n    symlink_or_skip(a, b)\nfinally:\n    pass\n",  # no handler
])
def test_lookalikes_are_not_findings(src) -> None:
    assert _scan_text(src) == []
