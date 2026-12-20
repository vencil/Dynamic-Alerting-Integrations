"""Which `scripts/tools` files read a tenant conf.d — ONE answer, shared.

Two gates need this population: `test_confd_enumeration_contract.py`
(flat readers must say so) and `test_confd_case_parity_across_tools.py`
(readers must give one answer per spelling). Until #1761 each kept its
own discovery — one by substring (`config_dir` / `conf-d` / `conf_d`),
one by argparse flag — and a tool naming its knob any other way sat
outside BOTH without anything turning red: `gitops_check` (`dir_path`)
and `drift_detect` (`--dirs`) each enumerated a conf.d flat and were
never parametrized.

Membership here is the UNION of three structurally different keys, each
derived from the file rather than from a list of tools:

  K1  the file binds a conf.d reader library — `_lib_confd`, or since
      #3206 `_lib_parse_tree` / `_lib_parse_cache`, which list and read a
      conf.d through da-guard (an `Import` / `ImportFrom` node, not a
      substring — a comment saying "see _lib_confd" is not a reader);
  K2  the file declares one of `CONFD_FLAGS` literally in `add_argument`;
  K3  the source mentions one of `CONFD_TEXT_HINTS` (the historical net,
      kept because it is the only key that reaches readers taking the
      directory as a plain function parameter).

None of the three is sufficient alone — that is the point of a union —
and the enumeration contract's reconciliation pin asks the complementary
question ("what enumerates a directory and is in NONE of these?") so a
fourth naming convention has to be reviewed rather than slipping by.
"""

from __future__ import annotations

import ast
import functools
import os
import pathlib
from _pysource import REPO_ROOT, parse_py, parse_py_cached

# Every spelling a Vibe tool uses for "the tenant conf.d directory" as a
# CLI flag. ⛔ This is a legitimate enumeration only because argparse is
# the authority on how a flag is declared — it is not a list of tools.
# (`--source-dir` left in #3751: its one tool, migrate-to-operator, reads a
# rule source there, no tenant conf.d since #3572 — it was in this list only
# while `add_input` hid the flag from the walk.)
CONFD_FLAGS = ("--config-dir", "--conf-d", "--confd", "--config-base")

# Substrings that mark a file as talking about a tenant config dir.
# `conf.d` (the literal directory name) joined the historical three in
# #1761: `drift_detect` documents `--dirs cluster-a/conf.d` and nothing
# else about it matched.
CONFD_TEXT_HINTS = ("config_dir", "conf-d", "conf_d", "conf.d")

#: #3206: a tool that lists a conf.d through `_lib_parse_tree.list_tree` /
#: a `_lib_parse_cache.ConfdReader`'s `listing()` need not import `_lib_confd` at all; with
#: K1 keyed on `_lib_confd` alone it would leave the population silently.
_LIBS = ("_lib_confd", "_lib_parse_tree", "_lib_parse_cache")


def parse(path: pathlib.Path) -> ast.AST | None:
    """Parse or `None` — a file the walk cannot read is not silently 'no'.

    Callers that need to distinguish "unparseable" from "not a reader"
    check for `None` themselves; the population functions below treat an
    unparseable file as outside every AST-derived key, which is the
    honest answer (nothing was derived).

    The tree is ``parse_py_cached``'s, shared for the rest of the process
    and READ-ONLY (no caller here transforms it): this module's own keys
    parse each file twice per call, and several gates import it at
    collection time, so the same ~200 tools were parsed about eight times
    per collection (#5052; measured in the commit). A file that is not
    UTF-8 is parsed with ``errors="replace"`` as before, uncached.
    """
    try:
        try:
            return parse_py_cached(path)
        except UnicodeDecodeError:
            return parse_py(path, errors="replace")
    except SyntaxError:
        return None


def _is_lib(name: str) -> bool:
    return any(name == lib or name.endswith("." + lib) for lib in _LIBS)


def imports_lib_confd(tree: ast.AST) -> bool:
    """K1 — does this module bind a conf.d reader library (`_LIBS`) through
    an import node?"""
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if _is_lib(node.module or ""):
                return True
        elif isinstance(node, ast.Import):
            if any(_is_lib(a.name) for a in node.names):
                return True
    return False


def flag_names(call: ast.Call) -> "list[ast.expr] | None":
    """The positional arguments of *call* that name a flag, when *call*
    declares one — ``<parser>.add_argument(<names>...)`` or
    ``_lib_input.add_input(<parser>, <names>...)`` (#3751: a flag declared
    through the input declaration is the same flag; a walk that saw only
    ``add_argument`` dropped every migrated tool out of its population) —
    else None."""
    fn = call.func
    name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", None)
    if name == "add_argument" and isinstance(fn, ast.Attribute):
        return list(call.args)
    if name == "add_input":
        return list(call.args[1:])
    return None


def _memo_by_stat(fn):
    """Cache *fn(path)* per process for a file inside this checkout, keyed
    like ``parse_py_cached`` (path, mtime, size: a file rewritten in the
    session is read again); one outside it (a test's ``tmp_path``) is
    computed every time. #5052: several gates import this module at
    collection time — in every xdist worker — and asked the same ~200
    tools the same questions again; the walks, not the parse, were the
    remaining cost once the tree was cached."""
    @functools.cache
    def at(path: str, _mtime_ns: int, _size: int):
        return fn(pathlib.Path(path))

    @functools.wraps(fn)
    def wrapper(path: pathlib.Path):
        resolved = pathlib.Path(path).resolve()
        if not resolved.is_relative_to(REPO_ROOT):
            return fn(path)
        st = os.stat(resolved)
        return at(str(resolved), st.st_mtime_ns, st.st_size)
    return wrapper


@_memo_by_stat
def confd_flag(path: pathlib.Path) -> str | None:
    """K2 — which flag this tool takes a conf.d through, from its argparse AST.

    ⛔ Derived from the `add_argument` calls rather than from a substring
    search, because the two are not the same question: `"--config-dir"`
    appears in help text, comments and docstrings of tools that never
    accept it, and a tool that accepts `--conf-d` (`describe_tenant`)
    contains neither spelling of the other.

    ⚠️ It reads LITERAL declarations only. A tool that passes the flag
    name as a variable, an f-string or `*flags` is invisible to this walk
    — blind review measured that with a real fake tool. That hole is
    closed by `test_no_tool_declares_flags_the_population_walk_cannot_read`
    in the parity test, which is what actually makes the claim true; this
    function alone does not.
    """
    tree = parse(path)
    if tree is None:
        return None
    found: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        names = flag_names(node)
        if names is None or is_suppressed(node):
            continue
        for arg in names:
            if isinstance(arg, ast.Constant) and arg.value in CONFD_FLAGS:
                found.add(arg.value)
    # A tool declaring several: prefer the explicitly conf.d-named one.
    for preferred in CONFD_FLAGS:
        if preferred in found:
            return preferred
    return None


def is_suppressed(call: ast.Call) -> bool:
    """`add_argument(..., help=argparse.SUPPRESS)`: a hidden argument. #3572:
    such a flag is declared only to be refused (`operator-generate
    --config-dir` exits 2 with the routing remedy whatever its value), so it
    does not make the tool a conf.d reader."""
    return any(kw.arg == "help" and isinstance(kw.value, ast.Attribute)
               and kw.value.attr == "SUPPRESS" for kw in call.keywords)


def mentions_confd(src: str) -> bool:
    """K3 — the historical substring net."""
    return any(h in src for h in CONFD_TEXT_HINTS)


def population_keys(path: pathlib.Path) -> set[str]:
    """Which of {"import", "flag", "hint"} put this file in the population.

    Empty set ⇒ outside the population. The three keys are computed
    independently so a test can prove each one admits a file on its own.
    A fresh set per call (the cached answer is a frozenset).
    """
    return set(_population_keys(path))


@_memo_by_stat
def _population_keys(path: pathlib.Path) -> frozenset[str]:
    keys: set[str] = set()
    src = path.read_text(encoding="utf-8", errors="replace")
    if mentions_confd(src):
        keys.add("hint")
    tree = parse(path)
    if tree is not None and imports_lib_confd(tree):
        keys.add("import")
    if confd_flag(path) is not None:
        keys.add("flag")
    return frozenset(keys)
