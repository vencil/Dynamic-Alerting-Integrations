"""_lib_toolcount.py — Which files under scripts/tools/ are tools.

One predicate and one scan, shared by `generate_tool_map` (writes
docs/internal/tool-map.md) and `validate_docs_versions` (requires every
tool to be listed there). They used to carry private copies that drifted
apart (#1511). No document states how many tools there are; nothing here
counts for publication.

Scope: the repo root of `scripts/tools/` plus the subdirectories in
`COUNT_SUBDIRS`, each read flat.

⛔ Do not derive the subdirectory tuple with `rglob`: `dx/custom_alerts/`
is a package (`__init__.py`, no `main()` in any module) — library code, not
tools. `test_a_new_tool_subdirectory_cannot_be_dropped_in_silence` goes red
when a new non-package subdirectory appears without the tuple being updated.

⚠️ Classifying a directory as library code by its `__init__.py` is this
repo's own convention, not a proof: a package directory that really does
hold tools passes in silence.

#1541 settled the file boundary: a name starting with `_` is a helper, not
a tool — `_lib*` at the root and `_grar_*`, `_version_patterns` style
helpers inside the subdirectories alike. `verify_diff_rules.yaml`
(「子目錄共用 helper」) and `tests/shared/test_tool_exit_codes.py` draw the
same line.

`scripts/tools/lint/_shipped_set.py` declares its own subdirectory tuple
(`MODULE_DIRS`) for a different question (which directories an import in a
shipped da-tools module can resolve into); do not unify the two.
"""
from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Tuple

# A file whose name starts with this is a helper, not a tool (#1541). It
# also covers `__init__.py` and `__pycache__`.
HELPER_PREFIX = "_"

# The subdirectories the scan covers, in the order the tool map lists them.
COUNT_SUBDIRS: Tuple[str, ...] = ("ops", "dx", "lint")


def is_tool_file(path: Path) -> bool:
    """Whether one path is a Python tool rather than a helper module.

    ⚠️ Suffix compared case-insensitively (#1541): Windows' `glob("*.py")`
    hands back `B.PY`, Linux's does not, so a case-sensitive test made the
    same tree count differently per platform.
    """
    return (path.suffix.lower() == ".py"
            and not path.name.startswith(HELPER_PREFIX))


def _child_dir(root: Path, name: str) -> Optional[Path]:
    """`root/name`, matched case-insensitively; None if absent.

    `Path.is_dir()` follows the filesystem, so `OPS/` satisfied "ops" on
    Windows and not on Linux — two answers for one tree (#1541).
    """
    for child in root.iterdir():
        if child.is_dir() and child.name.lower() == name.lower():
            return child
    return None


def _py_files(directory: Path) -> List[Path]:
    """Tool files directly in *directory*, sorted by name. Not `glob("*.py")`:
    that is case-sensitive on Linux only."""
    return sorted((f for f in directory.iterdir()
                   if f.is_file() and is_tool_file(f)), key=lambda f: f.name)


def tool_map_scope(tools_root: Path) -> List[Tuple[Optional[str], Path]]:
    """Every tool docs/internal/tool-map.md inventories, with its subdirectory.

    Returns ``[(subdir_or_None, path), ...]``: the `COUNT_SUBDIRS` in order,
    each sorted by name, then the root's tools tagged ``None``. Duplicates in
    `COUNT_SUBDIRS` are collapsed, so a repeated name lists nothing twice.
    """
    found: List[Tuple[Optional[str], Path]] = []
    if not tools_root.is_dir():
        return found
    for subdir in dict.fromkeys(COUNT_SUBDIRS):
        directory = _child_dir(tools_root, subdir)
        if directory is not None:
            found.extend((subdir, f) for f in _py_files(directory))
    found.extend((None, f) for f in _py_files(tools_root))
    return found


def is_helper_file(path: Path) -> bool:
    """The other half of the partition: a `_`-prefixed module, not a dunder.

    `generate_tool_map` lists these in its shared-helper section, so a file
    in scope is always exactly one of tool or helper and never neither.
    """
    return (path.suffix.lower() == ".py"
            and path.name.startswith(HELPER_PREFIX)
            and not path.name.startswith("__"))


def helper_scope(tools_root: Path) -> List[Tuple[Optional[str], Path]]:
    """Helper modules in the same directories `tool_map_scope` walks."""
    found: List[Tuple[Optional[str], Path]] = []
    if not tools_root.is_dir():
        return found
    dirs = [(None, tools_root)] + [
        (sub, d) for sub in dict.fromkeys(COUNT_SUBDIRS)
        for d in [_child_dir(tools_root, sub)] if d is not None]
    for subdir, directory in dirs:
        found.extend((subdir, f) for f in sorted(
            (f for f in directory.iterdir()
             if f.is_file() and is_helper_file(f)), key=lambda f: f.name))
    return found
