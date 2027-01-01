"""Parse a Python source file the way the interpreter would read it.

Why this exists (#1632): ``ast.parse(path.read_text("utf-8"))`` differs from
the interpreter on two counts. A file saved with a UTF-8 BOM imports fine —
the tokenizer drops the BOM — but ``read_text("utf-8")`` keeps the ``\\ufeff``
and ``ast.parse`` then raises ``invalid non-printable character U+FEFF``.
And without ``filename=`` every diagnostic says ``<unknown>``, so a test that
reports the failure cannot say which file it could not read.

⚠️ Only the BOM is forgiven. A file that is genuinely not Python still raises
``SyntaxError`` (now naming its path); callers that scan many files must turn
that into a reported offender, never a silent skip.

Scanning the repository's own tools: ``tool_modules()`` lists every
``scripts/tools/**/*.py`` once per process and ``parse_py_cached`` keeps each
parsed tree of a file inside this checkout, keyed by path, mtime and size (a
file rewritten in the same session is read again; one outside the checkout,
under a test's ``tmp_path``, is parsed every time, since a rewrite there can
land within one timestamp tick at the same size). A full scan costs about a second; the many guards
that walk the same tree share one. ⛔ The cached tree is shared: a caller that
transforms it (``NodeTransformer``, assigning ``tree.body``) uses ``parse_py``.
"""
from __future__ import annotations

import ast
import functools
import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / "scripts" / "tools"


def read_py(path: Path | str, *, errors: str = "strict") -> str:
    """The text of ``path`` as the interpreter reads it: UTF-8, BOM dropped.
    For a caller that needs the source as well as the tree:
    ``source = read_py(p); tree = ast.parse(source, filename=str(p))``.

    *errors* is ``bytes.decode``'s: the default refuses a file that is not
    UTF-8 (``UnicodeDecodeError``); ``"replace"`` is for a scan whose answer
    for such a file is "parse what can be parsed", not a crash."""
    return Path(path).read_bytes().decode("utf-8", errors).removeprefix("\ufeff")


def parse_py(path: Path | str, *, errors: str = "strict") -> ast.Module:
    """``ast.parse`` of ``path``, BOM-tolerant, with the path in diagnostics.
    *errors* as in ``read_py``."""
    return ast.parse(read_py(path, errors=errors), filename=str(path))


def walk(node: ast.AST) -> list[ast.AST]:
    """``list(ast.walk(node))`` — the same nodes in the same order — in about
    60 % of the time. For the guards that visit every node of the repository
    (millions): build the list once per file and iterate that, instead of
    walking again per question."""
    todo = [node]
    is_node = ast.AST
    for n in todo:  # grows while it is read: breadth first, as ast.walk
        for name in n._fields:
            value = getattr(n, name, None)
            if isinstance(value, is_node):
                todo.append(value)
            elif type(value) is list:
                todo.extend([v for v in value if isinstance(v, is_node)])
    return todo


@functools.cache
def _parse_at(path: str, _mtime_ns: int, _size: int) -> ast.Module:
    return parse_py(path)


def parse_py_cached(path: Path | str) -> ast.Module:
    """``parse_py(path)``, kept for the rest of the process. READ-ONLY: the
    tree is handed to every later caller (see the module docstring)."""
    path = Path(path).resolve()
    if not path.is_relative_to(REPO_ROOT):
        return parse_py(path)
    st = os.stat(path)
    return _parse_at(str(path), st.st_mtime_ns, st.st_size)


@functools.cache
def tool_modules() -> tuple[Path, ...]:
    """Every ``scripts/tools/**/*.py`` (no ``__pycache__``), sorted."""
    return tuple(sorted(p for p in TOOLS_DIR.rglob("*.py") if "__pycache__" not in p.parts))
