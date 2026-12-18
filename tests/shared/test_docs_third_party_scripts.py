"""The docs site loads third-party scripts only pinned and hash-checked (#4868 P2).

mermaid used to load from ``cdn.jsdelivr.net/npm/mermaid/dist/...`` with no
version and no integrity hash, through mkdocs.yml ``extra_javascript``:
whatever the CDN served as "latest" ran on every page (it moved from 11 to 12
unnoticed). Now:

* mkdocs.yml ``extra_javascript`` / ``extra_css`` name no other origin:
  MkDocs cannot put an ``integrity`` attribute on those tags.
* Every tag that loads a script or stylesheet from another origin, in the
  theme overrides (docs/overrides/) or in any page source under docs/, names
  an exact version (``@X.Y.Z/`` in the path), an SRI hash and
  ``crossorigin="anonymous"``, so the browser refuses a file that is not the
  one pinned. No stylesheet under docs/ imports from another origin.
* The version is written once, in docs/overrides/main.html, and
  docs/internal/toolchain-versions.md names that file as its SSOT; the
  fallback stub follows the script there (#4918).

These read the sources. What the theme writes into each page (Google Fonts,
polyfills, analytics) and the stub on every built page are checked on the
built site by scripts/tools/lint/check_docs_site_loads.py, which
mkdocs_strict_check.sh runs (tests/shared/test_docs_site_loads.py).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from _tree import repo_files
from check_docs_site_loads import external_loads, problems, stub_problems

REPO = Path(__file__).resolve().parents[2]
MKDOCS = REPO / "mkdocs.yml"
OVERRIDES = REPO / "docs" / "overrides"
MAIN = OVERRIDES / "main.html"
TOOLCHAIN = REPO / "docs" / "internal" / "toolchain-versions.md"
_CSS_EXTERNAL = re.compile(r"""(?:@import\s+|url\(\s*)["']?\s*(?:[a-z][a-z0-9+.-]*:)?//""", re.I)
_EXTERNAL = re.compile(r"^(?:[a-z][a-z0-9+.-]*:)?//", re.I)


class _AnyTag(yaml.SafeLoader):
    """mkdocs.yml uses !!python/name: tags; read them as plain values."""


_AnyTag.add_multi_constructor("", lambda loader, suffix, node: None)


def _mkdocs() -> dict:
    return yaml.load(MKDOCS.read_text(encoding="utf-8"), Loader=_AnyTag)


def _entry_path(entry: object) -> str:
    return entry.get("path", "") if isinstance(entry, dict) else str(entry)


def _sources(*suffixes: str) -> list[Path]:
    """Files under docs/ that git tracks or would track: not a local build's
    output (docs/assets/dist/ is ignored) or a stray copy."""
    docs = REPO / "docs"
    return sorted(p for p in repo_files(*suffixes) if p.is_relative_to(docs))


def _page_sources() -> list[Path]:
    return _sources(".html", ".md")


def external_imports(paths: list[Path]) -> list[Path]:
    """Stylesheets that import or reference a file on another origin."""
    return [p for p in paths if _CSS_EXTERNAL.search(p.read_text(encoding="utf-8", errors="replace"))]


def test_mkdocs_yml_loads_nothing_from_another_origin() -> None:
    cfg = _mkdocs()
    hits = [
        f"{key}: {_entry_path(e)}"
        for key in ("extra_javascript", "extra_css")
        for e in cfg.get(key) or []
        if _EXTERNAL.match(_entry_path(e).strip())
    ]
    assert not hits, "load these from docs/overrides/ with an integrity hash instead:\n  " + "\n  ".join(hits)


def test_the_theme_override_is_the_one_mkdocs_uses() -> None:
    assert (REPO / _mkdocs()["theme"]["custom_dir"]).resolve() == OVERRIDES.resolve()


def test_every_external_load_in_the_docs_is_pinned_and_hash_checked() -> None:
    bad = []
    for path in _page_sources():
        for load in external_loads(path.read_text(encoding="utf-8", errors="replace")):
            for why in problems(load):
                bad.append(f"{path.relative_to(REPO)}: {load['_url']}: {why}")
    assert not bad, "\n  ".join(["external loads not pinned:"] + bad)


def test_page_sources_include_markdown_and_the_override() -> None:
    names = {p.relative_to(REPO).as_posix() for p in _page_sources()}
    assert "docs/overrides/main.html" in names and "docs/index.md" in names


def test_no_stylesheet_imports_from_another_origin() -> None:
    bad = [str(p.relative_to(REPO)) for p in external_imports(_sources(".css"))]
    assert not bad, "a stylesheet cannot carry an integrity hash for what it imports:\n  " + "\n  ".join(bad)


@pytest.mark.parametrize("css", ['@import url("https://x.example/a.css");', "@import '//x.example/a.css';",
                                 "body { background: URL( https://x.example/a.png ) }"])
def test_css_external_shapes(css: str) -> None:
    assert _CSS_EXTERNAL.search(css)


def test_css_same_origin_is_fine() -> None:
    assert not _CSS_EXTERNAL.search('@import "base.css"; a { background: url(img/a.png) }')


def test_external_imports_reads_the_files(tmp_path: Path) -> None:
    bad, good = tmp_path / "bad.css", tmp_path / "good.css"
    bad.write_text('@import url("https://x.example/a.css");', encoding="utf-8")
    good.write_text('@import "base.css";', encoding="utf-8")
    assert external_imports([bad, good]) == [bad]


def test_mermaid_is_loaded_pinned_once() -> None:
    loads = [ld for ld in external_loads(MAIN.read_text(encoding="utf-8")) if "/mermaid@" in ld["_url"]]
    assert len(loads) == 1, loads
    assert problems(loads[0]) == []


# Runs the stub as the browser would after the mermaid script: Material's
# bundle loads mermaid@11 from unpkg when `typeof mermaid == "undefined" ||
# mermaid instanceof Element` (an element with id="mermaid" is window.mermaid),
# and otherwise calls only mermaid.initialize() and mermaid.render().
_STUB_RUN = r'''
const vm = require("vm");
const stub = require("fs").readFileSync(0, "utf8");
class Element {}
const real = { initialize() {}, render() { return Promise.resolve("ok"); } };
const cases = { undefined: undefined, element: new Element(), loaded: real };
(async () => {
  const out = {};
  for (const [name, value] of Object.entries(cases)) {
    const win = { Element, Promise, Error };
    if (value !== undefined) win.mermaid = value;
    win.window = win;
    vm.runInNewContext(stub, win);
    const m = win.mermaid;
    const fallback = typeof m == "undefined" || m instanceof Element;
    let rendered;
    try { await m.render("x", "graph TD"); rendered = "resolved"; } catch (e) { rendered = "rejected"; }
    out[name] = { fallback, kept: m === value, init: typeof m.initialize, rendered };
  }
  console.log(JSON.stringify(out));
})();
'''


def test_the_stub_stops_the_fallback_and_rejects_render() -> None:
    node = shutil.which("node")
    if node is None:
        if os.environ.get("VIBE_REQUIRE_NODE") == "1":
            pytest.fail("VIBE_REQUIRE_NODE=1 but no `node` on PATH: the stub was never run")
        pytest.skip("node is not installed")
    m = re.search(r'<script id="mermaid-fallback-stub">(.*?)</script>', MAIN.read_text(encoding="utf-8"), re.S)
    assert m, "docs/overrides/main.html has no mermaid-fallback-stub script"
    run = subprocess.run([node, "-e", _STUB_RUN], input=m.group(1), capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    got = json.loads(run.stdout)
    for name in ("undefined", "element"):
        # Material sees mermaid as loaded, so it never takes the unpkg fallback,
        # and the diagrams stay as source.
        assert got[name] == {"fallback": False, "kept": False, "init": "function",
                             "rendered": "rejected"}, (name, got)
    # A mermaid that did load is left alone.
    assert got["loaded"] == {"fallback": False, "kept": True, "init": "function",
                             "rendered": "resolved"}, got


def test_the_override_puts_the_fallback_stub_right_after_mermaid() -> None:
    assert stub_problems(MAIN.read_text(encoding="utf-8")) == []


def test_toolchain_versions_names_the_ssot() -> None:
    rows = [ln for ln in TOOLCHAIN.read_text(encoding="utf-8").splitlines()
            if ln.startswith("|") and "mermaid" in ln.lower() and "docs/overrides/main.html" in ln]
    assert rows, "toolchain-versions.md needs a mermaid row naming docs/overrides/main.html as the SSOT"


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ('<script src="https://cdn.jsdelivr.net/npm/mermaid/dist/mermaid.min.js"></script>',
         ["no exact @X.Y.Z version in the URL", "no sha256/384/512 integrity hash of the right length",
          'no crossorigin="anonymous"']),
        ('<script src="https://cdn.jsdelivr.net/npm/mermaid@12/dist/m.js" integrity="sha384-'
         + "A" * 64 + '" crossorigin="anonymous"></script>', ["no exact @X.Y.Z version in the URL"]),
        ('<script src="//cdn.example/x@1.2.3/x.js" integrity="sha384-short" crossorigin="anonymous">',
         ["no sha256/384/512 integrity hash of the right length"]),
        ("<link rel='stylesheet' href='https://cdn.example/x@1.2.3/x.css' integrity='sha256-"
         + "B" * 43 + "=' crossorigin='use-credentials'>", ['no crossorigin="anonymous"']),
        ('<script\n  src="https://cdn.example/x@1.2.3/x.js"\n  integrity="sha512-' + "C" * 86 + '=="\n'
         '  crossorigin="anonymous"></script>', []),
        ("<script src=https://cdn.example/x.js></script>",
         ["no exact @X.Y.Z version in the URL", "no sha256/384/512 integrity hash of the right length",
          'no crossorigin="anonymous"']),
        ('<script data-x="a>b" src="https://cdn.example/x.js"></script>',
         ["no exact @X.Y.Z version in the URL", "no sha256/384/512 integrity hash of the right length",
          'no crossorigin="anonymous"']),
        ('<script src="https://cdn.example/x.js?v=@1.2.3/" integrity="sha384-' + "A" * 64
         + '" crossorigin="anonymous"></script>', ["no exact @X.Y.Z version in the URL"]),
        ('<SCRIPT SRC=" https://cdn.example/x@1.2.3/x.js " INTEGRITY="sha384-' + "A" * 64
         + '" CROSSORIGIN="anonymous"></SCRIPT>', []),
        ('<LINK HREF="https://cdn.example/x.css" rel="stylesheet">',
         ["no exact @X.Y.Z version in the URL", "no sha256/384/512 integrity hash of the right length",
          'no crossorigin="anonymous"']),
    ],
)
def test_problems_shapes(tag: str, expected: list[str]) -> None:
    [load] = external_loads(tag)
    assert problems(load) == expected


@pytest.mark.parametrize("tag", ['<script src="assets/extra.js"></script>', '<link href="/assets/x.css">',
                                 '<script>var u = "https://x";</script>'])
def test_same_origin_and_inline_are_not_external(tag: str) -> None:
    assert external_loads(tag) == []
