#!/usr/bin/env python3
"""check_lint_exemptions.py — every entry of lint-exemptions.toml still means something (#4887).

``lint-exemptions.toml`` (read by ``_lint_exemptions.py``) is where a lint
finding is excused. This hook keeps the file from drifting: an entry is a
violation when

* its ``lint`` is not a name any lint consumes — found by reading every
  ``LintExemptions("<name>", scope=..., whole_file=...)`` call under
  ``scripts/tools/lint/``, so there is no hand-kept list of lint names to
  fall out of step;
* it has no ``match`` but its lint did not declare ``whole_file=True`` (the
  entry would switch the lint off for that file);
* its ``path`` is not a tracked file (deleted, renamed, or never added);
* its ``path`` is outside what its lint scans: every module that calls
  ``LintExemptions`` defines ``in_exemption_scope(rel) -> bool`` delegating to
  the scope logic the lint itself selects files with (no second list), and
  an entry for a path it answers False for can never cover a finding. Without
  this an entry on a path the lint never reads would sit there for good:
  nothing would ever report it unmatched. The module is imported, and the
  function called, only for a lint that has entries (codename-leak's scope
  needs node to list the portal's shipped files);
* its ``match`` no longer occurs in that file's text, or occurs more than
  once, so it no longer names one place and would excuse a new line that
  merely shares the text. This holds whatever ``scope`` a lint declares: a
  lint with both a diff and a full mode runs diff-only in pre-commit, where
  ``unmatched`` never sees the file, so the scope must not relax it.

Known limits (reviewer's, not this hook's): ``scope="full"`` is checked by
the presence of a ``.unmatched(`` call in the same file, not by what it is
passed; the class reached through ``getattr`` is invisible (an entry for
such a lint then reports "no lint reads exemptions" — fail-closed).

A call site that cannot be read (non-literal arguments, no ``scope``, the
class passed around instead of called, a ``scope="full"`` lint whose file
never calls ``.unmatched(``, a file with no top-level
``def in_exemption_scope``) is rc 2, as is a scope that cannot be computed
(the module does not import, or its function raises).

The last two are what make an entry for a diff-only lint go away: such a lint
never sees a merged line again, so "the entry matched no finding" cannot be
measured there. Lints that read a file whole additionally fail on an entry
that covered no finding (``LintExemptions.unmatched``).

A file that does not parse or breaks the schema is rc 2, not rc 1: nothing
about the entries can be judged.

Lint class: (a) — the exemption file's own integrity, no bypass.

Usage:
    python3 scripts/tools/lint/check_lint_exemptions.py [--ci]

Exit:
  0 = every entry is live (or violations found without --ci)
  1 = violations found (--ci)
  2 = the exemption file or the tree could not be read
"""
from __future__ import annotations

import ast
import importlib.util
import os
from dataclasses import dataclass
import subprocess  # nosec B404  # fixed argv, no shell
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402
from _lint_exemptions import (  # noqa: E402
    EXEMPTIONS_FILE,
    REPO_ROOT,
    Exemption,
    SCOPES,
    ExemptionFileError,
    load_exemptions,
)

LINT_DIR = Path("scripts") / "tools" / "lint"
CONSUMER_CLASS = "LintExemptions"
SCOPE_FUNCTION = "in_exemption_scope"


class ScopeError(Exception):
    """A lint's exemption scope could not be computed (rc 2)."""


@dataclass(frozen=True)
class Consumer:
    """What a lint declared at its ``LintExemptions(...)`` call."""
    scope: str
    whole_file: bool
    files: tuple[str, ...]


def _literal(node: ast.AST) -> object:
    if isinstance(node, ast.Constant):
        return node.value
    raise ValueError("not a literal")


def _annotations(node: ast.AST) -> list:
    if isinstance(node, ast.arg):
        return [node.annotation] if node.annotation else []
    if isinstance(node, ast.AnnAssign):
        return [node.annotation]
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return [node.returns] if node.returns else []
    return []


def scan_consumers(sources: dict[str, str]) -> tuple[dict[str, Consumer], list[str]]:
    """({lint name: Consumer}, [errors]) from every ``LintExemptions`` call.

    An error is anything that would hide a consumer or its declarations from
    this scan: an argument that is not a literal, a missing ``scope``, the
    class referenced other than as the function of a call (passed around,
    assigned to a variable), a ``scope="full"`` lint whose file never calls
    ``.unmatched(``, or one name declared two different ways.
    """
    found: dict[str, Consumer] = {}
    errors: list[str] = []
    for rel, text in sorted(sources.items()):
        tree = ast.parse(text, filename=rel)
        names = {CONSUMER_CLASS}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                names |= {a.asname for a in node.names
                          if a.name == CONSUMER_CLASS and a.asname}
        calls_unmatched = any(
            isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == "unmatched" for n in ast.walk(tree))
        defines_scope = any(
            isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and n.name == SCOPE_FUNCTION for n in tree.body)
        call_funcs = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
        # A type annotation names the class without hiding a call site.
        annotations = {id(sub) for n in ast.walk(tree)
                       for ann in _annotations(n) for sub in ast.walk(ann)}
        for node in ast.walk(tree):
            is_ref = (isinstance(node, ast.Name) and node.id in names) or (
                isinstance(node, ast.Attribute) and node.attr == CONSUMER_CLASS)
            if is_ref and id(node) not in call_funcs and id(node) not in annotations:
                errors.append(f"{rel}:{node.lineno}: {CONSUMER_CLASS} used other than "
                              "as a direct call; call it directly so it can be read")
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            if not ((isinstance(f, ast.Name) and f.id in names) or (
                    isinstance(f, ast.Attribute) and f.attr == CONSUMER_CLASS)):
                continue
            where = f"{rel}:{node.lineno}"
            kw = {k.arg: k.value for k in node.keywords}
            lint_node = node.args[0] if node.args else kw.get("lint")
            try:
                lint = _literal(lint_node) if lint_node is not None else None
                scope = _literal(kw["scope"]) if "scope" in kw else None
                whole = _literal(kw["whole_file"]) if "whole_file" in kw else False
            except ValueError:
                errors.append(f"{where}: lint, scope and whole_file must be literals")
                continue
            if not isinstance(lint, str):
                errors.append(f"{where}: the lint name must be a string literal")
                continue
            if scope not in SCOPES:
                errors.append(f"{where}: scope must be one of {SCOPES}, written literally")
                continue
            if not isinstance(whole, bool):
                errors.append(f"{where}: whole_file must be True or False")
                continue
            if scope == "full" and not calls_unmatched:
                errors.append(f"{where}: {lint} declares scope=\"full\" but {rel} never "
                              "calls .unmatched(...): stale entries would go unreported")
                continue
            if not defines_scope:
                errors.append(f"{where}: {rel} reads exemptions for {lint} but defines no "
                              f"top-level {SCOPE_FUNCTION}(rel) -> bool: an entry on a path "
                              "it never scans could not be told apart")
                continue
            prev = found.get(lint)
            if prev and (prev.scope, prev.whole_file) != (scope, whole):
                errors.append(f"{where}: {lint} is declared differently in "
                              f"{', '.join(prev.files)}")
                continue
            files = (prev.files if prev else ()) + (rel,)
            found[lint] = Consumer(scope=scope, whole_file=whole, files=files)
    return found, errors


def lint_sources(root: Path) -> dict[str, str]:
    """Python sources under scripts/tools/lint/, excluding the reader itself."""
    out = {}
    for p in sorted((root / LINT_DIR).glob("*.py")):
        if p.name in ("_lint_exemptions.py", Path(__file__).name):
            continue
        out[p.relative_to(root).as_posix()] = p.read_text(encoding="utf-8")
    return out


def tracked_files(root: Path) -> set[str]:
    res = subprocess.run(  # nosec B603 B607  # fixed argv
        ["git", "ls-files", "-z"], cwd=root, capture_output=True, timeout=60, check=False)
    if res.returncode != 0:
        raise OSError(f"git ls-files failed (rc {res.returncode}): "
                      f"{res.stderr.decode('utf-8', 'replace').strip()}")
    return {p for p in res.stdout.decode("utf-8", "surrogateescape").split("\0") if p}


def module_scope(root: Path):
    """``in_scope(rel_module, rel_path) -> bool``: imports the lint module at
    *root*/*rel_module* once and asks its :data:`SCOPE_FUNCTION`. Any failure
    to import or to answer is :class:`ScopeError`."""
    cache: dict[str, object] = {}

    def in_scope(module_rel: str, path: str) -> bool:
        fn = cache.get(module_rel)
        if fn is None:
            name = "_lint_exemption_scope_" + Path(module_rel).stem
            try:
                spec = importlib.util.spec_from_file_location(name, root / module_rel)
                mod = importlib.util.module_from_spec(spec)
                sys.modules[name] = mod
                spec.loader.exec_module(mod)
                fn = cache[module_rel] = getattr(mod, SCOPE_FUNCTION)
            except Exception as exc:  # noqa: BLE001 — any failure is "no verdict"
                raise ScopeError(f"{module_rel}: cannot import to ask "
                                 f"{SCOPE_FUNCTION}: {exc}") from exc
        try:
            answer = fn(path)
        except Exception as exc:  # noqa: BLE001
            raise ScopeError(f"{module_rel}: {SCOPE_FUNCTION}({path!r}) failed: "
                             f"{exc}") from exc
        if not isinstance(answer, bool):
            raise ScopeError(f"{module_rel}: {SCOPE_FUNCTION}({path!r}) returned "
                             f"{answer!r}, not a bool")
        return answer

    return in_scope


def problems(entries: tuple[Exemption, ...], consumers: dict[str, Consumer],
             tracked: set[str], read, in_scope) -> list[str]:
    """Violations, one line each. *read(path)* returns the file's text;
    *in_scope(module, path)* asks that lint module whether it scans *path*
    (may raise :class:`ScopeError`)."""
    out = []
    for e in entries:
        c = consumers.get(e.lint)
        if c is None:
            known = ", ".join(sorted(consumers)) or "none yet"
            out.append(f"{e.describe()}: no lint reads exemptions under this name "
                       f"(consumers: {known})")
            continue
        if e.match is None and not c.whole_file:
            out.append(f"{e.describe()}: {e.lint} reports findings inside files, so the "
                       "entry needs match (without it the lint is off for the whole file)")
            continue
        if e.path not in tracked:
            out.append(f"{e.describe()}: path is not a tracked file — delete the entry "
                       "or point it at the file's new path")
            continue
        if not any(in_scope(m, e.path) for m in c.files):
            out.append(f"{e.describe()}: {e.lint} does not scan this path "
                       f"({SCOPE_FUNCTION} in {', '.join(c.files)}), so the entry can "
                       "never cover a finding — delete it")
            continue
        if e.match is None:
            continue
        try:
            text = read(e.path)
        except (OSError, UnicodeDecodeError) as exc:
            out.append(f"{e.describe()}: cannot read the file as UTF-8 text ({exc})")
            continue
        n = text.count(e.match)
        if n == 0:
            out.append(f"{e.describe()}: match no longer occurs in the file — "
                       "delete the entry")
        elif n > 1:
            out.append(f"{e.describe()}: match occurs {n} times; an entry names one place "
                       "— lengthen match until it is unique in the file (one entry per "
                       "place)")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = ToolArgumentParser(description=i18n_text(
        f"檢查 {EXEMPTIONS_FILE} 的每筆條目：lint 名稱有 lint 在讀、路徑是 tracked 檔、"
        "match 還在檔案裡。",
        f"Check that every entry of {EXEMPTIONS_FILE} names a consuming lint, "
        "a tracked file and text still in it."))
    ap.add_argument("--ci", action="store_true",
                    help=i18n_text("有違規時 exit 1", "exit 1 when violations are found"))
    ap.add_argument("--root", default=None,
                    help=i18n_text("要檢查的 repo 根目錄（預設：本 checkout）",
                                   "repository root to check (default: this checkout)"))
    args = ap.parse_args(argv)
    root = Path(args.root).resolve() if args.root else REPO_ROOT

    try:
        entries = load_exemptions(root)
        sources = lint_sources(root)
        consumers, hidden = scan_consumers(sources)
        tracked = tracked_files(root)
    except (ExemptionFileError, OSError, SyntaxError, UnicodeDecodeError,
            subprocess.TimeoutExpired) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    if hidden:
        print(f"ERROR: {CONSUMER_CLASS}(...) call sites cannot be read:", file=sys.stderr)
        for line in hidden:
            print(f"  - {line}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    try:
        found = problems(entries, consumers, tracked,
                         lambda rel: (root / rel).read_text(encoding="utf-8"),
                         module_scope(root))
    except ScopeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    if not found:
        print(f"OK: {len(entries)} exemption(s) in {EXEMPTIONS_FILE}, each naming a "
              "consuming lint, a tracked file it scans and text still in it.")
        return EXIT_OK
    print(f"FAIL: {len(found)} stale or unknown exemption(s) in {EXEMPTIONS_FILE}:")
    for line in found:
        print(f"  - {line}")
    return EXIT_VIOLATION if args.ci else EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
