"""Tests for check_doc_links.py — documentation cross-reference checker."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from _tree import repo_files


import check_doc_links as cdl  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _make_checker(tmp_path, verbose=False):
    """Create a DocLinkChecker with a minimal repo layout."""
    docs = tmp_path / "docs"
    docs.mkdir(exist_ok=True)
    readme = tmp_path / "README.md"
    readme.write_text("# Readme\n", encoding="utf-8")
    exemptions = tmp_path / "lint-exemptions.toml"
    if not exemptions.exists():
        exemptions.write_text("", encoding="utf-8")
    return cdl.DocLinkChecker(str(tmp_path), verbose=verbose)


# ---------------------------------------------------------------------------
# _heading_to_anchor
# ---------------------------------------------------------------------------
class TestHeadingToAnchor:
    def test_basic(self):
        assert cdl.DocLinkChecker._heading_to_anchor("Hello World") == "hello-world"

    def test_strips_markdown(self):
        assert cdl.DocLinkChecker._heading_to_anchor("**Bold** Text") == "bold-text"

    def test_strips_code(self):
        assert cdl.DocLinkChecker._heading_to_anchor("`code` stuff") == "code-stuff"

    def test_strips_links(self):
        result = cdl.DocLinkChecker._heading_to_anchor("[Link](http://example.com)")
        assert result == "link"

    def test_cjk_preserved(self):
        result = cdl.DocLinkChecker._heading_to_anchor("專案概覽")
        assert "專案概覽" in result

    def test_special_chars_removed(self):
        result = cdl.DocLinkChecker._heading_to_anchor("Section (v2.1.0)")
        # Parentheses removed, dots and numbers kept
        assert "section" in result
        assert "(" not in result

    def test_emoji_shortcode_keeps_the_name(self):
        # github.com deletes the `:` (Po) and keeps the shortcode *name*.
        # The pre-2026 implementation deleted `:[a-z_]+:` wholesale, which
        # invented an anchor nobody could ever link to.
        assert cdl.DocLinkChecker._heading_to_anchor(":rocket: Launch") == (
            "rocket-launch")


# ---------------------------------------------------------------------------
# GFM slug rules — the four behaviours the pre-2026 implementation got wrong,
# plus the ones that keep it honest.  Each expectation is what github.com
# actually emits (see TestGithubSluggerFixtures for the upstream ground truth).
# ---------------------------------------------------------------------------
class TestGfmSlugRules:
    @pytest.mark.parametrize("heading,expected", [
        # (1) Whitespace runs are NOT collapsed — every U+0020 is one `-`.
        ("Hello  World", "hello--world"),
        # ...which is why deleted punctuation between spaces leaves `--`.
        ("Role & Tool", "role--tool"),
        ("conf.d/ Directory Hierarchy + Mixed Mode",
         "confd-directory-hierarchy--mixed-mode"),
        ("Day-0 / Day-1", "day-0--day-1"),
        ("Planning SSOT — Frontmatter Contract",
         "planning-ssot--frontmatter-contract"),
        # (2) `_` (Pc) survives — it is a word character, not markup.
        ("`_defaults.yaml` Inheritance", "_defaultsyaml-inheritance"),
        ("SetMetrics / SetLogger seam", "setmetrics--setlogger-seam"),
        # (3) `:shortcode:` loses only its colons.
        (":ok_hand: Single", "ok_hand-single"),
        # (4) Leading/trailing `-` are NOT stripped.
        ("⛔ 高頻地雷", "-高頻地雷"),
        ("Trailing emoji 🛡️", "trailing-emoji-️"),
        # ASCII `-` survives; other Pd (en/em dash) are deleted outright.
        ("TRK-302 rollout", "trk-302-rollout"),
        ("v2.9.0 — GA", "v290--ga"),
        # CJK (Lo) survives, full-width punctuation does not.
        ("部署 tenant-api + da-portal（Tenant Manager）",
         "部署-tenant-api--da-portaltenant-manager"),
        ("修復層 B：FUSE Cache 重建（Level 1 ~ 5）",
         "修復層-bfuse-cache-重建level-1--5"),
        # Non-U+0020 whitespace is DELETED, not hyphenated.
        ("Foo\tBar", "foobar"),
        ("Foo Bar", "foobar"),
        # Inline markup is reduced to its rendered text first.
        ("**Bold** `code` *it*", "bold-code-it"),
        ("[Link](http://example.com)", "link"),
        ("![alt text](img.png)", "alt-text"),
    ])
    def test_rule(self, heading, expected):
        assert cdl.DocLinkChecker._heading_to_anchor(heading) == expected

    def test_leading_dash_is_load_bearing(self):
        """Regression guard for the `.strip('-')` bug.

        Emoji-prefixed headings are everywhere in this repo; stripping the
        leading dash minted an anchor github.com never emits, so the checker
        happily validated links that 404 on github.com.
        """
        anchor = cdl.DocLinkChecker._heading_to_anchor("🚀 Quick Start")
        assert anchor == "-quick-start"
        assert not anchor.startswith("q")


# ---------------------------------------------------------------------------
# Duplicate-heading numbering (page-scoped `-1` / `-2` suffixes)
# ---------------------------------------------------------------------------
class TestGfmSluggerDuplicates:
    def test_plain_repetition(self):
        slugger = cdl._GfmSlugger()
        assert [slugger.slug("Rollback") for _ in range(3)] == [
            "rollback", "rollback-1", "rollback-2"]

    def test_collision_loop_skips_taken_ids(self):
        """`echo 1` and `echo-1` slug identically — the counter must not
        hand the same id to both (github-slugger's while-loop)."""
        slugger = cdl._GfmSlugger()
        assert slugger.slug("echo") == "echo"
        assert slugger.slug("echo") == "echo-1"
        assert slugger.slug("echo 1") == "echo-1-1"
        assert slugger.slug("echo-1") == "echo-1-2"
        assert slugger.slug("echo") == "echo-2"

    def test_get_headings_exposes_duplicate_variants(self, tmp_path):
        checker = _make_checker(tmp_path)
        md = tmp_path / "docs" / "dup.md"
        md.write_text("# Setup\n\n## Setup\n\n## Setup\n", encoding="utf-8")
        assert checker._get_headings(md) == {"setup", "setup-1", "setup-2"}


# ---------------------------------------------------------------------------
# Block structure: fences and HTML comments
# ---------------------------------------------------------------------------
class TestBlockStructure:
    """Which lines COUNT as headings — the half that corpus coverage can't reach.

    Every case here was a real defect, and not one of them was caught by a test
    or by the repo's own 306 Markdown files: the corpus contains no `~~~` fence,
    no 4-backtick fence, and no heading whose anchors depend on comment handling.
    A rewrite of this machinery is therefore invisible to CI unless these live
    as fixtures, which is exactly how the last two rewrites shipped broken.

    Ground truth is CommonMark (verified against markdown-it-py); the failure
    mode on the left of each `==` is what a wrong implementation produced.
    """

    @pytest.mark.parametrize("name,body,expected", [
        # ── fences ──────────────────────────────────────────────────────────
        ("tilde fence hides its comments",
         "# Real\n~~~bash\n# Phantom\n~~~\n", {"real"}),
        ("bare fence hides its comments",
         "# Real\n```\n# Phantom\n```\n", {"real"}),
        ("info string does not close a fence",
         "```\n# A\n```bash\n# B\n```\n## After\n", {"after"}),
        ("longer run closes, shorter does not",
         "````\n```\n# Inner\n```\n````\n## After\n", {"after"}),
        ("closing fence may not carry a trailing word",
         "```\n# Inner\n``` foo\n```\n## After\n", {"after"}),
        ("tilde info string MAY contain a backtick",
         "~~~js `x`\n# Inner\n~~~\n## After\n", {"after"}),
        ("unterminated fence swallows to EOF",
         "# Before\n```\n# Inner\n", {"before"}),
        # ── HTML comments ───────────────────────────────────────────────────
        ("a commented-out heading is not rendered",
         "# Top\n<!--\n## Hidden\n-->\n## After\n", {"top", "after"}),
        ("a comment may span a whole fence",
         "<!--\n```\n## X\n```\n-->\n## After\n", {"after"}),
        # ⛔ The four below are why order matters: comments must be resolved
        # INSIDE the fence state, and only a line-leading `<!--` opens a block.
        ("unpaired <!-- inside a fence is literal content",
         "# Real\n```markdown\n<!-- hide\n```\n\n## After\n", {"real", "after"}),
        ("...and does not eat every later heading",
         "```\n<!-- x\n```\n# One\n# Two\n", {"one", "two"}),
        ("<!-- in a heading's code span is inline text",
         "## The `<!--` marker\n\n## After\n", {"the----marker", "after"}),
        ("<!--> is malformed and opens nothing",
         "<!-->\n# After\n", {"after"}),
        ("mid-line unclosed <!-- stays literal",
         "Foo <!--\n# After\n-->\n", {"after"}),
        # ⛔ CommonMark's three-space rule, for BOTH block openers. At four
        # spaces a line is an indented CODE BLOCK, so neither `<!--` nor a fence
        # may change parser state — and letting either do so inverts the
        # in-code/out-of-code state for the whole rest of the file. Raised by
        # CodeRabbit on PR #1370; the code accepted any whitespace-only prefix
        # while its own docstring already said "≤3 spaces of indent".
        ("<!-- at three spaces still opens a block",
         "# Top\n\n   <!--\n## Hidden\n-->\n## After\n", {"top", "after"}),
        ("<!-- at four spaces is indented code, not an opener",
         "# Top\n\n    <!--\n\n## After\n", {"top", "after"}),
        ("a four-space-indented fence does not hide what follows",
         "# Top\n\n    ```\n    # code, not a heading\n    ```\n\n## After\n",
         {"top", "after"}),
        # ⛔ The PAIRED case above does not discriminate — an indented fence
        # that opens and closes again lands on the same heading set either way.
        # An UNPAIRED one is the observable difference: treated as a fence it
        # swallows every heading to EOF.
        ("an unpaired four-space fence must not swallow the rest",
         "# Top\n\n    ```\n\n## After\n", {"top", "after"}),
        ("...and an unpaired three-space one still does",
         "# Top\n\n   ```\n\n## After\n", {"top"}),
        ("...and a three-space one still fences",
         "# Top\n\n   ```\n   # Phantom\n   ```\n\n## After\n",
         {"top", "after"}),
        # ── blockquotes (#2273) ─────────────────────────────────────────────
        # GitHub mints ids for headings inside a quote; missing them turned
        # correct links into false reds.
        ("a heading inside a blockquote counts",
         "# T\n\n> ### Quoted heading\n\n## Normal heading\n",
         {"t", "quoted-heading", "normal-heading"}),
        ("nested quotes, with or without a space between markers",
         ">> ## Deep\n\n> > ## Spaced\n", {"deep", "spaced"}),
        ("a fence inside a quote hides its comments",
         "> ```\n> # Phantom\n> ```\n## After\n", {"after"}),
        ("four-space `>` is indented code, not a quote",
         "# Top\n\n    > ## Code\n", {"top"}),
        # ⛔ A fence lives only inside the quote that opened it. Stripping `>`
        # everywhere without tracking depth fails the next two: an unclosed
        # quoted fence swallows every heading to EOF.
        ("the quote ending closes its fence",
         "> ```\n> code\n\n## After\n", {"after"}),
        ("a line without `>` ends the quote and its fence",
         "> ```\n# After\n", {"after"}),
        # ⛔ ...and the opposite mistake — closing the fence whenever depth
        # CHANGES — fails these two: extra `>` inside a fence are content.
        ("`> ###` inside a top-level fence is content",
         "```\n> ### Phantom\n```\n## After\n", {"after"}),
        ("a deeper quote inside a quoted fence is content",
         "> ```\n>> # Phantom\n> ```\n## After\n", {"after"}),
    ])
    def test_heading_visibility(self, tmp_path, name, body, expected):
        checker = _make_checker(tmp_path)
        md = tmp_path / "docs" / "case.md"
        md.write_text(body, encoding="utf-8")
        assert checker._get_headings(md) == expected, name


# ---------------------------------------------------------------------------
# Upstream ground truth
# ---------------------------------------------------------------------------
class TestGithubSluggerFixtures:
    """Verbatim cases from `github-slugger`'s test/fixtures.json.

    Copyright (c) 2015 Dan Flettre — ISC License.
    https://github.com/Flet/github-slugger

    Those fixtures are GitHub-*rendered* ground truth, so they pin the exact
    rule: lowercase → delete every char outside
    `Alphabetic | Mark | Decimal_Number | Connector_Punctuation | '-' | ' '`
    → turn each U+0020 into one `-`.

    Cases are fed to `_gfm_slug` (the raw core) rather than
    `_heading_to_anchor`, because the latter additionally `.strip()`s the
    heading — correct for Markdown ATX headings, where surrounding
    whitespace is not part of the rendered text, but not what the raw
    slugger contract says.  The three whitespace-edge cases below are
    therefore listed against the core only.
    """

    # A curated subset — the multi-KB Unicode-category blobs are omitted.
    UPSTREAM = [
        ("bravoCharlieDelta", "bravocharliedelta"),
        ("heading with a - dash", "heading-with-a---dash"),
        ("heading with an _ underscore", "heading-with-an-_-underscore"),
        ("heading with a period.txt", "heading-with-a-periodtxt"),
        ("exchange.bind_headers(exchange, routing [, bindCallback])",
         "exchangebind_headersexchange-routing--bindcallback"),
        (" ", "-"),
        (" a", "-a"),
        ("a ", "a-"),
        ("apostrophe’s should be trimmed",
         "apostrophes-should-be-trimmed"),
        ("I ♥ unicode", "i--unicode"),
        ("dash-dash", "dash-dash"),
        ("en–dash", "endash"),
        ("em–dash", "emdash"),
        ("\U0001f604 unicode emoji", "-unicode-emoji"),
        ("\U0001f604_\U0001f604 unicode emoji", "_-unicode-emoji"),
        ("\U0001f604 - an emoji", "---an-emoji"),
        (":smile: - a gemoji", "smile---a-gemoji"),
        ("Привет non-latin 你好",
         "привет-non-latin-你好"),
        (":ok: No underscore", "ok-no-underscore"),
        (":ok_hand: Single", "ok_hand-single"),
        (":ok_hand::hatched_chick: Two in a row with no spaces",
         "ok_handhatched_chick-two-in-a-row-with-no-spaces"),
        (":ok_hand: :hatched_chick: Two in a row",
         "ok_hand-hatched_chick-two-in-a-row"),
        # Connector_Punctuation — every one kept.
        ("a_ ‿ ⁀ ⁔ ︳ ︴ ﹍ ﹎ ﹏ ＿b",
         "a_-‿-⁀-⁔-︳-︴-﹍-﹎-﹏-＿b"),
        # Dash_Punctuation — only ASCII `-` kept, the other 23 deleted.
        ("a- ֊ ־ ᐀ ᠆ ‐ ‑ ‒ – — "
         "― ⸗ ⸚ ⸺ ⸻ ⹀ 〜 〰 ゠ "
         "︱ ︲ ﹘ ﹣ －b",
         "a------------------------b"),
        # Enclosing_Mark — every one kept (this is why VS16 survives too).
        ("a҈ ҉ ᪾ ⃝ ⃞ ⃟ ⃠ ⃢ ⃣ "
         "⃤ ꙰ ꙱ ꙲b",
         "a҈-҉-᪾-⃝-⃞-⃟-⃠-⃢-⃣-"
         "⃤-꙰-꙱-꙲b"),
        ("a b", "ab"),
    ]

    @pytest.mark.parametrize("raw,expected", UPSTREAM)
    def test_upstream_case(self, raw, expected):
        assert cdl._gfm_slug(raw) == expected

    def test_upstream_repetition_sequence(self):
        """Fixtures 'Repetition (1)'..'(5)' — one slugger, in order."""
        slugger = cdl._GfmSlugger()
        seq = ["echo", "echo", "echo 1", "echo-1", "echo"]
        got = [slugger.dedup(cdl._gfm_slug(s)) for s in seq]
        assert got == ["echo", "echo-1", "echo-1-1", "echo-1-2", "echo-2"]

    def test_known_gap_other_alphabetic_symbols(self):
        """Documented, accepted divergence — see `_GFM_KEEP_CATEGORIES`.

        `Alphabetic` includes Other_Alphabetic, which covers the enclosed
        Latin letters (`ⓔ`, `🅨` — general category So).  stdlib
        `unicodedata` exposes general categories only, so we drop them where
        github.com keeps them.  Closing this would mean either a new
        dependency (the `doc-links-check` hook is deliberately dependency
        free) or a hand-maintained Unicode range table that silently drifts.
        Zero headings in this repo contain such a character.

        This test exists so the gap fails loudly if it ever *changes*,
        rather than sitting undocumented.
        """
        assert cdl._gfm_slug("aⓔb") == "ab"   # github.com: "aⓔb"
        assert cdl._gfm_slug("a\U0001f168b") == "ab"  # github.com: "a🅨b"


# ---------------------------------------------------------------------------
# _is_external_url
# ---------------------------------------------------------------------------
class TestIsExternalUrl:
    def test_http(self, tmp_path):
        checker = _make_checker(tmp_path)
        assert checker._is_external_url("http://example.com") is True

    def test_https(self, tmp_path):
        checker = _make_checker(tmp_path)
        assert checker._is_external_url("https://example.com") is True

    def test_relative(self, tmp_path):
        checker = _make_checker(tmp_path)
        assert checker._is_external_url("../docs/guide.md") is False


# ---------------------------------------------------------------------------
# _resolve_link_path
# ---------------------------------------------------------------------------
class TestResolveLinkPath:
    def test_relative_link(self, tmp_path):
        checker = _make_checker(tmp_path)
        source = tmp_path / "docs" / "guide.md"
        (tmp_path / "docs").mkdir(exist_ok=True)
        source.write_text("content", encoding="utf-8")
        target, valid = checker._resolve_link_path(source, "other.md")
        assert valid is True
        assert target == (tmp_path / "docs" / "other.md").resolve()

    def test_anchor_only(self, tmp_path):
        checker = _make_checker(tmp_path)
        source = tmp_path / "docs" / "guide.md"
        (tmp_path / "docs").mkdir(exist_ok=True)
        source.write_text("content", encoding="utf-8")
        target, valid = checker._resolve_link_path(source, "#section")
        assert valid is True
        assert target == source

    def test_parent_directory_link(self, tmp_path):
        checker = _make_checker(tmp_path)
        subdir = tmp_path / "docs" / "sub"
        subdir.mkdir(parents=True)
        source = subdir / "nested.md"
        source.write_text("content", encoding="utf-8")
        target, valid = checker._resolve_link_path(source, "../guide.md")
        assert valid is True
        assert target == (tmp_path / "docs" / "guide.md").resolve()


# ---------------------------------------------------------------------------
# lint-exemptions.toml (`doc-links`, #5021)
# ---------------------------------------------------------------------------
_ENTRY = """[[exemption]]
lint = "doc-links"
path = "docs/guide.md"
match = "./local-only.json"
reason = "generated on the reader's machine"
"""


class TestExemptions:
    def _tree(self, tmp_path, body):
        (tmp_path / "lint-exemptions.toml").write_text(_ENTRY, encoding="utf-8")
        checker = _make_checker(tmp_path)
        (tmp_path / "docs" / "guide.md").write_text(body, encoding="utf-8")
        return checker

    def test_entry_excuses_its_link_only(self, tmp_path):
        checker = self._tree(tmp_path, "[a](./local-only.json)\n[b](./missing.md)\n")
        checker._md_files_cache = [tmp_path / "docs" / "guide.md"]
        assert checker.run() == cdl.EXIT_VIOLATION
        assert [b["link"] for b in checker.broken_links] == ["./missing.md"]
        assert checker.ignored_count == 1
        assert checker.stale_exemptions == []

    def test_entry_matching_no_broken_link_is_stale(self, tmp_path):
        checker = self._tree(tmp_path, "[a](./guide.md)\n")
        checker._md_files_cache = [tmp_path / "docs" / "guide.md"]
        assert checker.run() == cdl.EXIT_VIOLATION
        assert [e.path for e in checker.stale_exemptions] == ["docs/guide.md"]

    def test_entry_needs_the_exact_target(self, tmp_path):
        """`match` is the whole link target, not a substring of it: a typo'd
        `.bak` next to the exempted name is a broken link of its own."""
        checker = self._tree(tmp_path, "[a](./local-only.json.bak)\n")
        checker._md_files_cache = [tmp_path / "docs" / "guide.md"]
        assert checker.run() == cdl.EXIT_VIOLATION
        assert [b["link"] for b in checker.broken_links] == ["./local-only.json.bak"]
        assert [e.path for e in checker.stale_exemptions] == ["docs/guide.md"]

    def test_gitignored_target_present_locally_still_uses_the_entry(self, tmp_path):
        """The generated file exists on the reader's machine but is
        git-ignored: the link reads as in a clean checkout, so the entry is
        used (not stale) whether or not the file was generated."""
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, timeout=60)
        (tmp_path / ".gitignore").write_text("docs/local-only.json\n", encoding="utf-8")
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "local-only.json").write_text("{}", encoding="utf-8")
        checker = self._tree(tmp_path, "[a](./local-only.json)\n")
        checker._md_files_cache = [tmp_path / "docs" / "guide.md"]
        assert checker.run() == cdl.EXIT_OK
        assert checker.ignored_count == 1
        assert checker.stale_exemptions == []

    @pytest.mark.parametrize("heading, broken", [("# Other", True), ("# Fixed", False)])
    def test_anchor_entry_is_used_only_while_the_anchor_is_broken(
            self, tmp_path, heading, broken):
        (tmp_path / "lint-exemptions.toml").write_text(
            _ENTRY.replace("./local-only.json", "./target.md#fixed"), encoding="utf-8")
        checker = _make_checker(tmp_path)
        (tmp_path / "docs" / "guide.md").write_text("[a](./target.md#fixed)\n",
                                                    encoding="utf-8")
        (tmp_path / "docs" / "target.md").write_text(f"{heading}\n", encoding="utf-8")
        checker._md_files_cache = [tmp_path / "docs" / "guide.md"]
        checker.run()
        assert checker.broken_anchors == []
        assert checker.ignored_count == (1 if broken else 0)
        assert [e.path for e in checker.stale_exemptions] == ([] if broken else ["docs/guide.md"])

    def test_unreadable_exemption_file_is_rc2(self, tmp_path):
        (tmp_path / "docs").mkdir()
        (tmp_path / "README.md").write_text("# r\n", encoding="utf-8")
        (tmp_path / "lint-exemptions.toml").write_text("not = [valid", encoding="utf-8")
        args = cdl.ToolArgumentParser().parse_args([])
        args.repo_root, args.verbose, args.fix_anchors, args.ci = str(tmp_path), False, False, True
        assert cdl._run(args) == cdl.EXIT_CALLER_ERROR

    def test_scope_matches_the_scanned_set(self):
        assert cdl.in_exemption_scope("docs/a/b.md")
        assert cdl.in_exemption_scope(".agents/skills/x/SKILL.md")
        assert cdl.in_exemption_scope("AGENTS.md")
        assert not cdl.in_exemption_scope("docs/assets/x.json")
        assert not cdl.in_exemption_scope("components/x/README.md")


class TestBridgedPagesResolveFromTheSite:
    """rule-packs/README.md is served at docs/rule-packs/README.md, so its
    `../index.md` means docs/index.md — a rule, not an exemption (#5021)."""

    def test_site_relative_link_from_a_bridged_page_resolves(self, tmp_path):
        checker = _make_checker(tmp_path)
        (tmp_path / "docs" / "index.md").write_text("# i\n", encoding="utf-8")
        (tmp_path / "rule-packs").mkdir()
        page = tmp_path / "rule-packs" / "README.md"
        page.write_text("[h](../index.md)\n", encoding="utf-8")
        checker = _make_checker(tmp_path)  # bridged set is read at construction
        target, ok = checker._resolve_link_path(page, "../index.md")
        assert ok and target == (tmp_path / "docs" / "index.md").resolve()

    def test_sibling_link_from_a_bridged_page_maps_back_to_rule_packs(self, tmp_path):
        (tmp_path / "rule-packs").mkdir()
        page = tmp_path / "rule-packs" / "ALERT-REFERENCE.md"
        page.write_text("x\n", encoding="utf-8")
        (tmp_path / "rule-packs" / "ALERT-REFERENCE.en.md").write_text("x\n", encoding="utf-8")
        checker = _make_checker(tmp_path)
        target, _ = checker._resolve_link_path(page, "./ALERT-REFERENCE.en.md")
        assert target == tmp_path / "rule-packs" / "ALERT-REFERENCE.en.md"

    def test_unbridged_file_keeps_filesystem_resolution(self, tmp_path):
        (tmp_path / "rule-packs").mkdir()
        page = tmp_path / "rule-packs" / "NOTES.md"
        page.write_text("x\n", encoding="utf-8")
        checker = _make_checker(tmp_path)
        target, _ = checker._resolve_link_path(page, "../index.md")
        assert target == (tmp_path / "index.md").resolve()


# ---------------------------------------------------------------------------
# _get_headings
# ---------------------------------------------------------------------------
class TestGetHeadings:
    def test_extracts_headings(self, tmp_path):
        checker = _make_checker(tmp_path)
        md = tmp_path / "docs" / "test.md"
        md.write_text(
            "# Title\n\n## Section A\n\n### Sub Section\n", encoding="utf-8"
        )
        headings = checker._get_headings(md)
        assert "title" in headings
        assert "section-a" in headings
        assert "sub-section" in headings

    def test_skips_code_blocks(self, tmp_path):
        checker = _make_checker(tmp_path)
        md = tmp_path / "docs" / "test.md"
        md.write_text(
            "# Real\n\n```\n# Not a heading\n```\n\n## Also Real\n",
            encoding="utf-8",
        )
        headings = checker._get_headings(md)
        assert "real" in headings
        assert "also-real" in headings
        assert "not-a-heading" not in headings


# ---------------------------------------------------------------------------
# _fuzzy_best
# ---------------------------------------------------------------------------
class TestFuzzyBest:
    def test_exact_match(self):
        result = cdl.DocLinkChecker._fuzzy_best("hello", {"hello", "world"})
        assert result == "hello"

    def test_close_match(self):
        result = cdl.DocLinkChecker._fuzzy_best("helo", {"hello", "world"})
        assert result == "hello"

    def test_below_threshold(self):
        result = cdl.DocLinkChecker._fuzzy_best("xyz", {"hello", "world"})
        assert result == ""

    def test_empty_haystack(self):
        result = cdl.DocLinkChecker._fuzzy_best("hello", set())
        assert result == ""


# ---------------------------------------------------------------------------
# _build_code_block_set
# ---------------------------------------------------------------------------
class TestBuildCodeBlockSet:
    def test_marks_code_lines(self):
        lines = ["text\n", "```\n", "code\n", "```\n", "more text\n"]
        code_set = cdl.DocLinkChecker._build_code_block_set(lines)
        assert 0 not in code_set  # text
        assert 1 in code_set      # opening fence
        assert 2 in code_set      # code
        assert 3 in code_set      # closing fence
        assert 4 not in code_set  # more text

    def test_no_code_blocks(self):
        lines = ["line 1\n", "line 2\n"]
        code_set = cdl.DocLinkChecker._build_code_block_set(lines)
        assert len(code_set) == 0


# ---------------------------------------------------------------------------
# scan_file (integration-level)
# ---------------------------------------------------------------------------
class TestScanFile:
    def test_detects_broken_link(self, tmp_path):
        checker = _make_checker(tmp_path)
        md = tmp_path / "docs" / "guide.md"
        md.write_text(
            "See [missing](nonexistent.md) for details.\n", encoding="utf-8"
        )
        checker.scan_file(md)
        assert len(checker.broken_links) == 1
        assert "nonexistent.md" in str(checker.broken_links[0]["link"])

    def test_valid_link_no_error(self, tmp_path):
        checker = _make_checker(tmp_path)
        target = tmp_path / "docs" / "other.md"
        target.write_text("# Other\n", encoding="utf-8")
        md = tmp_path / "docs" / "guide.md"
        md.write_text("See [other](other.md) for details.\n", encoding="utf-8")
        checker.scan_file(md)
        assert len(checker.broken_links) == 0

    def test_external_links_skipped(self, tmp_path):
        checker = _make_checker(tmp_path)
        md = tmp_path / "docs" / "guide.md"
        md.write_text(
            "See [Google](https://google.com) for info.\n", encoding="utf-8"
        )
        checker.scan_file(md)
        assert len(checker.broken_links) == 0

    def test_code_block_links_skipped(self, tmp_path):
        checker = _make_checker(tmp_path)
        md = tmp_path / "docs" / "guide.md"
        md.write_text(
            "```\n[fake](broken.md)\n```\n", encoding="utf-8"
        )
        checker.scan_file(md)
        assert len(checker.broken_links) == 0

    def test_broken_anchor_detected(self, tmp_path):
        checker = _make_checker(tmp_path)
        target = tmp_path / "docs" / "other.md"
        target.write_text("# Real Heading\n\nContent.\n", encoding="utf-8")
        md = tmp_path / "docs" / "guide.md"
        md.write_text(
            "See [section](other.md#nonexistent-heading).\n", encoding="utf-8"
        )
        checker.scan_file(md)
        assert len(checker.broken_anchors) == 1

    def test_valid_anchor_no_error(self, tmp_path):
        checker = _make_checker(tmp_path)
        target = tmp_path / "docs" / "other.md"
        target.write_text("# My Section\n\nContent.\n", encoding="utf-8")
        md = tmp_path / "docs" / "guide.md"
        md.write_text(
            "See [section](other.md#my-section).\n", encoding="utf-8"
        )
        checker.scan_file(md)
        assert len(checker.broken_anchors) == 0


# ---------------------------------------------------------------------------
# check_cross_language_counterparts
# ---------------------------------------------------------------------------
class TestCrossLanguageCounterparts:
    def test_paired_files_ok(self, tmp_path):
        docs = tmp_path / "docs"
        docs.mkdir(exist_ok=True)
        (docs / "guide.md").write_text("zh", encoding="utf-8")
        (docs / "guide.en.md").write_text("en", encoding="utf-8")
        checker = _make_checker(tmp_path)
        checker.check_cross_language_counterparts()
        assert len(checker.missing_counterparts) == 0

    def test_missing_en_counterpart(self, tmp_path):
        docs = tmp_path / "docs"
        docs.mkdir(exist_ok=True)
        (docs / "guide.md").write_text("zh", encoding="utf-8")
        (docs / "other.en.md").write_text("en", encoding="utf-8")  # trigger en_dirs
        checker = _make_checker(tmp_path)
        checker.check_cross_language_counterparts()
        missing = [m for m in checker.missing_counterparts if m["direction"] == "zh→en"]
        assert any("guide" in m["missing"] for m in missing)


# ---------------------------------------------------------------------------
class TestNoInvisibleCharsInLinkAnchors:
    """A link fragment must never carry a non-printing character.

    GitHub's slug keeps Mn/Cf codepoints (a VARIATION SELECTOR-16 that trails an
    emoji is `Mn`) while dropping the emoji itself (`So`), so a heading ending in
    `... 🛡️` yields an anchor whose last character is invisible. Writing that
    anchor into a link is *correct* for GitHub and unreviewable for humans: the
    fragment looks identical to the clean one in every editor and diff.

    The fix is always on the heading side (drop the emoji), never on the link
    side — which is why this guard reads links rather than headings: 53 headings
    in this repo would slug to an invisible-tailed anchor, and they are harmless
    right up until someone links to one.
    """

    _INVISIBLE = ("Mn", "Cf")

    @staticmethod
    def _repo_root() -> Path:
        return Path(__file__).resolve().parents[2]

    def _offenders(self):
        import re
        import unicodedata
        root = self._repo_root()
        found, scanned = [], 0
        # `git ls-files` rather than `rglob` + a skip set (tests/_tree.py):
        # the skip set never knew about `.claude/worktrees`, so every `.md`
        # in every worktree copy of the repository was scanned too.
        for path in sorted(repo_files(".md")):
            try:
                lines = path.read_text(encoding="utf-8").split("\n")
            except OSError:
                continue
            scanned += 1
            for lineno, line in enumerate(lines, 1):
                for m in re.finditer(r"\]\(([^)]*#[^)]*)\)", line):
                    frag = m.group(1)
                    bad = [c for c in frag
                           if unicodedata.category(c) in self._INVISIBLE]
                    if bad:
                        found.append((
                            str(path.relative_to(root)), lineno, frag,
                            [f"U+{ord(c):04X}" for c in bad]))
        return found, scanned

    def test_no_link_fragment_carries_an_invisible_codepoint(self):
        offenders, scanned = self._offenders()
        assert not offenders, (
            "these link fragments contain a non-printing codepoint — the target "
            "heading almost certainly ends in an emoji, whose VARIATION "
            "SELECTOR survives GitHub's slug while the emoji itself does not. "
            "FIX the HEADING (drop the trailing emoji) and update the link; do "
            "NOT paste the invisible character into the link to make it "
            "resolve.\n" + "\n".join(
                f"  {f}:{n}  {frag!r}  {codes}" for f, n, frag, codes in offenders))
        assert scanned >= 200, (
            f"only {scanned} markdown files scanned — the walk did not reach the "
            "doc tree, so this assertion is vacuous")


# ---------------------------------------------------------------------------
# --ci gate (#1702)
# ---------------------------------------------------------------------------
class TestCIGate:
    """``validate_all``'s ``links`` row now passes ``--ci`` (#1702), and this
    module tested that flag nowhere — disarming it left every relevant test
    green while a genuinely broken link returned 0.
    """

    @staticmethod
    def _tree(root, target):
        (root / "docs").mkdir(parents=True, exist_ok=True)
        (root / "README.md").write_text("# Readme\n", encoding="utf-8")
        (root / "docs" / "target.md").write_text("# Target\n", encoding="utf-8")
        (root / "docs" / "a.md").write_text(
            f"# A\n\n[x]({target})\n", encoding="utf-8")
        (root / "lint-exemptions.toml").write_text("", encoding="utf-8")
        return root

    @staticmethod
    def _run_ci(root):
        argv = ["check_doc_links.py", "--ci", "--repo-root", str(root)]
        with patch.object(sys, "argv", argv):
            return cdl.main()

    def test_broken_link_is_a_violation_under_ci(self, tmp_path):
        """EXIT_VIOLATION specifically: a regression answering
        EXIT_CALLER_ERROR would satisfy `!= 0` while blaming the invocation.
        """
        rc = self._run_ci(self._tree(tmp_path / "bad", "./no-such-file.md"))
        assert rc == cdl.EXIT_VIOLATION, (
            f"a broken link must fail the gate the registry now uses with "
            f"EXIT_VIOLATION, got {rc}")

    def test_valid_link_is_zero_under_ci(self, tmp_path):
        """Must-not-fire control, so the gate cannot drift into biting all."""
        rc = self._run_ci(self._tree(tmp_path / "ok", "./target.md"))
        assert rc == cdl.EXIT_OK

    def test_unusable_repo_root_is_a_caller_error(self, tmp_path):
        """The third code, kept distinguishable from the second."""
        empty = tmp_path / "not-a-repo"
        empty.mkdir()
        rc = self._run_ci(empty)
        assert rc == cdl.EXIT_CALLER_ERROR, (
            f"a root with neither docs/ nor README.md is a caller error, "
            f"got {rc}")


# ── #3981: `--fix-anchors` rewrites a tracked doc through the artifact entry ──

def _doc_with_a_broken_anchor(tmp_path: Path) -> tuple[Path, list]:
    docs = tmp_path / "docs"
    docs.mkdir()
    doc = docs / "zdoc.md"
    doc.write_text("see [x](#zold-anchor)\n", encoding="utf-8")
    broken = [{"file": "docs/zdoc.md", "anchor": "zold-anchor",
               "best_match": "znew-anchor", "link": "#zold-anchor"}]
    return doc, broken


def test_fix_anchors_rewrites_the_doc(tmp_path: Path) -> None:
    doc, broken = _doc_with_a_broken_anchor(tmp_path)
    assert cdl._fix_broken_anchors(broken, tmp_path) == 1
    assert doc.read_text(encoding="utf-8") == "see [x](#znew-anchor)\n"


def test_fix_anchors_that_cannot_write_the_doc_is_exit_2(tmp_path: Path, capsys) -> None:
    """A write that fails used to be a traceback at rc 1 with the doc already
    truncated (`Path.write_text` opens with `w` first). Through the artifact
    entry it is rc 2, one line naming the file, and the doc is as it was."""
    doc, broken = _doc_with_a_broken_anchor(tmp_path)

    class Checker:
        def __init__(self, root, verbose=False):
            self.broken_anchors = broken

        def run(self):
            return 0

    def refuse(*a, **k):
        raise OSError(28, "No space left on device")

    with patch.object(cdl, "DocLinkChecker", Checker), \
            patch.object(sys, "argv", ["check_doc_links.py", "--fix-anchors",
                                       "--repo-root", str(tmp_path)]), \
            patch("os.replace", refuse), pytest.raises(SystemExit) as exc:
        cdl.main()
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert str(doc) in err and "Traceback" not in err, err
    assert doc.read_text(encoding="utf-8") == "see [x](#zold-anchor)\n"
    assert [p.name for p in doc.parent.iterdir()] == ["zdoc.md"]


@pytest.mark.parametrize("before, after", [(0o755, 0o755), (0o600, 0o644), (0o664, 0o644)])
def test_fix_anchors_leaves_the_mode_git_would_check_out(tmp_path: Path, before, after) -> None:
    """Review: this tool is not in the scenario matrix of
    tests/dx/test_shared_atomic_write_callers.py (its rewrite cannot be
    stubbed to that matrix's OLD -> NEW), so a `mode=` passed at the call
    went unnoticed."""
    if os.name == "nt":
        pytest.skip("POSIX permission bits")
    doc, broken = _doc_with_a_broken_anchor(tmp_path)
    os.chmod(doc, before)
    assert cdl._fix_broken_anchors(broken, tmp_path) == 1
    assert os.stat(doc).st_mode & 0o777 == after


def test_fix_anchors_updates_every_name_of_a_hard_linked_doc(tmp_path: Path, capsys) -> None:
    """…and neither did `atomic_only=True`, which refuses the in-place
    fallback a hard-linked file needs."""
    doc, broken = _doc_with_a_broken_anchor(tmp_path)
    twin = tmp_path / "ztwin.md"
    try:
        os.link(doc, twin)
    except (OSError, NotImplementedError):
        pytest.skip("no hard links here")
    assert cdl._fix_broken_anchors(broken, tmp_path) == 1
    want = "see [x](#znew-anchor)\n"
    assert doc.read_text(encoding="utf-8") == want
    assert twin.read_text(encoding="utf-8") == want
    assert os.stat(doc).st_ino == os.stat(twin).st_ino
