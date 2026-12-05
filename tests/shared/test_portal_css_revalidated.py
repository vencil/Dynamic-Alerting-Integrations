"""test_portal_css_revalidated.py — the portal's tailwind.css is revalidated, not cached as immutable.

`tools/portal/build.mjs` writes the Tailwind CSS to one fixed name,
`/assets/dist/tailwind.css` (ADR-015). Every nginx that serves the portal
caches `*.css` for 7 days (the image's and tenant-api's as `immutable`), so
without its own location an upgraded deployment would pair new tool bundles
with a week-old stylesheet: classes the new bundles use would have no CSS.
Each config therefore gives that exact path `expires -1` (Cache-Control:
no-cache; nginx sends an ETag, so an unchanged file is a 304).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_CSS_URL = "/assets/dist/tailwind.css"
_CONFIGS = [
    _REPO / "components" / "da-portal" / "nginx.conf",          # the da-portal image
    _REPO / "helm" / "da-portal" / "templates" / "configmap-nginx.yaml",
    _REPO / "helm" / "tenant-api" / "templates" / "_helpers.tpl",  # the logged-in portal
]


def _block(text: str, start: int) -> str:
    """The body of the `{ … }` block whose `{` is the first one at or after *start*."""
    i = text.index("{", start)
    depth = 0
    for j in range(i, len(text)):
        depth += {"{": 1, "}": -1}.get(text[j], 0)
        if depth == 0:
            return text[i + 1:j]
    raise AssertionError("unbalanced braces")


@pytest.mark.parametrize("conf", _CONFIGS, ids=lambda p: str(p.relative_to(_REPO)))
def test_tailwind_css_has_a_revalidating_exact_location(conf: Path) -> None:
    text = conf.read_text(encoding="utf-8")
    hits = [m.start() for m in re.finditer(r"location\s*=\s*" + re.escape(_CSS_URL) + r"\s*\{", text)]
    assert len(hits) == 1, f"{conf.relative_to(_REPO)}: expected one `location = {_CSS_URL}`, found {len(hits)}"
    body = _block(text, hits[0])
    directives = [line.strip() for line in body.splitlines() if line.strip() and not line.strip().startswith("#")]
    assert "expires -1;" in directives, f"{conf.relative_to(_REPO)}: {_CSS_URL} is not `expires -1`: {directives}"
    assert not any("immutable" in d or re.match(r"expires\s+\d", d) for d in directives), directives


def test_the_loader_links_the_path_the_configs_revalidate() -> None:
    """The loader lives at /assets/jsx-loader.html; its link must resolve to
    the exact path the locations above name, or they guard a different URL."""
    html = (_REPO / "docs" / "assets" / "jsx-loader.html").read_text(encoding="utf-8")
    hrefs = re.findall(r'<link rel="stylesheet" href="([^"]*tailwind[^"]*)">', html)
    assert len(hrefs) == 1, hrefs
    resolved = str(Path("/assets") / hrefs[0]).replace("\\", "/")
    resolved = re.sub(r"/[^/]+/\.\./", "/", resolved)
    assert resolved == _CSS_URL, f"the loader links {hrefs[0]} ({resolved}), the configs guard {_CSS_URL}"
