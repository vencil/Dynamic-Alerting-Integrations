"""check_docs_site_loads.py: the built docs site loads no third-party file unpinned (#4918).

The checker runs on a real build inside scripts/tools/lint/mkdocs_strict_check.sh
(docs-ci, `make lint-docs-mkdocs`, the pre-push mkdocs guard). These build small
sites by hand to pin each rule, and check that the strict check runs it on the
directory mkdocs writes.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

import check_docs_site_loads as c

REPO = Path(__file__).resolve().parents[2]
CHECKER = REPO / "scripts" / "tools" / "lint" / "check_docs_site_loads.py"
STRICT = REPO / "scripts" / "tools" / "lint" / "mkdocs_strict_check.sh"

MERMAID = ('<script src="https://cdn.jsdelivr.net/npm/mermaid@12.4.1/dist/mermaid.min.js" '
           'integrity="sha384-' + "A" * 64 + '" crossorigin="anonymous"></script>')
STUB = '<script id="mermaid-fallback-stub">window.mermaid = window.mermaid || {};</script>'
PAGE = f'<html><head><link rel="canonical" href="https://x.example/"></head><body>{MERMAID}\n  {STUB}</body></html>'
# What the pinned Material bundle names, one of each.
THEME_JS = 'fetch(`https://api.github.com/repos/x`);load("https://unpkg.com/mermaid@11/dist/m.js");'


def _site(tmp_path: Path, pages: dict[str, str] | None = None, js: str = THEME_JS) -> Path:
    site = tmp_path / "site"
    for rel, text in (pages if pages is not None else {"index.html": PAGE}).items():
        (site / rel).parent.mkdir(parents=True, exist_ok=True)
        (site / rel).write_text(text, encoding="utf-8")
    (site / "assets" / "javascripts").mkdir(parents=True, exist_ok=True)
    (site / "assets" / "javascripts" / "bundle.min.js").write_text(js, encoding="utf-8")
    return site


def test_a_clean_site_passes(tmp_path: Path) -> None:
    assert c.check_site(_site(tmp_path)) == []


@pytest.mark.parametrize("head", [
    # theme.font: the stylesheet and the preconnect Material writes.
    '<link href="https://fonts.googleapis.com/css?family=Roboto" rel="stylesheet">',
    '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>',
    # extra.polyfills: a script with no hash.
    '<script src="https://polyfill.example/v3/polyfill.min.js"></script>',
    # A link whose rel is not only canonical/alternate loads something.
    '<link rel="alternate icon" href="https://x.example/f.ico">',
])
def test_an_unpinned_external_load_on_a_page_fails(tmp_path: Path, head: str) -> None:
    site = _site(tmp_path, {"index.html": PAGE, "en/a/index.html": PAGE.replace("<head>", "<head>" + head)})
    findings = c.check_site(site)
    assert findings and all(f.startswith("en/a/index.html: ") for f in findings), findings


@pytest.mark.parametrize("page", [
    PAGE.replace(STUB, ""),
    PAGE.replace(STUB, '<script>window.mermaid = {};</script>'),
    PAGE.replace(STUB, '<script id="mermaid-fallback-stub-x"></script>'),
    # Something between them: the stub must follow the script directly.
    PAGE.replace(STUB, '<script src="assets/x.js"></script>' + STUB),
    # A diagram with no pinned script: Material would load mermaid from unpkg.
    '<html><body><pre class="mermaid">graph TD; a--&gt;b</pre></body></html>',
])
def test_a_page_without_the_stub_after_mermaid_fails(tmp_path: Path, page: str) -> None:
    findings = c.check_site(_site(tmp_path, {"index.html": PAGE, "404.html": page}))
    assert findings and all(f.startswith("404.html: ") for f in findings), findings


# What Material 9.7.7 writes for extra.analytics
# (partials/integrations/analytics/google.html, trimmed): an inline script that
# builds the googletagmanager <script> at run time, so no tag names the URL.
# The Python Tests job does not install Material; the real build is what the
# strict check reads, so this only has to keep the shape.
MATERIAL_ANALYTICS = (
    '<script id="__analytics">function __md_analytics(){function e(){dataLayer.push(arguments)}'
    'window.dataLayer=window.dataLayer||[],e("js",new Date),e("config","G-X");'
    'var t=document.createElement("script");t.async=!0,'
    't.src="https://www.googletagmanager.com/gtag/js?id=G-X",'
    'document.getElementById("__analytics").insertAdjacentElement("afterEnd",t)}</script>'
)


@pytest.mark.parametrize("inline", [
    pytest.param(MATERIAL_ANALYTICS, id="material-analytics"),
    '<script>var s=document.createElement("script");s.src="https://cdn.example.com/x.js"</script>',
    "<script type='module'>import x from 'https://esm.example/x.js'</script>",
])
def test_an_inline_script_that_names_a_host_fails(tmp_path: Path, inline: str) -> None:
    site = _site(tmp_path, {"index.html": PAGE, "a/index.html": PAGE.replace("</body>", inline + "</body>")})
    findings = c.check_site(site)
    assert findings and all(f.startswith("a/index.html: an inline script names ") for f in findings), findings


@pytest.mark.parametrize("end", ["</script >", "</SCRIPT\t\n bar>", "</script/>"])
def test_any_end_tag_the_parser_accepts_ends_the_script(tmp_path: Path, end: str) -> None:
    # The inline script ends at this end tag, as in a browser: the URL after it
    # is page text, and the stub right after the mermaid script is found.
    inline = f'<script>var a=1;{end}<p>"https://text.example/"</p>'
    page = PAGE.replace(f"{MERMAID}", MERMAID.replace("</script>", end)).replace("</body>", inline + "</body>")
    assert c.check_site(_site(tmp_path, {"index.html": page})) == []


def test_an_icon_shortcode_left_as_text_fails(tmp_path: Path) -> None:
    page = PAGE.replace("</body>", "<li><strong>:material-rocket: Engineer</strong></li></body>")
    assert c.check_site(_site(tmp_path, {"index.html": page})) == [
        "index.html: :material-rocket: is shown as text, not drawn as an icon"]


@pytest.mark.parametrize("body", [
    '<span class="twemoji"><svg viewBox="0 0 24 24"><path d="M1 1"/></svg></span>',
    "<p>Write <code>:material-rocket:</code></p>",
    "<p>10:30: a time, and a:b-c: text</p>",
])
def test_a_drawn_or_quoted_icon_passes(tmp_path: Path, body: str) -> None:
    assert c.check_site(_site(tmp_path, {"index.html": PAGE.replace("</body>", body + "</body>")})) == []


def test_an_inline_script_naming_no_host_passes(tmp_path: Path) -> None:
    page = PAGE.replace("</body>", '<script>var p="/assets/x"; // https://not-a-literal.example</script></body>')
    assert c.check_site(_site(tmp_path, {"index.html": page})) == []


def test_a_page_with_neither_mermaid_nor_a_diagram_needs_no_stub(tmp_path: Path) -> None:
    assert c.check_site(_site(tmp_path, {"index.html": PAGE, "assets/jsx-loader.html": "<html></html>"})) == []


@pytest.mark.parametrize("js, expected", [
    (THEME_JS + 'x="https://cdn.example.com/y.js";', ["the theme names cdn.example.com"]),
    ('fetch(`https://api.github.com/x`);', ["THEME_HOSTS lists unpkg.com, which the theme no longer names"]),
])
def test_the_theme_names_exactly_the_listed_hosts(tmp_path: Path, js: str, expected: list[str]) -> None:
    findings = c.check_site(_site(tmp_path, js=js))
    assert len(findings) == len(expected) and all(e in f for e, f in zip(expected, findings)), findings


def test_a_url_in_a_comment_or_mid_string_is_not_a_theme_host(tmp_path: Path) -> None:
    f = tmp_path / "b.js"
    f.write_text("/*! clipboard.js https://clipboardjs.com/ */ console.warn(`see https://bit.ly/x`);", encoding="utf-8")
    assert c.theme_hosts([f]) == set()


@pytest.mark.parametrize("pages, js", [({}, THEME_JS), ({"index.html": PAGE}, None)])
def test_a_directory_that_is_not_a_built_site_is_refused(tmp_path: Path, pages: dict, js: str | None) -> None:
    site = _site(tmp_path, pages)
    if js is None:
        (site / "assets" / "javascripts" / "bundle.min.js").unlink()
    with pytest.raises(FileNotFoundError):
        c.check_site(site)


@pytest.mark.parametrize("pages, rc", [({"index.html": PAGE}, 0), ({"index.html": PAGE.replace(STUB, "")}, 1)])
def test_the_command_exit_code(tmp_path: Path, pages: dict, rc: int) -> None:
    run = subprocess.run([sys.executable, str(CHECKER), str(_site(tmp_path, pages))],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == rc, run.stdout + run.stderr


def test_the_command_refuses_a_missing_site(tmp_path: Path) -> None:
    run = subprocess.run([sys.executable, str(CHECKER), str(tmp_path / "nope")],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 2, run.stdout + run.stderr


def test_the_strict_check_runs_it_on_the_site_mkdocs_writes() -> None:
    cfg = yaml.load((REPO / "mkdocs.yml").read_text(encoding="utf-8"), Loader=_AnyTag)
    # No site_dir: mkdocs writes ./site, where the strict check points the checker.
    assert "site_dir" not in cfg
    lines = [ln.strip() for ln in STRICT.read_text(encoding="utf-8").splitlines()]
    assert "python3 scripts/tools/lint/check_docs_site_loads.py site || SITE_LOADS_RC=$?" in lines


class _AnyTag(yaml.SafeLoader):
    """mkdocs.yml uses !!python/name: tags; read them as plain values."""


_AnyTag.add_multi_constructor("", lambda loader, suffix, node: None)
