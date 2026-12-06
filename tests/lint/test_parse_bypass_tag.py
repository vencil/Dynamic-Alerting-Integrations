"""Contract tests for the shared PR-body bypass parser (#4442).

``_lint_helpers.parse_bypass_tag`` is the one gate every class (b) lint's
``bypass-lint:`` escape goes through, so its looseness was every lint's
looseness. #4435's blind review called it directly and got a reason back for
four bodies no reviewer would read as a bypass (the table in #4442): the block
inside an HTML comment, an empty ``reason:`` followed by the next section,
the block quoted in a code fence, the tag in the middle of a word.

A regex that stripped comments and fences fixed those four and the next blind
review found more of the same kind on both sides (a fence "closed" by a line
CommonMark keeps as content, an indented code block, multi-line HTML
attributes, a link reference definition; and real blocks hidden after a
literal ``<!--``). A CommonMark token walk (markdown-it-py) closed those and
the next rounds found shapes where it and GitHub still disagreed (text joined
across ``<br>``, an unclosed ``<!--`` inside an HTML block, an unreferenced
footnote). Visibility is now read from GitHub's own renderer, cmark-gfm,
walked as HTML: the block must sit in a top-level ``<p>``. Every shape any
round measured is a row in REJECT or ACCEPT below, and every ACCEPT is
cross-checked against an independent visible-text walk of the same HTML.

The second half pins the documented list of registered lint-names
(lint-policy §4) to what the code passes to ``parse_bypass_tag``, and the
pre-commit hooks of those lints to the parser's dependency.
"""
from __future__ import annotations

import ast
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "tools" / "lint"))
sys.path.insert(0, str(REPO_ROOT / "tests"))

import _lint_helpers  # noqa: E402
from _lint_helpers import parse_bypass_tag, top_level_paragraph_lines  # noqa: E402
from _tree import repo_files  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _bypass_shapes import issue_table  # noqa: E402

REASON = "the fixture value is a documented test sentinel"
GOOD = f"bypass-lint: x\nreason: {REASON}\n"
LIVE_REASON = "inside fence on GitHub"   # the blind review's A1-A3 reason


# ---------------------------------------------------------------------------
# Must NOT bypass
# ---------------------------------------------------------------------------
REJECT = {
    **{f"issue-{k}": v for k, v in issue_table("x").items()},
    # round-2 blind review, blocking: lines CommonMark keeps INSIDE the fence
    "A1-indented-closer": f"```\n        ```\nbypass-lint: x\nreason: {LIVE_REASON}\n```\n",
    "A2-list-marker-closer": f"```\n- ```\nbypass-lint: x\nreason: {LIVE_REASON}\n```\n",
    "A3-tab-closer": f"```\n\t```\nbypass-lint: x\nreason: {LIVE_REASON}\n```\n",
    # round-2 blind review, non-blocking false accepts
    "indented-code-block": "Summary\n\n    bypass-lint: x\n    reason: an indented code block\n",
    "html-attribute": '<a title="\nbypass-lint: x\nreason: inside an attribute">t</a>\n',
    "img-alt": 'see <img alt="\nbypass-lint: x\nreason: alt text is not prose" src="a.png">\n',
    "link-reference-definition": "[//]: # (\nbypass-lint: x\nreason: a link reference definition\n)\n",
    "script-block": "<script>\nbypass-lint: x\nreason: inside a script block\n</script>\n",
    # round-1 shapes
    "unclosed-comment": "<!-- bypass-lint: x\nreason: never closed, GitHub hides the rest\n",
    "tilde-fence": "~~~\nbypass-lint: x\nreason: tilde fence\n~~~\n",
    "longer-fence": "````md\n```\n```\nbypass-lint: x\nreason: still inside the 4-tick fence\n````\n",
    "unclosed-fence": "```\nunclosed fence runs to the end\nbypass-lint: x\nreason: quoted\n",
    "list-nested-fence": "1. add this:\n    ```\n    bypass-lint: x\n    reason: example nested in a list\n    ```\n",
    "blank-reason": "bypass-lint: x\nreason:   \n",
    "gap-line": "bypass-lint: x\n\nreason: a blank line separates it from the tag\n",
    "one-line": "bypass-lint: x — one line form\n",
    # round 4 (CodeRabbit, reproduced): text must not be joined across a
    # token the reader does not see as part of the tag
    "tag-split-by-br": "bypass-<br>lint: x\nreason: fixture for test\n",
    "tag-split-by-image": "bypass-![x](y.png)lint: x\nreason: fixture for test\n",
    "tag-split-by-empty-link": "bypass-[](u)lint: x\nreason: fixture for test\n",
    "tag-split-by-span": "bypass-<span></span>lint: x\nreason: fixture for test\n",
    "tag-in-inline-code": "`bypass-lint: x`\nreason: fixture for test\n",
    "reason-label-split-by-br": "bypass-lint: x\nrea<br>son: fixture for test\n",
    "reason-not-at-line-start":"bypass-lint: x\nthe reason: this line does not start with reason:\n",
    # `reason:` must be the line's first visible token, not after a dropped one
    "reason-after-inline-html": "bypass-lint: x\n<span>see</span>reason: fixture for test\n",
    "reason-after-image": "bypass-lint: x\n![r](i.png)reason: fixture for test\n",
    # only TOP-LEVEL paragraphs count (lint-policy §4)
    "list-item": "- bypass-lint: x\n  reason: a list item is not a top-level paragraph\n",
    "blockquote": "> bypass-lint: x\n> reason: a quote is someone else's text\n",
    "table-cell": "| bypass-lint: x |\n| --- |\n| reason: in a table |\n",
    "strikethrough": "~~bypass-lint: x\nreason: struck out, reads as withdrawn~~\n",
    "setext-heading": "bypass-lint: x\nreason: the next line makes this a heading\n---\n",
    # placeholders (N3)
    "placeholder-zh": "bypass-lint: x\nreason: <理由>\n",
    "placeholder-helm": "bypass-lint: x\nreason: <>=30 words>\n",
    "placeholder-trailing-dot": "bypass-lint: x\nreason: <why>.\n",
    "placeholder-in-code": "bypass-lint: x\nreason: `<why this is legitimate>`\n",
    "placeholder-escaped-entity": "bypass-lint: x\nreason: &lt;why&gt;\n",
    # round-3 blind review (cmark-gfm + html5lib): GitHub hides these
    "B1-unclosed-comment-in-html-block":
        "<div><!--\n\nbypass-lint: x\nreason: hidden by comment\n\n</div>-->\n\nvisible tail\n",
    "B1-unclosed-attribute-quote":
        "<div title=\"\n\nbypass-lint: x\nreason: inside an attribute\n\n\"></div>\n",
    "B1-type7-block-then-comment": "<x-y>\n<!--\n\nbypass-lint: x\nreason: type 7 block + comment\n\n-->\n",
    "B2-unreferenced-footnote": "text\n\n[^1]: intro\nbypass-lint: x\nreason: in an unreferenced footnote\n",
    "referenced-footnote": "text[^1]\n\n[^1]: intro\nbypass-lint: x\nreason: in a footnote\n",
    "N3-div-hidden": "<div hidden>\n\nbypass-lint: x\nreason: in a hidden div\n\n</div>\n",
    "N3-span-hidden": "x <span hidden>\nbypass-lint: x\nreason: in a hidden span\n</span>\n",
    "N3-template": "<template>\n\nbypass-lint: x\nreason: in a template\n\n</template>\n",
    "N2-del-html": "x <del>\nbypass-lint: x\nreason: struck via html\n</del>\n",
    "N2-s-html": "<s>bypass-lint: x</s>\nreason: struck tag line\n",
    "N2-struck-reason": "bypass-lint: x\nreason: <del>struck reason</del>\n",
    "N1-zero-width-reason": "bypass-lint: x\nreason: ​⁠﻿\n",
    "N1-zero-width-entity": "bypass-lint: x\nreason: &#8203;&#x200D;\n",
    "N1-nbsp-only": "bypass-lint: x\nreason: &nbsp;\n",
    "N4-reason-before-tag": "reason: fixture for test\nbypass-lint: x\n",
    "pre-block-blank-lines": "<pre>\n\nbypass-lint: x\nreason: in a pre block\n\n</pre>\n",
    "textarea-tagfiltered": "<textarea>\n\nbypass-lint: x\nreason: in a textarea\n\n</textarea>\n",
    "noscript-wrapper": "<noscript>\n\nbypass-lint: x\nreason: in noscript\n\n</noscript>\n",
    "div-wrapper": "<div>\n\nbypass-lint: x\nreason: only details may wrap the paragraph\n\n</div>\n",
    "details-hidden": "<details hidden>\n\nbypass-lint: x\nreason: hidden details\n\n</details>\n",
    "inline-details": "x <details>\nbypass-lint: x\nreason: inline details\n</details>\n",
    "tasklist": "- [ ] bypass-lint: x\n  reason: a task item\n",
    "lazy-list-continuation": "- item\nbypass-lint: x\nreason: lazy continuation\n",
    "lazy-quote-continuation": "> q\nbypass-lint: x\nreason: lazy continuation\n",
    "alert-quote": "> [!NOTE]\n> bypass-lint: x\n> reason: an alert is a quote\n",
    "atx-heading": "# bypass-lint: x\nreason: heading line\n",
    "reason-next-paragraph": "bypass-lint: x\n\nreason: next paragraph\n",
    "link-title": "[a](u \"t\nbypass-lint: x\nreason: title\")\n",
    "image-alt-markdown": "![bypass-lint: x reason: alt](x.png)\n",
    "tag-in-link-text": "[bypass-lint: x](u)\nreason: link text\n",
    "fullwidth-colon": "bypass-lint： x\nreason： fullwidth\n",
    "zero-width-in-tag": "bypass-lint:​ x\nreason: zero width in the tag\n",
    "unclosed-inline-element": "bypass-lint: x\nreason: <changeme> is never closed\n",
    "unbalanced-end-tag": "</div>\n\nbypass-lint: x\nreason: stray end tag first\n",
    "inline-comment-dashes": "x <!-- a -- b\nbypass-lint: x\nreason: dashes -->\n",
    # round-5 blind review S1: a reason must show a glyph (allowlist), not
    # merely avoid a list of zero-width characters
    "R5-S1-hangul-filler": "bypass-lint: x\nreason: \u3164\u3164\n",
    "R5-S1-halfwidth-hangul-filler": "bypass-lint: x\nreason: \uffa0\n",
    "R5-S1-choseong-jungseong-filler": "bypass-lint: x\nreason: \u115f\u1160\n",
    "R5-S1-braille-blank": "bypass-lint: x\nreason: \u2800\u2800\n",
    "R5-S1-soft-hyphen": "bypass-lint: x\nreason: \u00ad\n",
    "R5-S1-soft-hyphen-entity": "bypass-lint: x\nreason: &shy;&shy;\n",
    "R5-S1-bidi-isolates": "bypass-lint: x\nreason: \u2066\u2067\u2068\u2069\n",
    "R5-S1-bidi-marks": "bypass-lint: x\nreason: \u200e\u200f\u202a\u202c\n",
    "R5-S1-tag-characters": "bypass-lint: x\nreason: \U000e0041\U000e007f\n",
    "R5-S1-combining-only": "bypass-lint: x\nreason: \u034f\ufe0f\n",
    "R5-S1-ideographic-space": "bypass-lint: x\nreason: \u3000\u3000\n",
    # round-5 blind review S2: GitHub typesets $…$ / $$…$$ as math, cmark-gfm
    # does not; a paragraph with a "$" in its text or comments never counts
    "R5-S2-display-math-phantom":
        "$$\\phantom{\nbypass-lint: x\nreason: hidden by phantom\n}$$\n",
    "R5-S2-display-math": "$$\nbypass-lint: x\nreason: typeset as math\n$$\n",
    "R5-S2-inline-math-across-lines": "$a\nbypass-lint: x\nreason: inside inline math b$\n",
    "R5-S2-dollar-in-reason": "bypass-lint: x\nreason: costs $5 and $6\n",
    "R5-S2-dollar-in-inline-code": "`$`\nbypass-lint: x\nreason: fixture for test\n",
    "R5-S2-dollar-in-hidden-text": "<span hidden>$</span>\nbypass-lint: x\nreason: fixture for test\n",
    "R5-S2-dollar-in-comment": "x <!-- $ -->\nbypass-lint: x\nreason: fixture for test\n",
    # round-5 blind review S3: the tag line must be plain text; a line
    # inside an inline element (here <span> across hard breaks) is not
    "R5-S3-inline-details": "see <details>\nbypass-lint: x\nreason: y</details>\n",
    "R5-S3-span-across-br": "<span>a<br>bypass-lint: x<br>reason: fixture for test</span>\n",
    # round-5 blind review N1: text is never joined across a comment (or
    # any other markup the reader does not see) inside a line
    "R5-N1-tag-split-by-comment": "bypass-<!-- c -->lint: x\nreason: fixture for test\n",
    "R5-N1-reason-label-split-by-comment": "bypass-lint: x\nrea<!-- c -->son: fixture for test\n",
    "R5-N1-tag-split-by-pi": "bypass-<?pi ?>lint: x\nreason: fixture for test\n",
    "R5-N1-tag-split-by-bogus-comment": "bypass-<!X y>lint: x\nreason: fixture for test\n",
    "R5-N1-tag-split-by-doctype": "bypass-<!DOCTYPE html>lint: x\nreason: fixture for test\n",
    "R5-N1-tag-split-by-cdata": "bypass-<![CDATA[ ]]>lint: x\nreason: fixture for test\n",
}

# ---------------------------------------------------------------------------
# MUST bypass, with exactly REASON
# ---------------------------------------------------------------------------
ACCEPT = {
    "plain": GOOD,
    "crlf": GOOD.replace("\n", "\r\n"),                   # the web editor sends CRLF
    "indented-2": "Summary\n\n  " + GOOD,
    "with-issue": GOOD + "issue: #123\n",
    "same-paragraph-as-prose": "Summary line\n" + GOOD,
    "bold-tag": f"**bypass-lint: x**\nreason: {REASON}\n",
    "partly-bold-tag": f"**bypass-lint:** x\nreason: {REASON}\n",
    "italic-tag-bold-label": f"_bypass-lint: x_\n**reason:** {REASON}\n",
    "after-comment": issue_table("x")["html-comment"] + "\n" + GOOD,
    "after-fence": issue_table("x")["code-fence-template"] + "\n" + GOOD,
    "after-quoted-fence": "> ```\n> quoted\n> ```\n\n" + GOOD,
    # round-2 blind review, false rejections
    "after-fenced-unclosed-comment": "```html\n<!-- example\n```\n\n" + GOOD,
    "after-inline-code-comment-opener": "Write `<!--` to hide text.\n\n" + GOOD,
    "after-empty-comment": "<!-->\n\n" + GOOD,
    "after-code-block-with-backticks": "    ```\n    not a fence\n\n" + GOOD,
    # collapsed, but one click shows it: a paragraph between blank lines
    "inside-details": "<details><summary>bypass</summary>\n\n" + GOOD + "\n</details>\n",
    "inside-open-details": "<details open>\n\n" + GOOD + "\n</details>\n",
    # N4: the label, name and reason: match case-insensitively (docstring)
    "upper-case": f"BYPASS-LINT: X\nREASON: {REASON}\n",
    "hard-break-backslash": f"bypass-lint: x\\\nreason: {REASON}\n",
    "hard-break-spaces": f"bypass-lint: x  \nreason: {REASON}\n",
    "br-between-lines": f"bypass-lint: x<br>reason: {REASON}\n",
    "zero-width-around-reason": f"bypass-lint: x\nreason: ​{REASON}​\n",
    "after-inline-comment-031": "x <!-->\n\n" + GOOD,
    "after-balanced-html": "<div align=\"center\">logo</div>\n\n" + GOOD,
    "surrounded-by-prose": f"Summary text\n{GOOD}issue: #12\nmore text\n",
    "cr-only": GOOD.replace("\n", "\r"),
    # an inline `<!--` not closed in its paragraph is literal text in
    # cmark-gfm (`a &lt;!--`): the next paragraph is on the page
    "after-paragraph-ending-in-comment-opener": "a <!--\n\n" + GOOD + "\n-->\n",
    # round 5: format characters are dropped from the reason, not counted
    "R5-format-chars-around-reason": f"bypass-lint: x\nreason: \u2066{REASON}\u2069\u00ad\n",
    # round 5: the "$" rule is per paragraph
    "R5-dollar-in-another-paragraph": "Budget: $5 for $6\n\n" + GOOD + "\n$$x$$\n",
}


@pytest.mark.parametrize("reason", [
    "測試用的固定值", "１２３", "✓", "-", "\u3164測", "\u2800x",
])
def test_a_reason_with_one_shown_glyph_counts(reason):
    """S1's rule is an allowlist: one letter, digit, punctuation or symbol
    (L*/N*/P*/S*) that is not a blank glyph is enough, in any script."""
    assert parse_bypass_tag(f"bypass-lint: x\nreason: {reason}\n", "x") == reason


def test_a_math_paragraph_says_why_it_was_skipped(capsys):
    assert parse_bypass_tag("$$\nbypass-lint: x\nreason: y\n$$\n", "x") is None
    assert "may render it as math" in capsys.readouterr().err


@pytest.mark.parametrize("case", sorted(REJECT))
def test_shapes_that_must_not_bypass(case):
    assert parse_bypass_tag(REJECT[case], "x") is None


@pytest.mark.parametrize("case", sorted(ACCEPT))
def test_shapes_that_must_bypass(case):
    assert parse_bypass_tag(ACCEPT[case], "x") == REASON


@pytest.mark.parametrize("written, shown", [
    ("`<changeme>` is the chart's documented install-time placeholder", None),
    ("`<changeme>` is documented, see <https://example.com/x>",
     "`<changeme>` is documented, see https://example.com/x"),   # autolink renders bare
    ("the `<why>` template was pasted and then filled in: values are test-only", None),
    # entities render as the characters the reader sees (a bare, never
    # closed <changeme> is an HTML element: REJECT "unclosed-inline-element")
    ("&lt;changeme&gt; is the chart's documented placeholder",
     "<changeme> is the chart's documented placeholder"),
])
def test_a_reason_that_mentions_angle_brackets_is_still_a_reason(written, shown):
    """The returned reason is the text the reviewer sees on the PR page."""
    got = parse_bypass_tag(f"bypass-lint: x\nreason: {written}\n", "x")
    assert got == (shown or written)


def test_the_reason_is_its_own_line_not_the_rest_of_the_body():
    """Before #4442 the reason ran on to the next blank line, so an empty
    ``reason:`` swallowed the following section as its text."""
    assert parse_bypass_tag(GOOD + "more prose in the same paragraph\n", "x") == REASON


def test_paragraph_lines_are_what_a_reader_sees():
    body = ("a <span title='x'>b</span> `c` ![img](i.png) ~~gone~~\r\nnext\n\n"
            "- item\n\n```\nfenced\n```\n")
    assert top_level_paragraph_lines(body) == [["a b `c`  ", "next"]]


def test_without_cmarkgfm_no_bypass_is_granted(monkeypatch, capsys):
    """Fail-closed: no renderer means nothing is known to be visible; never a
    regex fallback (that is the design the first review rounds killed)."""
    monkeypatch.setitem(sys.modules, "cmarkgfm", None)
    assert parse_bypass_tag(GOOD, "x") is None
    assert "cmarkgfm is not installed" in capsys.readouterr().err


@pytest.mark.parametrize("prefix", [
    "<div><!--\n\n",          # comment still open at the end
    "<div title=\"\n\n",      # attribute quote still open at the end
    "<section>\n\n",          # element never closed
    "</span>\n\n",            # end tag with nothing open
])
def test_html_that_does_not_parse_cleanly_grants_nothing(prefix, capsys):
    """Fail-closed on any parse anomaly, even when the block itself sits in a
    clean paragraph: where one construct runs is exactly what the reader's
    browser and this walker could disagree on. The cause goes to stderr."""
    assert parse_bypass_tag(prefix + GOOD, "x") is None
    assert "does not parse cleanly" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Differential: an accepted block is visible text of the rendered page
# ---------------------------------------------------------------------------
class _VisibleText(HTMLParser):
    """Independent of the walker under test: the whole page's visible text,
    no notion of paragraphs or lines. Comments, attribute values and the
    content of elements a browser does not show (or GitHub drops) are not
    visible; struck text is withdrawn. Unclosed markup makes it give up."""

    HIDDEN = {"script", "style", "template", "textarea", "title", "del", "s", "strike",
              "pre", "noscript"}
    VOID = {"br", "img", "input", "hr", "wbr", "area", "base", "col", "embed", "link",
            "meta", "param", "source", "track"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.open: list = []
        self.text: list = []
        self.broken = False

    def handle_starttag(self, tag, attrs):
        names = {n for n, _ in attrs}
        hide = (tag in self.HIDDEN or "hidden" in names
                or "data-footnotes" in names)
        if tag not in self.VOID:
            self.open.append(hide)
        self.text.append(" ")

    def handle_endtag(self, tag):
        if tag not in self.VOID:
            if not self.open:
                self.broken = True
                return
            self.open.pop()
        self.text.append(" ")

    def handle_data(self, data):
        if not any(self.open):
            self.text.append(data)


def _visible_text(body: str):
    page = _VisibleText()
    page.feed(_lint_helpers._render_gfm(body))
    if page.rawdata.strip() or page.open or page.broken:
        return None
    return " ".join("".join(page.text).split())


def test_every_accepted_block_is_visible_on_the_rendered_page():
    """Case by case over every row of both tables: whenever parse_bypass_tag
    grants a bypass, the tag and its reason are visible text of the page
    cmark-gfm renders. A walker that let hidden text through fails here
    even if nobody wrote a row for the shape."""
    seen = 0
    for name, body in {**REJECT, **ACCEPT}.items():
        got = parse_bypass_tag(body, "x")
        if got is None:
            continue
        seen += 1
        visible = _visible_text(body)
        assert visible is not None, f"{name}: accepted, but the page did not parse"
        assert re.search(r"bypass-lint:\s*x", visible, re.I), f"{name}: tag not visible"
        assert " ".join(got.split()) in visible, f"{name}: reason {got!r} not visible"
    assert seen >= len(ACCEPT)


def test_every_rejected_hidden_shape_is_also_hidden_on_the_page():
    """The other direction for the shapes rejected BECAUSE they are hidden
    (not for policy, as lists or tables are): the oracle agrees the tag is
    not visible, so the row tests what it claims."""
    hidden = [k for k in REJECT if k.startswith(("B1-", "B2-", "N2-", "N3-"))
              or k in {"pre-block-blank-lines", "details-hidden", "link-title",
                       "image-alt-markdown", "html-attribute", "img-alt"}]
    assert len(hidden) >= 14
    for name in hidden:
        visible = _visible_text(REJECT[name])
        reason_shown = visible and re.search(r"bypass-lint:\s*x\s*reason:\s*\S", visible, re.I)
        assert not reason_shown, f"{name}: the oracle sees the block, so it is not a hidden shape"


# ---------------------------------------------------------------------------
# Registered lint-names: lint-policy §4 vs the call sites
# ---------------------------------------------------------------------------
POLICY = REPO_ROOT / "docs" / "internal" / "lint-policy.md"
RATCHET_RULES = REPO_ROOT / "tools" / "portal" / "eslint-rules" / "ratchet-rules.json"
_LIST_HEAD = "**已註冊的 bypass lint-name**"
_STATIC_ITEM = re.compile(r"^- `(?P<name>[\w-]+)` — `(?P<file>[\w.]+\.py)`")
_ANY_FILE = re.compile(r"`(check_\w+\.py)`")


def _module_str_constants(tree: ast.Module) -> dict:
    out = {}
    for node in tree.body:
        if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    out[t.id] = node.value.value
    return out


def _called_name(func) -> str | None:
    """``parse_bypass_tag`` for ``parse_bypass_tag(...)`` and for any
    ``<expr>.parse_bypass_tag(...)`` (module import, alias)."""
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def call_sites_in_source(text: str, filename: str):
    """``(static {(name, filename)}, {filename} if a name is computed)``."""
    tree = ast.parse(text)
    consts = _module_str_constants(tree)
    static, dynamic = set(), set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and _called_name(node.func) == "parse_bypass_tag"):
            continue
        arg = node.args[1] if len(node.args) > 1 else next(
            (k.value for k in node.keywords if k.arg == "lint_name"), None)
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            static.add((arg.value, filename))
        elif isinstance(arg, ast.Name) and arg.id in consts:
            static.add((consts[arg.id], filename))
        else:
            dynamic.add(filename)
    return static, dynamic


def bypass_call_sites():
    """``(static {(name, file)}, {file with a computed name})`` from every
    ``parse_bypass_tag(body, <name>)`` call under scripts/."""
    static, dynamic = set(), set()
    for path in repo_files(".py"):
        rel = path.relative_to(REPO_ROOT).as_posix()
        if not rel.startswith("scripts/") or path.name == "_lint_helpers.py":
            continue
        text = path.read_text(encoding="utf-8")
        if "parse_bypass_tag" not in text:
            continue
        s, d = call_sites_in_source(text, path.name)
        static |= s
        dynamic |= d
    return static, dynamic


@pytest.mark.parametrize("src, want", [
    ("parse_bypass_tag(b, 'lit')", ({("lit", "f.py")}, set())),
    ("import _lint_helpers as h\nh.parse_bypass_tag(b, 'attr')", ({("attr", "f.py")}, set())),
    ("N = 'const'\nparse_bypass_tag(b, N)", ({("const", "f.py")}, set())),
    ("parse_bypass_tag(b, lint_name='kw')", ({("kw", "f.py")}, set())),
    ("for n in names:\n    parse_bypass_tag(b, n)", (set(), {"f.py"})),
], ids=["literal", "attribute-call", "module-constant", "keyword", "computed"])
def test_call_site_scan_reads_every_call_form(src, want):
    assert call_sites_in_source(src, "f.py") == want


def documented_names():
    lines = POLICY.read_text(encoding="utf-8").splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith(_LIST_HEAD))
    static, dynamic = set(), set()
    for line in lines[start + 1:]:
        if not line.strip():
            if static or dynamic:
                break
            continue
        if not line.startswith("- "):
            break
        m = _STATIC_ITEM.match(line)
        if m:
            static.add((m["name"], m["file"]))
        else:
            dynamic.update(_ANY_FILE.findall(line))
    return static, dynamic


def test_call_site_scan_finds_the_known_callers():
    """Green for the right reason: the scan sees literal, constant-named and
    computed names (an empty scan would agree with an empty doc list)."""
    static, dynamic = bypass_call_sites()
    names = {n for n, _ in static}
    assert {"codename-leak", "helm-values-secrets", "env-bool-parsers"} <= names
    assert "check_eslint_suppressions.py" in dynamic


def test_policy_list_matches_the_call_sites():
    code_static, code_dynamic = bypass_call_sites()
    doc_static, doc_dynamic = documented_names()
    assert doc_static == code_static, (
        f"lint-policy §4 {_LIST_HEAD} is out of step with the code.\n"
        f"  in code, not documented: {sorted(code_static - doc_static)}\n"
        f"  documented, not in code: {sorted(doc_static - code_static)}")
    assert doc_dynamic == code_dynamic, (
        f"callers with a computed lint-name: code {sorted(code_dynamic)}, "
        f"documented {sorted(doc_dynamic)}")


def test_no_bypass_name_opens_two_gates():
    """The ratchet rules' names (the computed ones) and the literal names
    share one namespace: a collision would let one block pass two lints."""
    static, _ = bypass_call_sites()
    rules = json.loads(RATCHET_RULES.read_text(encoding="utf-8"))["rules"]
    ratchet = [r["bypass"] for r in rules.values()]
    all_names = [n for n, _ in static] + ratchet
    assert len(all_names) == len(set(all_names)), sorted(all_names)


# ---------------------------------------------------------------------------
# Callers with no bypass test of their own: drive each main() once with a
# live block (green) and with every issue-table shape (still red), so the
# wiring is measured here rather than assumed from "it calls the helper".
# ---------------------------------------------------------------------------
import check_ad_hoc_git_scripts as _adhoc  # noqa: E402
import check_bat_ascii_purity as _bat  # noqa: E402
import check_helm_values_secrets as _helm  # noqa: E402


def _drive_adhoc(monkeypatch, tmp_path):
    monkeypatch.setattr(_adhoc, "find_repo_root", lambda: tmp_path)
    monkeypatch.setattr(_adhoc, "scan_full", lambda repo: [Path("tools/_commit.ps1")])
    monkeypatch.setattr(sys, "argv", ["prog", "--full-scan"])
    return _adhoc.main()


def _drive_bat(monkeypatch, tmp_path):
    bat = tmp_path / "scripts" / "ops" / "x.bat"
    bat.parent.mkdir(parents=True)
    bat.write_bytes("@echo off\r\nREM — em dash\r\n".encode("utf-8"))
    monkeypatch.setattr(_bat, "find_repo_root", lambda: tmp_path)
    monkeypatch.setattr(sys, "argv", ["prog", str(bat)])
    return _bat.main()


def _drive_helm(monkeypatch, tmp_path):
    monkeypatch.setattr(_helm, "find_scope_files", lambda: [_helm.REPO_ROOT / "helm" / "x.yaml"])
    monkeypatch.setattr(_helm, "scan_file_full", lambda fp: [(3, "password", "hunter2")])
    monkeypatch.setattr(sys, "argv", ["prog", "--ci", "--full-scan"])
    return _helm.main()


import check_codename_leak as _leak  # noqa: E402


def _drive_leak(monkeypatch, tmp_path):
    """codename-leak's own TestBypassTag calls the parser, not main()."""
    doc = _leak.REPO_ROOT / "docs" / "x.md"
    monkeypatch.setattr(_leak, "iter_files", lambda paths: [doc])
    monkeypatch.setattr(_leak, "extract_visible_text", lambda paths: {})
    monkeypatch.setattr(_leak, "scan_file_full", lambda fp: [(1, "TD", "TD-42", "TD-42 here")])
    monkeypatch.setattr(sys, "argv", ["prog", "--ci", "--full-scan"])
    return _leak.main()


_UNTESTED_CALLERS = {
    "ad-hoc-git-scripts": _drive_adhoc,
    "bat-ascii-purity": _drive_bat,
    "codename-leak": _drive_leak,
    "helm-values-secrets": _drive_helm,
}


@pytest.mark.parametrize("name", sorted(_UNTESTED_CALLERS))
def test_untested_callers_bypass_only_on_a_live_block(monkeypatch, capsys, tmp_path, name):
    drive = _UNTESTED_CALLERS[name]
    monkeypatch.delenv("PR_BODY", raising=False)
    assert drive(monkeypatch, tmp_path / "none") == 1
    for shape, body in issue_table(name).items():
        monkeypatch.setenv("PR_BODY", body)
        assert drive(monkeypatch, tmp_path / shape) == 1, shape
    capsys.readouterr()
    monkeypatch.setenv("PR_BODY", GOOD.replace("bypass-lint: x", f"bypass-lint: {name}"))
    assert drive(monkeypatch, tmp_path / "live") == 0
    out = capsys.readouterr()
    # lint-policy §4: a bypass prints its reason so the reviewer can check it
    assert f"BYPASSED via PR body: {REASON}" in out.out + out.err


# ---------------------------------------------------------------------------
# The block each tool prints for the operator: column 1, via bypass_template
# ---------------------------------------------------------------------------
from _lint_helpers import bypass_template  # noqa: E402

_TEMPLATE_LINE = re.compile(r"(?m)^[ \t]*bypass-lint:")


def _ratchet_names() -> list:
    rules = json.loads(RATCHET_RULES.read_text(encoding="utf-8"))["rules"]
    return [r["bypass"] for r in rules.values()]


def template_sites() -> list:
    """``(file, lint_name, why)`` for every ``bypass_template(name, why)``
    call in a parse_bypass_tag caller; a computed name expands to every
    ratchet-rules.json name (the one caller with computed names)."""
    static, dynamic = bypass_call_sites()
    callers = {f for _, f in static} | dynamic
    sites = []
    for path in repo_files(".py"):
        if path.name not in callers or not path.as_posix().startswith(str(REPO_ROOT / "scripts")):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        consts = _module_str_constants(tree)
        found = False
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and _called_name(node.func) == "bypass_template"):
                continue
            found = True
            name_arg, why_arg = node.args
            why = why_arg.value
            if isinstance(name_arg, ast.Constant):
                names = [name_arg.value]
            elif isinstance(name_arg, ast.Name) and name_arg.id in consts:
                names = [consts[name_arg.id]]
            else:
                names = _ratchet_names()
            sites += [(path.name, n, why) for n in names]
        if not found:
            sites.append((path.name, None, None))
    return sites


def test_every_caller_prints_its_template_through_the_helper():
    sites = template_sites()
    callers = {f for f, _, _ in sites}
    static, dynamic = bypass_call_sites()
    assert callers == {f for _, f in static} | dynamic
    assert not [f for f, n, _ in sites if n is None], "callers that never call bypass_template"


def test_no_caller_hand_writes_a_template():
    """A hand-written block drifts back to an indented copy (a Markdown code
    block the parser rejects). Module docstrings are documentation, not the
    message an operator copies, and are left as they are."""
    static, dynamic = bypass_call_sites()
    callers = {f for _, f in static} | dynamic
    offenders = []
    for path in repo_files(".py"):
        if path.name not in callers or not path.as_posix().startswith(str(REPO_ROOT / "scripts")):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        doc = tree.body[0].value if tree.body and isinstance(tree.body[0], ast.Expr) else None
        for node in ast.walk(tree):
            if (node is not doc and isinstance(node, ast.Constant) and isinstance(node.value, str)
                    and _TEMPLATE_LINE.search(node.value)):
                offenders.append(f"{path.name}:{node.lineno}")
    assert not offenders, offenders


def test_every_printed_template_is_accepted_once_filled_in():
    """Each tool's own block, as it appears inside its message, with the
    placeholder replaced by a real reason, passes the tool's own parser;
    unfilled it does not."""
    real = "the fixture value is a documented test sentinel"
    sites = [s for s in template_sites() if s[1]]
    assert len({f for f, _, _ in sites}) >= 10
    for f, name, why in sites:
        message = "  Or add to PR description:" + bypass_template(name, why) + "  See lint-policy §4."
        assert parse_bypass_tag(message, name) is None, (f, name, "placeholder accepted")
        filled = message.replace(f"<{why}>", real)
        assert parse_bypass_tag(filled, name) == real, (f, name, filled)


# ---------------------------------------------------------------------------
# The parser's dependency reaches every pre-commit hook that runs a caller
# ---------------------------------------------------------------------------
PRECOMMIT = REPO_ROOT / ".pre-commit-config.yaml"


def test_every_hook_running_a_bypass_caller_installs_cmarkgfm():
    """A `language: python` hook runs in its own env. Without cmarkgfm there
    the renderer fails closed, so the hook would silently refuse every bypass
    while CI's pytest (which has the package) stays green. Pinned at the
    ci-constraints version; its dependencies are pinned too
    (tests/shared/test_toolchain_pin_parity.py)."""
    pin = re.search(r"^cmarkgfm==(\S+)", (REPO_ROOT / "requirements" / "ci-constraints.txt")
                    .read_text(encoding="utf-8"), re.M)
    assert pin, "ci-constraints does not pin cmarkgfm"
    want = f"cmarkgfm=={pin.group(1)}"
    static, dynamic = bypass_call_sites()
    callers = {f for _, f in static} | dynamic
    config = yaml.safe_load(PRECOMMIT.read_text(encoding="utf-8"))
    seen, missing = set(), []
    for repo in config["repos"]:
        for hook in repo.get("hooks", []):
            hit = {f for f in callers if f in str(hook.get("entry", ""))}
            if not hit:
                continue
            seen |= hit
            deps = [str(d).replace(" ", "").lower() for d in hook.get("additional_dependencies", [])]
            if want not in deps:
                missing.append(hook["id"])
    assert seen == callers, f"callers with no pre-commit hook: {sorted(callers - seen)}"
    assert not missing, f"hooks without {want} in additional_dependencies: {missing}"
