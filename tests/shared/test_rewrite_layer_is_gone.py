"""The PyYAML rewrite layer is gone, and so is the yaml.v3-imitating loader
— an AST gate (ADR-036 §7 steps 11 and 13, #3206).

ADR-036 makes Go the only parser and the only writer of conf.d: a tool reads
it from `da-guard parse-tree` (`_lib_parse_tree`) and writes it through
`da-guard write` (`_lib_confedit`). Step 10 moved the last conf.d writer to
`da-guard write`; step 11 deleted what the writers had read and dumped with:
`_lib_yaml_keys`' `RawPlain` / `KeepPlainScalarText` / `RewriteLoader` /
`RewriteDumper` / `load_for_rewrite` / `dump_for_rewrite`, `_lib_io`'s
`load_yaml_file_for_rewrite` / `StrictRewriteLoader` /
`strict_load_for_rewrite`, and `_lib_write_check`'s `NullText` /
`keep_null_spelling` (`REWRITE_LAYER`). Its last reader that was not a writer,
`da_assembler --render-cr` (the CR as written, to compare its ids with
da-crdecode's reading), now takes that comparison from da-crdecode
(`differs_from_text`); the last conf.d reader of the loader,
`check_md_yaml_drift` (the conf.d examples in docs/**/*.md), now reads them
through parse-tree.

Two checks, by name:

1. no Python file in the repo defines a `REWRITE_LAYER` name (a function, a
   class, or a module-level assignment), and no file under `scripts/` or
   `tests/` uses one — read from the AST, so an aliased import
   (`from _lib_yaml_keys import RawPlain as R`), a module alias
   (`import _lib_yaml_keys as k` … `k.load_for_rewrite`) or a constant
   `getattr(k, "dump_for_rewrite")` is caught under its canonical name;
2. the yaml.v3-imitating loader (`LOADER`: `_lib_yaml_keys`' and
   `_lib_io`'s exporter-key readers) is gone the same way: no Python file in
   the repo defines one of its names, no file under `scripts/` or `tests/`
   uses one, and nothing imports `_lib_yaml_keys`. Step 12 moved its last
   readers to their consumers' reading (ADR-036 §12); step 13 deleted it
   with the migration audit, its last user, and moved the tests that read
   back what a tool wrote to the exporter's reading (`tests/_exporter_reading.py`).
   A test that needs "what the exporter reads" asks `da-guard parse-tree`;
3. no hook, workflow, Makefile, Dockerfile or build.sh names a file step 13
   deleted (`_lib_yaml_keys`, `migration_audit`) outside a comment —
   `test_no_infra_file_names_a_deleted_script`.

⚠️ WHAT THE GATE CANNOT CATCH (it reads names, not intent): the layer
re-written under new names; a name built at run time
(`getattr(module, "load_for_" + "rewrite")`, `importlib`); a reader handed
the loader through a variable from a module outside `scripts/`. Whether a tool's reading of conf.d is yaml.v3's is a behaviour
question, answered by `tests/shared/test_yaml_v3_reading_across_tools.py`.
"""
from __future__ import annotations

import ast
import pathlib
import re
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from _ast_refs import refs  # noqa: E402
from _confd_population import parse  # noqa: E402
from _tree import repo_files  # noqa: E402
import _lib_makefile  # noqa: E402  (#5021: the Makefile and the files it includes)

REPO = HERE.parents[1]
SCRIPTS = REPO / "scripts"

#: The deleted rewrite layer (step 11), with the private helpers that made it.
REWRITE_LAYER = frozenset({
    "RawPlain", "KeepPlainScalarText", "RewriteLoader", "RewriteDumper",
    "load_for_rewrite", "dump_for_rewrite", "load_yaml_file_for_rewrite",
    "StrictRewriteLoader", "strict_load_for_rewrite",
    "NullText", "keep_null_spelling", "_register_null_text", "_represent_null_text",
    "_represent_raw_plain", "_is_plain_as_written", "_RAW_PLAIN_TAGS",
})

TESTS = REPO / "tests"
#: This gate names the layer in strings and synthetic sources only; it is
#: read like any other file (it must report nothing).

#: The deleted yaml.v3-imitating loader (step 13): `_lib_yaml_keys`, and
#: `_lib_io`'s strict and file siblings, with the private helpers that made them.
LOADER = frozenset({
    "ExporterKeyLoader", "load_exporter_keys", "load_first_document_exporter_keys",
    "load_all_exporter_keys", "StrictExporterKeyLoader", "strict_load_exporter_keys",
    "load_yaml_file_exporter_keys", "_strict_exporter_key_class",
})
#: The module it lived in (deleted with it).
LOADER_MODULE = "_lib_yaml_keys"


def _repo_python() -> "list[pathlib.Path]":
    """The repository's Python files (tests/_tree.py: what git sees, not what
    an rglob of the checkout finds — that also walks .claude/worktrees copies)."""
    return sorted(repo_files(".py"), key=lambda p: p.as_posix())


def _scripts_python() -> "list[pathlib.Path]":
    return sorted(SCRIPTS.rglob("*.py"), key=lambda p: p.as_posix())


def defines(tree: ast.AST, names: "frozenset[str]") -> "set[str]":
    """Every name of *names* this module defines: a function or class at any
    depth, or a module-level assignment."""
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) \
                and node.name in names:
            out.add(node.name)
    for node in getattr(tree, "body", []):
        targets = (node.targets if isinstance(node, ast.Assign)
                   else [node.target] if isinstance(node, ast.AnnAssign) else [])
        out |= {t.id for t in targets if isinstance(t, ast.Name) and t.id in names}
    return out


def uses(tree: ast.AST, names: "frozenset[str]") -> "set[str]":
    """Every name of *names* this module reaches, under whatever local name:
    imported (`from _lib_io import strict_load_for_rewrite as s`, then `s(…)`),
    referred to by its own name (a module using what it defines), reached as
    an attribute of any binding (`import _lib_yaml_keys as k`, then
    `k.load_for_rewrite`; `wc.keep_null_spelling`), or fetched by a constant
    string (`getattr(k, "dump_for_rewrite")`). Reported by the CANONICAL name,
    never the alias. Whatever module it is reached through counts: the layer's
    names are its own (`_ast_refs`, shared with `test_yaml_reader_boundary.py`)."""
    return {r.name for r in refs(tree) if r.name in names}


def _read(p: pathlib.Path) -> ast.AST:
    tree = parse(p)
    assert tree is not None, f"{p}: does not parse — the gate cannot read it"
    return tree


# ── the gate ─────────────────────────────────────────────────────────

def test_the_files_are_read() -> None:
    """Tripwire: the gate is only as wide as the files it walks."""
    scripts = {p.relative_to(SCRIPTS).as_posix() for p in _scripts_python()}
    for must in ("tools/_lib_io.py", "tools/_lib_write_check.py",
                 "tools/ops/da_assembler.py", "tools/lint/check_md_yaml_drift.py"):
        assert must in scripts, must
    repo = {p.relative_to(REPO).as_posix() for p in _repo_python()}
    assert "tests/ops/test_lib_write_check.py" in repo
    assert len(repo) > len(scripts)


def test_no_file_defines_the_rewrite_layer() -> None:
    found = {f"{p.relative_to(REPO).as_posix()}:{n}"
             for p in _repo_python() for n in defines(_read(p), REWRITE_LAYER)}
    assert not found, ("the deleted PyYAML rewrite layer is defined again "
                       "(ADR-036 step 11):\n" + "".join(f"  {k}\n" for k in sorted(found)))


def _scripts_and_tests() -> "list[pathlib.Path]":
    return [p for p in _repo_python() if p.is_relative_to(SCRIPTS) or p.is_relative_to(TESTS)]


def test_nothing_in_scripts_or_tests_uses_the_rewrite_layer() -> None:
    files = _scripts_and_tests()
    assert any(p.is_relative_to(TESTS) for p in files) and any(
        p.is_relative_to(SCRIPTS) for p in files), "tripwire: both trees are read"
    found = {f"{p.relative_to(REPO).as_posix()}:{n}"
             for p in files for n in uses(_read(p), REWRITE_LAYER)}
    assert not found, (
        "a script or test uses the deleted PyYAML rewrite layer:\n"
        + "".join(f"  {k}\n" for k in sorted(found))
        + "conf.d is read by `da-guard parse-tree` (`_lib_parse_tree`) and written by "
          "`da-guard write` (`_lib_confedit`); a CR's text is compared by da-crdecode.")


_LOADER_FIX = ("YAML a Go program consumes is read through that consumer's reading "
               "(conf.d: `da-guard parse-tree`, `_lib_parse_tree`; ADR-036 §12); a test "
               "that checks what the exporter reads asks parse-tree (`tests/_exporter_reading.py`).")


def test_no_file_defines_the_loader() -> None:
    assert not (SCRIPTS / "tools" / f"{LOADER_MODULE}.py").exists(), LOADER_MODULE
    found = {f"{p.relative_to(REPO).as_posix()}:{n}"
             for p in _repo_python() for n in defines(_read(p), LOADER)}
    assert not found, ("the deleted yaml.v3-imitating loader is defined again "
                       "(ADR-036 step 13):\n" + "".join(f"  {k}\n" for k in sorted(found))
                       + _LOADER_FIX)


def imports_module(tree: ast.AST, module: str) -> bool:
    """Whether *tree* imports *module* by its last component, under any
    spelling (`import m`, `import m as k`, `from tools import m`,
    `from m import x`)."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(a.name.rsplit(".", 1)[-1] == module for a in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.module.rsplit(".", 1)[-1] == module:
                return True
            if any(a.name == module for a in node.names):
                return True
    return False


def test_nothing_in_scripts_or_tests_uses_the_loader() -> None:
    files = _scripts_and_tests()
    found = {f"{p.relative_to(REPO).as_posix()}:{n}"
             for p in files for n in uses(_read(p), LOADER)}
    found |= {f"{p.relative_to(REPO).as_posix()}:import {LOADER_MODULE}"
              for p in files if imports_module(_read(p), LOADER_MODULE)}
    assert not found, ("a script or test uses the deleted yaml.v3-imitating loader:\n"
                       + "".join(f"  {k}\n" for k in sorted(found)) + _LOADER_FIX)


@pytest.mark.parametrize("src, want", [
    ("import _lib_yaml_keys\n", True),
    ("import _lib_yaml_keys as k\n", True),
    ("from tools import _lib_yaml_keys\n", True),
    ("from _lib_yaml_keys import x\n", True),
    ("import _lib_io\n", False),
    ("x = '_lib_yaml_keys'\n", False),
])
def test_the_module_import_is_caught(src, want) -> None:
    assert imports_module(ast.parse(src), LOADER_MODULE) is want


# ── the files that name a script by path, not by import ──────────────
#
# A hook's `files:` pattern, a workflow's path filter, a Dockerfile's COPY or
# build.sh's file list name a script by its file name; deleting the script
# leaves them pointing at nothing, and no AST walk sees them. The names of the
# step-13 deletions must not appear in these files.
#
# Exclusion rule, explicit: a whole-line comment (first non-blank character
# `#`) and an inline comment (from a `#` that follows whitespace to the end
# of the line) are not read — history may be told there. ADRs and changelogs
# are not in the scanned set at all.

#: The deleted names, as a file name or a regex alternative would spell them
#: (`_lib_yaml_keys.py`, `(…|yaml_keys)\.py`, `ops/migration_audit.py`,
#: `migration-audit`).
DELETED_NAMES = re.compile(r"(?<![A-Za-z0-9])(?:_lib_)?yaml_keys(?![A-Za-z0-9])"
                           r"|migration[_-]audit")


def _infra_files() -> "list[pathlib.Path]":
    # the Makefile is every file make reads for it (#5021)
    out = [REPO / ".pre-commit-config.yaml", *_lib_makefile.sources(REPO)]
    out += sorted((REPO / ".github" / "workflows").glob("*.y*ml"))
    out += sorted(p for p in repo_files("Dockerfile", "build.sh")
                  if p.is_relative_to(REPO / "components"))
    return out


def _uncommented(line: str) -> str:
    if line.lstrip().startswith("#"):
        return ""
    return re.split(r"\s#", line, maxsplit=1)[0]


def deleted_names_in(text: str) -> "list[tuple[int, str]]":
    return [(i, m.group(0)) for i, line in enumerate(text.splitlines(), 1)
            for m in DELETED_NAMES.finditer(_uncommented(line))]


def test_no_infra_file_names_a_deleted_script() -> None:
    files = _infra_files()
    names = {p.relative_to(REPO).as_posix() for p in files}
    for must in (".pre-commit-config.yaml", "Makefile",
                 "components/da-tools/app/build.sh", "components/recipe-preview/Dockerfile",
                 ".github/workflows/component-docker-build.yaml"):
        assert must in names, f"tripwire: {must} is not scanned"
    found = [f"{p.relative_to(REPO).as_posix()}:{n}: {hit}"
             for p in files for n, hit in deleted_names_in(p.read_text(encoding="utf-8"))]
    assert not found, ("a hook, workflow, Makefile, Dockerfile or build.sh still names a "
                       "file deleted in ADR-036 step 13:\n" + "".join(f"  {k}\n" for k in found))


@pytest.mark.parametrize("text, want", [
    ("files: ^scripts/tools/_lib_(io|yaml_keys)\\.py\n", ["yaml_keys"]),
    ("COPY scripts/tools/_lib_yaml_keys.py ./core/\n", ["_lib_yaml_keys"]),
    ("    ops/migration_audit.py\n", ["migration_audit"]),
    ('      - "scripts/tools/_lib_yaml_keys.py"   # recipe-preview\n', ["_lib_yaml_keys"]),
    ("# _lib_yaml_keys was deleted in step 13\n", []),             # whole-line comment
    ("x: 1  # migration-audit is gone\n", []),                     # inline comment
    ("load_exporter_keys\n", []),                                  # another name
])
def test_the_deleted_name_scan(text, want) -> None:
    assert [hit for _, hit in deleted_names_in(text)] == want


# ── the detector (synthetic, no repo file) ───────────────────────────

@pytest.mark.parametrize("src, want", [
    ("from _lib_io import strict_load_for_rewrite\n", {"strict_load_for_rewrite"}),
    ("import _lib_yaml_keys as k\nx = k.dump_for_rewrite({})\n", {"dump_for_rewrite"}),
    ("def f(d):\n    return keep_null_spelling(d, None)\n", {"keep_null_spelling"}),
    ("from _lib_yaml_keys import RawPlain as R\n", {"RawPlain"}),
    # aliased, then used only under the alias: reported by the canonical name
    ("from _lib_io import strict_load_for_rewrite as s\ndef f(t):\n    return s(t)\n",
     {"strict_load_for_rewrite"}),
    ("import _lib_yaml_keys as k\ndef f(t):\n    return k.load_for_rewrite(t)\n",
     {"load_for_rewrite"}),
    ("from tools import _lib_write_check as wc\nwc.keep_null_spelling({}, {})\n",
     {"keep_null_spelling"}),
    ("import _lib_yaml_keys as k\nf = getattr(k, 'dump_for_rewrite')\n", {"dump_for_rewrite"}),
])
def test_each_use_is_caught(src, want) -> None:
    assert uses(ast.parse(src), REWRITE_LAYER) == want


@pytest.mark.parametrize("src, want", [
    ("class RewriteDumper:\n    pass\n", {"RewriteDumper"}),
    ("def f():\n    def load_for_rewrite():\n        pass\n", {"load_for_rewrite"}),
    ("_RAW_PLAIN_TAGS = frozenset()\n", {"_RAW_PLAIN_TAGS"}),
    ("NullText: type = str\n", {"NullText"}),
])
def test_each_definition_is_caught(src, want) -> None:
    assert defines(ast.parse(src), REWRITE_LAYER) == want


@pytest.mark.parametrize("src", [
    '"""load_for_rewrite was deleted in step 11."""\n',      # prose only
    "x = 'RawPlain'\n",                                      # a string
    "from _lib_parse_tree import to_python\n",
    "from _lib_yaml_keys import load_exporter_keys as load_for_rewrite_old\n",  # alias of another
])
def test_prose_and_strings_are_not_flagged(src) -> None:
    tree = ast.parse(src)
    assert uses(tree, REWRITE_LAYER) == set() and defines(tree, REWRITE_LAYER) == set()
