"""lint_html_doc_links.py: links in the Hub, the loader and the portal source.

Two of the Hub's links (``../getting-started/``, ``../scenarios/``) and every
"next step" link of the platform demo were 404 on the live site while this
lint passed: it judged how a link was written, not whether its target exists,
and it did not read the tools.
"""
from __future__ import annotations

import pytest

import lint_html_doc_links as lint

SITE = lint.site_url()
BLOB = lint.REPO_BLOB


def _rules(line: str) -> list[str]:
    found = [r for m in lint._ATTR_RE.finditer(line) for r, _ in lint._check_target(m.group(1))]
    return found + [r for r, _, _ in lint._check_urls(line, SITE)]


@pytest.mark.parametrize("line, rule", [
    ('<a href="../getting-started/">', "R5"),
    ('<a href="../architecture-and-design/">', "R5"),
    ('<a href="../../getting-started/" className="x">', "R1"),
    ('<a href="/docs/scenarios/" className="x">', "R3"),
    (f'<a href="{SITE}getting-started/">', "R6"),
    (f'<a href="{SITE}en/no-such-page/">', "R6"),
    (f'<a href="{BLOB}docs/no-such-page.md">', "R6"),
    ("<a href={`${REPO_BASE}/docs/no-such-page.md`}>", "R6"),
    ("<a href={`${REPO_BASE}/${t('docs/glossary.md', 'docs/no-such.en.md')}`}>", "R6"),
    ("<li>{t('詳見: docs/no-such.md', 'See: the guide')}</li>", "R6"),
    ("  doc: 'docs/no-such.md',", "R6"),
])
def test_a_dead_link_is_refused(line: str, rule: str) -> None:
    assert _rules(line) == [rule]


@pytest.mark.parametrize("line", [
    f'<a href="{SITE}">',
    f'<a href="{SITE}architecture-and-design/#top">',
    f'<a href="{SITE}en/cli-reference/">',
    f'<a href="{SITE}adr/">',
    f'<a href="{SITE}rule-packs/ALERT-REFERENCE/">',
    f'<a href="{SITE}assets/jsx-loader.html?component=wizard">',
    f'<a href="{BLOB}try-local/README.md">',
    "<a href={`${REPO_BASE}/${t('docs/glossary.md', 'docs/glossary.en.md')}`}>",
    "<a href={`${REPO_BASE}/rule-packs/rule-pack-${pack}.yaml`}>",
    '<a href="../interactive/index.html">',
    '<a href="../assets/jsx-loader.html?component=tenant-manager">',
    '<a href="./">',
    '<a href="">',
])
def test_a_live_link_passes(line: str) -> None:
    assert _rules(line) == []


def test_theme_templates_are_not_pages() -> None:
    files = {f.relative_to(lint.DOCS_ROOT).as_posix() for f in lint.collect_html_files()}
    assert "interactive/index.html" in files
    assert not [f for f in files if f.startswith("overrides/")]


def test_the_real_tree_is_read_and_clean() -> None:
    sources = lint.collect_portal_sources()
    assert len(sources) > 100, "the portal source moved: re-point collect_portal_sources()"
    files = lint.collect_html_files() + sources
    assert [v for f in files for v in lint.scan_file(f, SITE)] == []
