"""test_portal_common_readme.py — the _common/ README describes the directory it sits in (#4783).

The README used to carry a full file tree and rules nothing enforced; both
drifted (subdirectories and files missing, a rule half the files broke).
It now has one table row per subdirectory and names files only in passing.
This test keeps both true:

* the table's subdirectories are exactly the directory's subdirectories;
* every ``<subdir>/<file>`` the README names in backticks exists.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_COMMON = _REPO / "tools" / "portal" / "src" / "interactive" / "tools" / "_common"
_README = _COMMON / "README.md"
_ROW = re.compile(r"^\|\s*`([a-z0-9_-]+)/`\s*\|", re.M)


def table_subdirs(text: str) -> list[str]:
    section = text.split("## What lives here", 1)
    assert len(section) == 2, "README has no '## What lives here' section"
    return _ROW.findall(section[1].split("\n## ", 1)[0])


def named_files(text: str, subdirs: list[str]) -> list[str]:
    """Backticked paths starting with one of the subdirectories."""
    return sorted({m for m in re.findall(r"`([a-z0-9_-]+/[^`\s]+\.[a-z]+)`", text)
                   if m.split("/", 1)[0] in subdirs})


def test_the_table_lists_every_subdirectory_and_no_other() -> None:
    listed = table_subdirs(_README.read_text(encoding="utf-8"))
    on_disk = sorted(p.name for p in _COMMON.iterdir() if p.is_dir())
    assert listed, "the README table lists no subdirectory"
    assert len(listed) == len(set(listed)), f"a subdirectory is listed twice: {listed}"
    assert sorted(listed) == on_disk, (
        f"_common/README.md lists {sorted(listed)}, the directory holds {on_disk}: "
        "add or remove the table row")


def test_every_file_the_readme_names_exists() -> None:
    text = _README.read_text(encoding="utf-8")
    names = named_files(text, table_subdirs(text))
    assert names, "the README names no file: this check reads nothing"
    missing = [n for n in names if not (_COMMON / n).is_file()]
    assert not missing, f"_common/README.md names files that do not exist: {missing}"


@pytest.mark.parametrize("text, expected", [
    ("## What lives here\n| `a/` | x |\n| `b/` | y |\n## Rules\n| `c/` | z |\n", ["a", "b"]),
    ("## What lives here\n\n| Subdirectory | What |\n|---|---|\n| `hooks/` | h |\n", ["hooks"]),
])
def test_table_parsing(text: str, expected: list[str]) -> None:
    assert table_subdirs(text) == expected
