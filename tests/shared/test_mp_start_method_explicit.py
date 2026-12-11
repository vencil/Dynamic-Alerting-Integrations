"""Every process pool or child process in this repository names its start
method (#3569).

WHY
---
Python 3.14 changed Linux's default start method from ``fork`` to
``forkserver``. On CI one xdist worker's forkserver came to die on start,
and from then on every pool that relied on the default failed in that
worker with ``BrokenPipeError`` (``validate_all --parallel``, four tests at
once). #3566 moved ``validate_all`` to an explicit ``spawn`` context; this
gate keeps the next caller from depending on the version's default again.
Which test broke the forkserver is a separate question and is not answered
here.

Population: every ``.py`` file of the repository (``_tree.repo_files``:
tracked, or new and not ignored) — nothing excluded. Only files whose text
names ``multiprocessing`` or ``concurrent`` are parsed: every shape below
resolves through an import of one of them.

THE SHAPES (each one is red)
----------------------------
* ``ProcessPoolExecutor(...)`` (``concurrent.futures`` or
  ``concurrent.futures.process``) without ``mp_context`` — by name, or as
  the second positional argument — or with ``mp_context=None``.
* ``multiprocessing.<Pool|Process|Manager>(...)`` — the module-level
  helpers are bound to the default context; take them from
  ``multiprocessing.get_context("<method>")`` instead. A class that
  subclasses ``multiprocessing.Process`` is the same shape.
* ``multiprocessing.pool.Pool(...)`` without ``context=``.
* ``multiprocessing.get_context()`` with no method, or ``None``: that *is*
  the default.
* ``multiprocessing.set_start_method(...)``: it changes the default for the
  whole process — under xdist, for every later test of that worker.

Imports are followed (``import multiprocessing as mp``,
``from concurrent.futures import ProcessPoolExecutor as PPE``,
``from multiprocessing import Pool``).

WHAT IT DOES NOT SEE
--------------------
* A name bound by assignment (``P = ProcessPoolExecutor``), ``getattr``,
  ``importlib``.
* What a variable holds: ``mp_context=ctx`` passes whatever ``ctx`` is; a
  ``ctx`` made by ``get_context()`` without a method is caught where it is
  made, one made any other way is not read.
* ``os.fork``, third-party pools (``joblib``, ``loky``), and code that is
  not Python.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tests"))

from _tree import repo_files  # noqa: E402

_PPE = frozenset({"concurrent.futures.ProcessPoolExecutor",
                  "concurrent.futures.process.ProcessPoolExecutor"})
_MP_DEFAULT_BOUND = frozenset({"multiprocessing.Pool", "multiprocessing.Process",
                               "multiprocessing.Manager"})
_MP_PROCESS_BASES = frozenset({"multiprocessing.Process",
                               "multiprocessing.process.BaseProcess"})


def _aliases(tree: ast.Module) -> dict[str, str]:
    """Local name → dotted module path it stands for."""
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.asname:
                    out[a.asname] = a.name
                else:
                    root = a.name.split(".")[0]
                    out[root] = root
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for a in node.names:
                out[a.asname or a.name] = f"{node.module}.{a.name}"
    return out


def _qualname(node: ast.AST, aliases: dict[str, str]) -> str | None:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name) or node.id not in aliases:
        return None
    return ".".join([aliases[node.id], *reversed(parts)])


def _is_none(node: ast.AST | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _kw(call: ast.Call, name: str) -> tuple[bool, ast.AST | None]:
    for kw in call.keywords:
        if kw.arg == name:
            return True, kw.value
    return False, None


def _spread(call: ast.Call) -> bool:
    return any(kw.arg is None for kw in call.keywords) or any(
        isinstance(a, ast.Starred) for a in call.args)


def violations(source: str, rel: str = "<src>") -> list[str]:
    """``"<rel>:<line> <shape>"`` for every implicit start method in *source*."""
    tree = ast.parse(source, filename=rel)
    aliases = _aliases(tree)
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for base in node.bases:
                if _qualname(base, aliases) in _MP_PROCESS_BASES:
                    out.append(f"{rel}:{node.lineno} class {node.name}(multiprocessing.Process)")
            continue
        if not isinstance(node, ast.Call):
            continue
        q = _qualname(node.func, aliases)
        if q is None:
            continue
        if q in _PPE:
            given, value = _kw(node, "mp_context")
            if not given and len(node.args) >= 2:
                given, value = True, node.args[1]
            if (not given and not _spread(node)) or (given and _is_none(value)):
                out.append(f"{rel}:{node.lineno} ProcessPoolExecutor without mp_context")
        elif q in _MP_DEFAULT_BOUND:
            out.append(f"{rel}:{node.lineno} {q}() on the default context")
        elif q == "multiprocessing.pool.Pool":
            given, value = _kw(node, "context")
            if not given and len(node.args) >= 5:
                given, value = True, node.args[4]
            if (not given and not _spread(node)) or (given and _is_none(value)):
                out.append(f"{rel}:{node.lineno} multiprocessing.pool.Pool without context")
        elif q == "multiprocessing.get_context":
            given, value = _kw(node, "method")
            if not given and node.args:
                given, value = True, node.args[0]
            if (not given and not _spread(node)) or (given and _is_none(value)):
                out.append(f"{rel}:{node.lineno} multiprocessing.get_context() without a method")
        elif q == "multiprocessing.set_start_method":
            out.append(f"{rel}:{node.lineno} multiprocessing.set_start_method() changes the process default")
    return out


def population() -> list[Path]:
    return sorted(repo_files(".py"))


# ── the scanner on known shapes ─────────────────────────────────────────────

@pytest.mark.parametrize("src", [
    "from concurrent.futures import ProcessPoolExecutor\nProcessPoolExecutor()\n",
    "from concurrent.futures import ProcessPoolExecutor as P\nP(max_workers=2)\n",
    "import concurrent.futures\nconcurrent.futures.ProcessPoolExecutor(4)\n",
    "import concurrent.futures as cf\ncf.ProcessPoolExecutor(mp_context=None)\n",
    "from concurrent.futures.process import ProcessPoolExecutor\nProcessPoolExecutor()\n",
    "import multiprocessing\nmultiprocessing.Pool(2)\n",
    "import multiprocessing as mp\nmp.Process(target=f)\n",
    "from multiprocessing import Manager\nManager()\n",
    "import multiprocessing\nclass W(multiprocessing.Process):\n    pass\n",
    "from multiprocessing.pool import Pool\nPool(2)\n",
    "import multiprocessing\nmultiprocessing.get_context()\n",
    "import multiprocessing\nmultiprocessing.get_context(None)\n",
    "import multiprocessing\nmultiprocessing.set_start_method('spawn')\n",
    "import concurrent.futures\nconcurrent.futures.ProcessPoolExecutor(mp_context=multiprocessing.get_context())\n"
    "import multiprocessing\n",
], ids=lambda s: s.splitlines()[-1][:60])
def test_scanner_flags_an_implicit_start_method(src):
    assert violations(src), src


@pytest.mark.parametrize("src", [
    "import multiprocessing\nfrom concurrent.futures import ProcessPoolExecutor\n"
    "ProcessPoolExecutor(mp_context=multiprocessing.get_context('spawn'))\n",
    "import multiprocessing as mp\nfrom concurrent.futures import ProcessPoolExecutor\n"
    "ProcessPoolExecutor(2, mp.get_context('forkserver'))\n",
    "import multiprocessing\nctx = multiprocessing.get_context(method='spawn')\nctx.Pool(2)\nctx.Process(target=f)\n",
    "from multiprocessing.pool import Pool\nimport multiprocessing\n"
    "Pool(2, context=multiprocessing.get_context('spawn'))\n",
    "from concurrent.futures import ThreadPoolExecutor\nThreadPoolExecutor()\n",
    "from multiprocessing.pool import ThreadPool\nThreadPool(2)\n",
    # a local name that only shares the spelling is not the stdlib one
    "class ProcessPoolExecutor: pass\nProcessPoolExecutor()\n",
    "from concurrent.futures import ProcessPoolExecutor\nProcessPoolExecutor(**opts)\n",
], ids=lambda s: s.splitlines()[-1][:60])
def test_scanner_passes_an_explicit_or_unrelated_call(src):
    assert violations(src) == [], src


# ── the repository ──────────────────────────────────────────────────────────

def test_the_scan_sees_the_known_pool():
    """A clean result must be a scan that ran: ``validate_all --parallel``'s
    pool (#3566) is in the population and is read as explicit."""
    rel = "scripts/tools/validate_all.py"
    assert REPO_ROOT / rel in population()
    src = (REPO_ROOT / rel).read_text(encoding="utf-8")
    assert "ProcessPoolExecutor(" in src
    assert violations(src, rel) == []
    tampered = src.replace(
        'ProcessPoolExecutor(mp_context=multiprocessing.get_context("spawn"))',
        "ProcessPoolExecutor()")
    assert tampered != src, "validate_all's pool changed shape; update this canary"
    assert violations(tampered, rel), "the scanner no longer reads validate_all's pool"


def test_every_pool_names_its_start_method():
    found: list[str] = []
    for path in population():
        rel = path.relative_to(REPO_ROOT).as_posix()
        src = path.read_text(encoding="utf-8")
        # Every shape resolves through an import of one of these modules;
        # a file that names neither cannot hold one (and is not parsed).
        if "multiprocessing" not in src and "concurrent" not in src:
            continue
        try:
            found += violations(src, rel)
        except SyntaxError as exc:
            found.append(f"{rel}: not parsed ({exc.msg}) — the gate cannot read it")
    assert not found, (
        "implicit multiprocessing start method (#3569) — pass "
        "mp_context=multiprocessing.get_context(\"spawn\") (or another named "
        "method), or take Pool/Process from such a context:\n  " + "\n  ".join(found))
