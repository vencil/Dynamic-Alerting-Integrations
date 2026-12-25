"""The README directory tables name every top-level directory (#5021 follow-up).

The tables are what a newcomer reads to find their way, and nothing compared
them with the tree: they listed `tests/scenarios/`, long gone, and none of
`tools/`, `make/`, `toolchain/`, `try-local/` or `changelog.d/`. That a row's
link resolves is `check_doc_links.py`'s job; this is the other direction.
Dot-directories are tool configuration and are not listed.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_ROW_LINK = re.compile(r"\[`([^`/]+)/`\]\(\1/\)")


def _top_level_dirs() -> set[str]:
    out = subprocess.run(["git", "ls-tree", "-d", "--name-only", "HEAD"], cwd=REPO_ROOT,
                         capture_output=True, text=True, encoding="utf-8", check=True,
                         timeout=60).stdout
    return {d for d in out.splitlines() if not d.startswith(".")}


def _listed(text: str) -> set[str]:
    """The directories linked from a table row's first cell."""
    return {name for line in text.splitlines() if line.startswith("| [`")
            for name in _ROW_LINK.findall(line.split(" | ", 1)[0])}


@pytest.mark.parametrize("readme", ["README.md", "README.en.md"])
def test_every_top_level_directory_has_a_row(readme):
    dirs = _top_level_dirs()
    assert "components" in dirs, "git listed no source tree: the comparison would be vacuous"
    missing = dirs - _listed((REPO_ROOT / readme).read_text(encoding="utf-8"))
    assert not missing, f"{readme}: no row in the directory table for {sorted(missing)}"


def test_a_missing_row_is_noticed():
    assert _listed("| [`a/`](a/)、[`b/`](b/) | see [`c/`](c/) | x |\n[`d/`](d/)\n") == {"a", "b"}
