"""No mkdocs nav entry points under docs/internal/ (#4457).

The codename lints leave ``docs/internal/**`` unscanned (MARKDOWN_EXCLUDES in
scripts/tools/lint/check_codename_leak.py) on one premise: an internal page is
built, so links to it resolve, but the public site never offers it to a
reader in its nav. ``not_in_nav: internal/`` does not keep a page out of the
nav, and mkdocs does not warn when the two overlap, so this test is what
holds the premise.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
MKDOCS_YML = REPO_ROOT / "mkdocs.yml"


class _Loader(yaml.SafeLoader):
    """SafeLoader that reads mkdocs.yml's python tags (``!!python/name:``)
    and ``!ENV`` as plain values instead of refusing them: only ``nav`` is
    read here."""


_Loader.add_multi_constructor("tag:yaml.org,2002:python/", lambda _l, _s, _n: None)
_Loader.add_multi_constructor("!", lambda _l, _s, _n: None)


def nav_paths(nav) -> list[str]:
    """Every page path in a mkdocs nav, at any depth (a ``title: path`` item,
    a bare path, or a section's list)."""
    out: list[str] = []
    stack = [nav]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, dict):
            stack.extend(item.values())
    return out


def internal_entries(nav) -> list[str]:
    """The nav paths that resolve under docs_dir's ``internal/`` (an external
    URL is not a page of the site)."""
    out = []
    for p in nav_paths(nav):
        if "://" in p:
            continue
        parts = [s for s in p.replace("\\", "/").split("/") if s not in ("", ".")]
        if parts and parts[0] == "internal":
            out.append(p)
    return sorted(out)


def _nav():
    cfg = yaml.load(MKDOCS_YML.read_text(encoding="utf-8"), Loader=_Loader)  # noqa: S506
    assert isinstance(cfg, dict) and cfg.get("nav"), "mkdocs.yml has no nav: the guard read nothing"
    return cfg["nav"]


def test_no_nav_entry_points_under_internal():
    nav = _nav()
    assert len(nav_paths(nav)) > 50, "the nav parse found almost no pages: the reader broke"
    assert internal_entries(nav) == [], (
        "docs/internal/** must stay out of the public nav (the codename lints "
        f"do not scan it): {internal_entries(nav)}")


@pytest.mark.parametrize("nav,hit", [
    ([{"A": [{"B": "internal/x.md"}]}], ["internal/x.md"]),
    (["internal/y.md"], ["internal/y.md"]),
    ([{"A": "./internal/z.md"}], ["./internal/z.md"]),
    ([{"A": "scenarios/a.md"}, {"B": "https://example.com/internal/x"}], []),
    ([{"A": "internalx/a.md"}], []),
])
def test_the_guard_reads_every_shape_of_nav_entry(nav, hit):
    assert internal_entries(nav) == hit
