#!/usr/bin/env python3
"""_shipped_set.py — The files the da-tools image ships, computed.

⛔ THE answer to "what does the image carry". build.sh copies what this prints;
check_build_completeness, the dead-code ratchet, the flat-layout harness,
check_image_pin_capability and bump_docs all ask it. Nothing lists the files
by hand any more: a list kept beside the code it describes drifts from it
(TOOL_FILES, BUILD_EXEMPT and REQUIRED_DATA_FILES were three of them).

How the set is computed:

1. **Entries** — the script of every row of entrypoint.py's ``COMMANDS``
   table (read with ast, ``_lint_helpers.parse_command_table_text``), plus
   ``NON_COMMAND_ENTRIES`` below: what the image runs that no subcommand
   dispatches to.
2. **Import closure** — every ``import X`` / ``from X import …`` of a shipped
   module (anywhere in the file: function-level and ``try: … except
   ImportError`` imports fail in the image just the same), where ``X`` is a
   module under ``scripts/tools`` (the root or ``ops/``, ``dx/``, ``lint/`` —
   the image puts them all in one directory, so a basename is a module).
   A name that is no such file is the standard library or a dependency.
3. **SHIPS_WITH** — what a module needs beside it that no import names: a
   data file it opens from its own directory, or a module it loads by path.
   Declared next to that code, as a module-level literal::

       SHIPS_WITH = ("scripts/tools/ops/metric_observed_map.yaml",)

   Repo-relative paths. A ``.py`` under ``scripts/tools`` is an entry (its own
   imports and SHIPS_WITH follow); anything else is copied as it is.

Every file lands flat in the image (``/opt/da-tools/<basename>``), so two
shipped files with one basename are an error, as is an entry, an import or a
SHIPS_WITH path that does not resolve to exactly one file. Errors are raised
together (``ShippedSetError``), never answered with a smaller set.

Usage::

    python3 scripts/tools/lint/_shipped_set.py           # one repo-relative path per line
    python3 scripts/tools/lint/_shipped_set.py --why     # path <TAB> why it ships

Exit: 0 printed; 2 the set could not be computed (the reasons on stderr).
"""
from __future__ import annotations

import ast
import os
import posixpath
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Mapping, Optional

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
for _dir in (_THIS_DIR, os.path.dirname(_THIS_DIR)):
    if _dir not in sys.path:
        sys.path.insert(0, _dir)
from _lib_exitcodes import EXIT_CALLER_ERROR, ToolArgumentParser  # noqa: E402
from _lint_helpers import (  # noqa: E402
    REPO_ROOT,
    CommandTableError,
    decode_python_source,
    parse_command_table_text,
)

ENTRYPOINT = "components/da-tools/app/entrypoint.py"
TOOLS_ROOT = "scripts/tools"
#: The directories under scripts/tools a shipped module may live in ("" is
#: scripts/tools itself). One level, as the tools' own sys.path inserts reach.
MODULE_DIRS = ("", "ops", "dx", "lint")
#: Where the dispatcher looks for a command's script, in its order
#: (entrypoint.py ``_LOCAL_SOURCE_DIRS``).
COMMAND_DIRS = ("ops", "dx", "")
SHIPS_WITH = "SHIPS_WITH"

#: What the image runs that no `da-tools <cmd>` dispatches to: (path, why).
NON_COMMAND_ENTRIES = (
    ("scripts/tools/ops/_federation_revocation_reconciler.py",
     "#924 / ADR-406 revocation-reconciler daemon, run as a Deployment by "
     "`python3 /opt/da-tools/_federation_revocation_reconciler.py` "
     "(helm/federation-reconciler), not a da-tools subcommand"),
)


class ShippedSetError(Exception):
    """The shipped set could not be computed; ``problems`` names each cause."""

    def __init__(self, problems: "list[str]"):
        self.problems = list(problems)
        super().__init__("\n".join(self.problems))


@dataclass(frozen=True)
class ShippedSet:
    """Repo-relative path → why it ships (the first reason found)."""

    reasons: Mapping[str, str] = field(default_factory=dict)

    @property
    def files(self) -> "tuple[str, ...]":
        return tuple(sorted(self.reasons))

    @property
    def python(self) -> "tuple[str, ...]":
        return tuple(p for p in self.files if p.endswith(".py"))

    @property
    def basenames(self) -> "frozenset[str]":
        return frozenset(posixpath.basename(p) for p in self.reasons)

    def tool_paths(self) -> "tuple[str, ...]":
        """The files under scripts/tools, relative to it (``ops/x.py``)."""
        prefix = TOOLS_ROOT + "/"
        return tuple(p[len(prefix):] for p in self.files if p.startswith(prefix))

    def repo_data_files(self) -> "tuple[str, ...]":
        """The files outside scripts/tools (all data), repo-relative."""
        return tuple(p for p in self.files if not p.startswith(TOOLS_ROOT + "/"))


Reader = Callable[[str], Optional[bytes]]


def _module_index(module_files: Iterable[str]) -> "dict[str, list[str]]":
    index: "dict[str, list[str]]" = {}
    for rel in module_files:
        head, name = posixpath.split(rel)
        if not name.endswith(".py"):
            continue
        sub = head[len(TOOLS_ROOT):].lstrip("/") if head.startswith(TOOLS_ROOT) else None
        if sub is None or sub not in MODULE_DIRS:
            continue
        index.setdefault(name[:-3], []).append(rel)
    return index


def _imported_names(tree: ast.Module) -> "set[str]":
    names: "set[str]" = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def ships_with_of(tree: ast.Module, where: str) -> "tuple[str, ...]":
    """The module-level ``SHIPS_WITH`` literal of *tree* (``()`` if none).

    Raises ShippedSetError when it is assigned but is not a literal tuple or
    list of strings: a declaration the build cannot read would ship nothing.
    """
    values = [node.value for node in tree.body
              if isinstance(node, (ast.Assign, ast.AnnAssign))
              and any(isinstance(t, ast.Name) and t.id == SHIPS_WITH
                      for t in (node.targets if isinstance(node, ast.Assign)
                                else [node.target]))]
    if not values:
        return ()
    if len(values) > 1:
        raise ShippedSetError([f"{where}: {SHIPS_WITH} is assigned {len(values)} times"])
    try:
        value = ast.literal_eval(values[0])
    except ValueError:
        value = None
    if not (isinstance(value, (tuple, list))
            and all(isinstance(v, str) for v in value)):
        raise ShippedSetError([f"{where}: {SHIPS_WITH} must be a literal tuple of "
                               f"repo-relative path strings"])
    return tuple(value)


def _clean_path(path: str) -> bool:
    return (bool(path) and not path.startswith("/") and "\\" not in path
            and posixpath.normpath(path) == path and not path.startswith(".."))


def compute(read: Reader, module_files: Iterable[str]) -> ShippedSet:
    """The shipped set of one source tree.

    *read* returns a repo-relative file's bytes, or None when it does not
    exist; *module_files* lists the repo-relative ``.py`` files under
    scripts/tools (deeper ones are ignored). Both are given so a git tag's
    tree is read exactly as the working tree is (:func:`compute_at_ref`).
    """
    index = _module_index(module_files)
    problems: "list[str]" = []
    reasons: "dict[str, str]" = {}
    pending: "list[str]" = []

    def add(path: str, why: str) -> None:
        if path not in reasons:
            reasons[path] = why
            if path.endswith(".py"):
                pending.append(path)

    entry_src = read(ENTRYPOINT)
    if entry_src is None:
        raise ShippedSetError([f"{ENTRYPOINT} does not exist"])
    try:
        table = parse_command_table_text(decode_python_source(entry_src))
    except (CommandTableError, SyntaxError, UnicodeDecodeError) as exc:
        raise ShippedSetError([f"{ENTRYPOINT}: {exc}"]) from exc
    if not table:
        raise ShippedSetError([f"{ENTRYPOINT}: no COMMANDS table (or an empty one)"])

    for name, row in table.items():
        script = row["script"]
        stem = script[:-3] if script.endswith(".py") else None
        found = [p for p in index.get(stem, ())
                 if posixpath.dirname(p)[len(TOOLS_ROOT):].lstrip("/") in COMMAND_DIRS]
        if stem is None or posixpath.basename(script) != script or len(found) != 1:
            problems.append(
                f"command {name!r} runs {script!r}, which is not exactly one file "
                f"in {', '.join(f'{TOOLS_ROOT}/{d}'.rstrip('/') for d in COMMAND_DIRS)} "
                f"(found {found or 'none'})")
            continue
        add(found[0], f"command `{name}`")
    for path, why in NON_COMMAND_ENTRIES:
        if read(path) is None:
            problems.append(f"NON_COMMAND_ENTRIES names {path}, which does not exist")
            continue
        add(path, why)

    while pending:
        path = pending.pop()
        try:
            data = read(path)
        except OSError as exc:
            problems.append(f"{path}: cannot read ({exc})")
            continue
        if data is None:
            problems.append(f"{path} does not exist ({reasons[path]})")
            continue
        try:
            tree = ast.parse(decode_python_source(data), filename=path)
        except (SyntaxError, UnicodeDecodeError, ValueError) as exc:
            problems.append(f"{path}: cannot parse ({type(exc).__name__}: {exc})")
            continue
        for module in sorted(_imported_names(tree)):
            found = index.get(module, [])
            if len(found) > 1:
                problems.append(f"{path} imports {module}, which is more than one "
                                f"file under {TOOLS_ROOT}: {sorted(found)} (the "
                                f"image is flat, so only one could ship)")
            elif found:
                add(found[0], f"imported by {path}")
        try:
            declared = ships_with_of(tree, path)
        except ShippedSetError as exc:
            problems.extend(exc.problems)
            continue
        for dep in declared:
            if not _clean_path(dep) or read(dep) is None:
                problems.append(f"{path}: {SHIPS_WITH} names {dep!r}, which is not "
                                f"an existing repo-relative file")
                continue
            add(dep, f"{SHIPS_WITH} of {path}")

    by_name: "dict[str, list[str]]" = {}
    for path in reasons:
        by_name.setdefault(posixpath.basename(path), []).append(path)
    for name, paths in sorted(by_name.items()):
        if len(paths) > 1:
            problems.append(f"{sorted(paths)} would all land at /opt/da-tools/{name}")
    if problems:
        raise ShippedSetError(problems)
    return ShippedSet(dict(reasons))


def _tree_module_files(root: Path) -> "list[str]":
    out = []
    for sub in MODULE_DIRS:
        directory = root / TOOLS_ROOT / sub
        if directory.is_dir():
            out.extend(posixpath.join(TOOLS_ROOT, sub, p.name).replace("//", "/")
                       for p in directory.glob("*.py"))
    return out


def compute_tree(root: "Path | None" = None) -> ShippedSet:
    """The shipped set of the checkout at *root* (default: this one)."""
    root = REPO_ROOT if root is None else Path(root)

    def read(rel: str) -> "bytes | None":
        path = root / rel
        if not path.is_file():
            return None
        return path.read_bytes()  # unreadable: OSError, reported by the caller

    return compute(read, _tree_module_files(root))


SELF = "scripts/tools/lint/_shipped_set.py"


def compute_at_ref(ref: str, root: "Path | None" = None) -> ShippedSet:
    """The shipped set of git *ref*'s tree (a tag), computed by THAT tree's
    own rules; the working tree is not touched.

    When *ref* carries this module, its tree is extracted (``git archive``)
    and its own copy runs on it: the entry list (`NON_COMMAND_ENTRIES`), the
    directories and the closure rules are the ones its build.sh ran with, not
    this checkout's. Read with this checkout's rules, a later entry the tag
    lacks would refuse every pin on it, and one the tag had but did not ship
    would pass a pin that needs it. Only a tree without this module (nothing
    the release lines built) is read with the rules here.
    """
    root = REPO_ROOT if root is None else Path(root)

    def git(*args: str) -> "subprocess.CompletedProcess[bytes]":
        return subprocess.run(["git", *args], cwd=str(root), capture_output=True,
                              timeout=60)

    listing = git("ls-tree", "-r", "--name-only", ref, "--", TOOLS_ROOT)
    if listing.returncode != 0:
        raise ShippedSetError([f"git ls-tree {ref}: "
                               f"{listing.stderr.decode('utf-8', 'replace').strip()}"])
    names = listing.stdout.decode("utf-8").split("\n")
    if SELF in names:
        return _run_own_rules(ref, root)
    cache: "dict[str, bytes | None]" = {}

    def read(rel: str) -> "bytes | None":
        if rel not in cache:
            blob = git("cat-file", "-p", f"{ref}:{rel}")
            cache[rel] = blob.stdout if blob.returncode == 0 else None
        return cache[rel]

    return compute(read, names)


def _run_own_rules(ref: str, root: Path) -> ShippedSet:
    """*ref*'s shipped set, printed by *ref*'s own copy of this module."""
    import io
    import tarfile
    import tempfile

    archive = subprocess.run(["git", "archive", "--format=tar", ref], cwd=str(root),
                             capture_output=True, timeout=300)
    if archive.returncode != 0:
        raise ShippedSetError([f"git archive {ref}: "
                               f"{archive.stderr.decode('utf-8', 'replace').strip()}"])
    with tempfile.TemporaryDirectory(prefix="shipped-set-") as tmp:
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
            tar.extractall(tmp, filter="data")
        run = subprocess.run(
            [sys.executable, os.path.join(tmp, SELF), "--root", tmp, "--why"],
            capture_output=True, timeout=120)
    if run.returncode != 0:
        raise ShippedSetError([f"{ref}:{SELF} exit {run.returncode}: "
                               f"{run.stderr.decode('utf-8', 'replace').strip()}"])
    reasons: "dict[str, str]" = {}
    for line in run.stdout.decode("utf-8").splitlines():
        path, sep, why = line.partition("\t")
        if not sep or not path:
            raise ShippedSetError([f"{ref}:{SELF} printed an unreadable line: {line!r}"])
        reasons[path] = why
    if not reasons:
        raise ShippedSetError([f"{ref}:{SELF} printed no files"])
    return ShippedSet(reasons)


def main(argv: "list[str] | None" = None) -> int:
    parser = ToolArgumentParser(
        description="Print the files the da-tools image ships (repo-relative).")
    parser.add_argument("--root", type=Path, default=None,
                        help="checkout to compute it for (default: this one)")
    parser.add_argument("--why", action="store_true",
                        help="add a TAB and the reason each file ships")
    args = parser.parse_args(argv)
    try:
        shipped = compute_tree(args.root)
    except ShippedSetError as exc:
        print("ERROR: cannot compute the da-tools shipped set:", file=sys.stderr)
        for problem in exc.problems:
            print(f"  {problem}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    for path in shipped.files:
        print(f"{path}\t{shipped.reasons[path]}" if args.why else path)
    return 0


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
