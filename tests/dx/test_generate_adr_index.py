"""Tests for scripts/tools/dx/generate_adr_index.py — ADR index drift gate.

Pinned contracts
----------------
1. **Discovery**:
   - Only `NNN-kebab-case.md` ZH files match; `*.en.md` siblings excluded.
   - `README.md`, dotfiles, non-conforming names ignored silently.

2. **Frontmatter parsing**:
   - `title:` is required (raises AdrParseError if missing).
   - `ADR-NNN: ` / `ADR-NNN：` prefixes are stripped from the title.

3. **Status H2 parsing**:
   - The first `**Name**` is the status, with or without an emoji before it.
   - The index's emoji is derived from the name; a written emoji is not read
     (`🟢 **Accepted**` shows ✅ like every other accepted ADR).

4. **Sentinel replacement**:
   - Idempotent (running --write twice leaves the file identical).
   - Drift gate: `--check` returns 1 when the rendered table differs from disk.
   - Missing sentinel → ValueError with actionable message.
   - Adjacent sentinels (no line between them) are accepted — that is what the
     missing-sentinel message tells you to add.

5. **Targets**: architecture-and-design.md + docs/adr/README.md + README.en.md,
   and mkdocs.yml's ADR nav with its English `nav_translations` (#4570).
   The EN table and the EN nav label use the `.en.md` sibling's title, else the
   ZH one.

6. **Status consistency** (#2664): frontmatter `status:`, the `## 狀態` line and
   the `.en.md` `## Status` line name one status; a missing or disagreeing place
   is a mismatch, and both `--check` and `--write` exit 1 without writing.

7. **Numbering conventions** (#5054, `_lib_adr_topics`): ADRs sit in a topic range at or below its `issued`, are named after their
   English title and state their status on one line; `issued` reaches the
   highest number of its range and never drops below the base revision's.
   The index groups ADRs by topic.

8. **Real-corpus integration**:
   - The generator parses every shipped `docs/adr/[0-9]*-*.md` without error.
   - Every live target is in sync (post-merge consumer expectation).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_DX_DIR = REPO_ROOT / "scripts" / "tools" / "dx"

import generate_adr_index as gai  # noqa: E402
import _lib_adr_topics as topics_lib  # noqa: E402

_TOPICS = """\
topics:
  - id: alerting
    range: [100, 199]
    zh: 告警
    en: Alerting
    issued: 101
  - id: api
    range: [300, 399]
    zh: API
    en: API
    issued: 300
"""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _write_adr(
    path: Path, *, title: str, status_block: str, fm_status: str | None = "auto"
) -> None:
    """Write a synthetic ADR with the minimum frontmatter the generator needs.

    `fm_status="auto"` writes the frontmatter `status:` the status block implies
    (so fixtures are consistent unless a test says otherwise); `None` omits it.
    """
    if fm_status == "auto":
        m = gai.STATUS_LINE_RE.search(status_block)
        fm_status = gai._norm_status(m.group("name")) if m else None
    status_line = f"status: {fm_status}\n" if fm_status is not None else ""
    text = (
        "---\n"
        f'title: "{title}"\n'
        f"{status_line}"
        "tags: [adr, test]\n"
        "audience: [platform-engineers]\n"
        "version: v9.9.9\n"
        "lang: zh\n"
        "---\n"
        "\n"
        f"# {title}\n"
        "\n"
        "## 狀態\n"
        "\n"
        f"{status_block}\n"
        "\n"
        + "\n".join(f"## {name}\n\ntest body\n" for name in topics_lib.SECTIONS["zh"][1:])
    )
    path.write_text(text, encoding="utf-8")


def _write_topic_adr(adr_dir: Path, number: str, title: str, status: str,
                     fm_status: str = "auto") -> None:
    """An ADR in both languages that keeps the numbering conventions, and the
    `topics.yaml` they are read from."""
    root = adr_dir.parent
    (root / topics_lib.TOPICS_FILE).parent.mkdir(parents=True, exist_ok=True)
    for d in {adr_dir, (root / topics_lib.TOPICS_FILE).parent}:
        (d / topics_lib.TOPICS_FILE.name).write_text(_TOPICS, encoding="utf-8")
    _write_adr(adr_dir / f"{number}-{title.lower()}.md", title=f"ADR-{number}: {title}",
               status_block=f"**{status}**（2026-12-20）", fm_status=fm_status)
    (adr_dir / f"{number}-{title.lower()}.en.md").write_text(
        f'---\ntitle: "ADR-{number}: {title}"\nlang: en\n---\n\n# ADR-{number}: {title}\n\n'
        f"## Status\n\n**{status}** (2026-12-20)\n\n"
        + "\n".join(f"## {name}\n\ntest body\n" for name in topics_lib.SECTIONS["en"][1:]),
        encoding="utf-8")


# ---------------------------------------------------------------------------
# section order — one order for every ADR
# ---------------------------------------------------------------------------
def _sections(*names: str) -> str:
    return "# t\n\n" + "\n".join(f"## {n}\n\nbody\n" for n in names)


class TestSectionOrder:
    ZH = topics_lib.SECTIONS["zh"]

    @pytest.mark.parametrize("lang", ["zh", "en"])
    def test_the_order_itself_is_clean(self, lang):
        assert topics_lib.section_problems(_sections(*topics_lib.SECTIONS[lang]), lang) == []

    def test_own_sections_may_follow_the_decision(self):
        names = [*self.ZH[:4], "決策細節", self.ZH[4], "延後決定的事", *self.ZH[5:]]
        names.insert(2, topics_lib.TERMS["zh"])
        names.insert(-1, "實作位置")
        assert topics_lib.section_problems(_sections(*names), "zh") == []

    @pytest.mark.parametrize("names, says", [
        (("狀態", "決策摘要", "決策", "背景", *ZH[4:]), "out of order"),
        (("狀態", *ZH[2:]), "has no `## 決策摘要`"),
        ((*ZH[:4], "背景", *ZH[4:]), "more than once"),
        ((*ZH[:2], "證據", *ZH[2:]), "`## 證據` must come after `## 決策`"),
        (("狀態", "名詞", *ZH[1:]), "`## 名詞` must come right before `## 背景`"),
        ((*ZH[:5], "名詞", *ZH[5:]), "`## 名詞` must come right before `## 背景`"),
        ((*ZH, "附錄"), "must be the last section"),
    ])
    def test_a_break_is_named(self, names, says):
        problems = topics_lib.section_problems(_sections(*names), "zh")
        assert len(problems) == 1 and says in problems[0], problems

    def test_a_heading_in_a_code_block_is_not_a_section(self):
        text = _sections(*self.ZH).replace("body", "````md\n```\n## 背景\n```\n## 附錄\n````", 1)
        assert topics_lib.section_problems(text, "zh") == []

    def test_a_heading_without_the_space_is_a_section(self):
        text = _sections(*self.ZH).replace("## 背景", "##證據\n\n## 背景")
        assert "`## 證據` must come after" in topics_lib.section_problems(text, "zh")[0]

    def test_closing_hashes_are_not_part_of_the_name(self):
        text = _sections(*self.ZH).replace("## 背景", "## 背景 ##").replace("## 決策\n", "## C#\n")
        assert topics_lib.section_names(text)[2:4] == ["背景", "C#"]

    def test_a_comment_opened_in_a_code_block_hides_nothing_after_it(self):
        text = _sections(*self.ZH).replace("body", "```html\n<!--\n```", 1) + "\n<!-- note -->\n"
        assert topics_lib.section_problems(text, "zh") == []

    @pytest.mark.parametrize("indent", ["", "  "])
    def test_a_section_inside_a_comment_does_not_count(self, indent):
        text = _sections(*self.ZH).replace(
            "## 背景\n\nbody\n", f"{indent}<!--\n## 背景\n{indent}-->\n")
        assert "has no `## 背景`" in topics_lib.section_problems(text, "zh")[0]

    @pytest.mark.parametrize("name", ["100-alpha.md", "100-alpha.en.md"])
    def test_the_gate_reports_either_language(self, tmp_path, name):
        adr_dir = tmp_path / "adr"
        adr_dir.mkdir()
        _write_topic_adr(adr_dir, "100", "Alpha", "Accepted")
        f = adr_dir / name
        last = topics_lib.SECTIONS["en" if name.endswith(".en.md") else "zh"][-1]
        f.write_text(f.read_text(encoding="utf-8").replace(f"## {last}", "## X"), encoding="utf-8")
        topics = topics_lib.parse_topics(_TOPICS)
        problems = gai.convention_problems([gai.parse_adr(adr_dir / "100-alpha.md")], topics)
        assert [p for p in problems if name in p and f"has no `## {last}`" in p], problems


# ---------------------------------------------------------------------------
# parse_adr — covers all 3 in-tree status formats
# ---------------------------------------------------------------------------
class TestParseAdr:
    def test_ascii_parens(self, tmp_path):
        f = tmp_path / "001-foo-bar.md"
        _write_adr(f, title="ADR-001: Foo Bar", status_block="✅ **Accepted** (v1.0.0)")
        e = gai.parse_adr(f)
        assert e.number == "001"
        assert e.title == "Foo Bar"
        assert e.status_emoji == "✅"
        assert e.status_name == "Accepted"
        assert e.rel_path == "adr/001-foo-bar.md"

    def test_cjk_parens_with_date(self, tmp_path):
        f = tmp_path / "014-budget.md"
        _write_adr(
            f,
            title="ADR-014: Budget Isolation",
            status_block="✅ **Accepted**（v2.7.0, 2026-04-16）— 已 land",
        )
        e = gai.parse_adr(f)
        assert e.status_emoji == "✅"
        assert e.status_name == "Accepted"

    def test_no_emoji(self, tmp_path):
        f = tmp_path / "101-foo.md"
        _write_adr(f, title="ADR-101: Foo", status_block="**Superseded**（2026-12-20）→ ADR-102")
        e = gai.parse_adr(f)
        assert (e.status_name, e.status_emoji) == ("Superseded", "⚪")

    def test_written_emoji_is_not_read(self, tmp_path):
        f = tmp_path / "019-profile.md"
        _write_adr(f, title="ADR-019: Profile Default", status_block="🟢 **Accepted** (v2.8.0)")
        assert gai.parse_adr(f).status_emoji == "✅"

    def test_proposed_status(self, tmp_path):
        f = tmp_path / "021-federation.md"
        _write_adr(f, title="ADR-021: Federation", status_block="🟡 **Proposed** (v2.8.0)")
        e = gai.parse_adr(f)
        assert e.status_emoji == "🟡"
        assert e.status_name == "Proposed"

    def test_full_width_colon_in_title(self, tmp_path):
        f = tmp_path / "999-foo.md"
        _write_adr(f, title="ADR-999：中文標題", status_block="✅ **Accepted** (v1.0.0)")
        assert gai.parse_adr(f).title == "中文標題"

    def test_missing_frontmatter(self, tmp_path):
        f = tmp_path / "001-foo.md"
        f.write_text("# No Frontmatter\n## 狀態\n✅ **Accepted** (v1.0.0)\n", encoding="utf-8")
        with pytest.raises(gai.AdrParseError, match="missing YAML frontmatter"):
            gai.parse_adr(f)

    def test_missing_title(self, tmp_path):
        f = tmp_path / "001-foo.md"
        f.write_text("---\nlang: zh\n---\n## 狀態\n✅ **Accepted** (v1.0.0)\n", encoding="utf-8")
        with pytest.raises(gai.AdrParseError, match="`title` missing"):
            gai.parse_adr(f)

    def test_missing_status_section(self, tmp_path):
        f = tmp_path / "001-foo.md"
        f.write_text(
            '---\ntitle: "ADR-001: Foo"\nlang: zh\n---\n# Foo\n## 背景\nno status here\n',
            encoding="utf-8",
        )
        with pytest.raises(gai.AdrParseError, match="missing `## 狀態`"):
            gai.parse_adr(f)

    def test_status_section_without_emoji_pattern(self, tmp_path):
        f = tmp_path / "001-foo.md"
        _write_adr(f, title="ADR-001: Foo", status_block="just plain text without the emoji-bold pattern")
        with pytest.raises(gai.AdrParseError, match="no `\\*\\*Status"):
            gai.parse_adr(f)

    def test_filename_pattern_enforced(self, tmp_path):
        f = tmp_path / "Misc-not-a-number.md"
        _write_adr(f, title="ADR-001: Foo", status_block="✅ **Accepted** (v1.0.0)")
        with pytest.raises(gai.AdrParseError, match="NNN-kebab-case"):
            gai.parse_adr(f)


# ---------------------------------------------------------------------------
# discover_adrs — exclusion rules
# ---------------------------------------------------------------------------
class TestDiscoverAdrs:
    def test_excludes_en_siblings(self, tmp_path):
        for name in ("001-foo.md", "001-foo.en.md", "002-bar.md", "002-bar.en.md"):
            (tmp_path / name).write_text("dummy", encoding="utf-8")
        files = gai.discover_adrs(tmp_path)
        assert [f.name for f in files] == ["001-foo.md", "002-bar.md"]

    def test_excludes_readme_and_dotfiles(self, tmp_path):
        (tmp_path / "001-foo.md").write_text("dummy", encoding="utf-8")
        (tmp_path / "README.md").write_text("dummy", encoding="utf-8")
        (tmp_path / ".keep").write_text("dummy", encoding="utf-8")
        (tmp_path / "draft.md").write_text("dummy", encoding="utf-8")
        files = gai.discover_adrs(tmp_path)
        assert [f.name for f in files] == ["001-foo.md"]

    def test_sorted_by_number(self, tmp_path):
        for name in ("020-ssot.md", "001-foo.md", "010-mid.md"):
            (tmp_path / name).write_text("dummy", encoding="utf-8")
        files = gai.discover_adrs(tmp_path)
        assert [f.name for f in files] == ["001-foo.md", "010-mid.md", "020-ssot.md"]


# ---------------------------------------------------------------------------
# render_table — golden output
# ---------------------------------------------------------------------------
class TestRenderTable:
    def test_two_entries_golden(self):
        entries = [
            gai.AdrEntry("001", "Foo Bar", "Accepted", "adr/001-foo-bar.md"),
            gai.AdrEntry("021", "Baz", "Proposed", "adr/021-baz.md"),
        ]
        out = gai.render_table(entries)
        assert out == (
            "| ADR | 標題 | 狀態 |\n"
            "|-----|------|------|\n"
            "| ADR-001 | [Foo Bar](adr/001-foo-bar.md) | ✅ Accepted |\n"
            "| ADR-021 | [Baz](adr/021-baz.md) | 🟡 Proposed |\n"
        )

    def test_grouped_by_topic(self):
        topics = topics_lib.parse_topics(_TOPICS)
        entries = [
            gai.AdrEntry("100", "告警", "Accepted", "adr/100-a.md"),
            gai.AdrEntry("300", "API", "Proposed", "adr/300-b.md"),
        ]
        out = gai.render_table(entries, "./", "zh", topics)
        assert out == (
            "**告警（100–199）**\n\n"
            "| ADR | 標題 | 狀態 |\n|-----|------|------|\n"
            "| ADR-100 | [告警](./100-a.md) | ✅ Accepted |\n\n"
            "**API（300–399）**\n\n"
            "| ADR | 標題 | 狀態 |\n|-----|------|------|\n"
            "| ADR-300 | [API](./300-b.md) | 🟡 Proposed |\n"
        )
        assert "**Alerting (100–199)**" in gai.render_table(entries, "./", "en", topics)

    def test_en_uses_sibling_title_and_link_else_zh(self):
        entries = [
            gai.AdrEntry("001", "中文", "Accepted", "adr/001-foo.md",
                         en_title="English", en_filename="001-foo.en.md"),
            gai.AdrEntry("002", "僅中文", "Accepted", "adr/002-bar.md"),
        ]
        out = gai.render_table(entries, "./", "en")
        assert out.splitlines()[0] == "| ADR | Title | Status |"
        assert "| ADR-001 | [English](./001-foo.en.md) |" in out
        assert "| ADR-002 | [僅中文](./002-bar.md) |" in out

    def test_parse_reads_en_sibling(self, tmp_path):
        zh = tmp_path / "001-foo.md"
        _write_adr(zh, title="ADR-001: 中文", status_block="✅ **Accepted**")
        (tmp_path / "001-foo.en.md").write_text(
            '---\ntitle: "ADR-001: English"\n---\n', encoding="utf-8")
        e = gai.parse_adr(zh)
        assert (e.en_title, e.en_filename) == ("English", "001-foo.en.md")


# ---------------------------------------------------------------------------
# replace_sentinel_block — wrap & idempotency
# ---------------------------------------------------------------------------
class TestReplaceSentinelBlock:
    def test_replaces_existing_block(self):
        content = (
            "intro\n"
            f"{gai.SENTINEL_START}\n"
            "old garbage table\n"
            f"{gai.SENTINEL_END}\n"
            "outro\n"
        )
        new = gai.replace_sentinel_block(content, "NEW TABLE\n")
        assert gai.SENTINEL_START in new
        assert gai.SENTINEL_END in new
        assert "NEW TABLE" in new
        assert "old garbage" not in new

    def test_adjacent_sentinels(self):
        content = f"a\n{gai.SENTINEL_START}\n{gai.SENTINEL_END}\nb\n"
        new = gai.replace_sentinel_block(content, "T\n")
        assert new == f"a\n{gai.SENTINEL_START}\nT\n\n{gai.SENTINEL_END}\nb\n"

    def test_missing_sentinel_raises(self):
        with pytest.raises(ValueError, match="Sentinel block missing"):
            gai.replace_sentinel_block("no markers here", "x\n")

    def test_idempotent(self):
        content = (
            f"prefix\n{gai.SENTINEL_START}\nold\n{gai.SENTINEL_END}\nsuffix\n"
        )
        once = gai.replace_sentinel_block(content, "fresh\n")
        twice = gai.replace_sentinel_block(once, "fresh\n")
        assert once == twice


# ---------------------------------------------------------------------------
# main() — end-to-end via subprocess (drift gate behavior)
# ---------------------------------------------------------------------------
class TestMainCli:
    @pytest.fixture
    def tiny_repo(self, tmp_path):
        """Stand up a tiny repo with 2 ADRs + a target doc with sentinels."""
        adr_dir = tmp_path / "adr"
        adr_dir.mkdir()
        _write_topic_adr(adr_dir, "100", "Alpha", "Accepted")
        _write_topic_adr(adr_dir, "101", "Beta", "Proposed")
        target = tmp_path / "arch.md"
        target.write_text(
            "# Hub\n\n"
            f"{gai.SENTINEL_START}\n"
            "stale stuff\n"
            f"{gai.SENTINEL_END}\n",
            encoding="utf-8",
        )
        return adr_dir, target

    def _run(self, *args, expect_returncode=0):
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        proc = subprocess.run(
            [sys.executable, str(_DX_DIR / "generate_adr_index.py"), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=30,
        )
        assert proc.returncode == expect_returncode, (
            f"exit={proc.returncode}\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
        )
        return proc

    def test_check_drift_exit_1(self, tiny_repo):
        adr_dir, target = tiny_repo
        proc = self._run(
            "--check", "--adr-dir", str(adr_dir), "--target", str(target),
            expect_returncode=1,
        )
        assert "DRIFT" in proc.stderr
        assert "make adr-index" in proc.stderr

    def test_write_then_check_clean(self, tiny_repo):
        adr_dir, target = tiny_repo
        self._run("--write", "--adr-dir", str(adr_dir), "--target", str(target))
        body = target.read_text(encoding="utf-8")
        assert "ADR-100" in body and "Alpha" in body
        assert "ADR-101" in body and "🟡 Proposed" in body
        # --check on freshly written file should pass.
        proc = self._run(
            "--check", "--adr-dir", str(adr_dir), "--target", str(target),
        )
        assert "OK" in proc.stdout

    def test_write_is_idempotent(self, tiny_repo):
        adr_dir, target = tiny_repo
        self._run("--write", "--adr-dir", str(adr_dir), "--target", str(target))
        once = target.read_text(encoding="utf-8")
        proc = self._run(
            "--write", "--adr-dir", str(adr_dir), "--target", str(target),
        )
        assert "no change" in proc.stdout
        assert target.read_text(encoding="utf-8") == once

    def test_write_forces_lf_newlines(self, tiny_repo):
        """Regen output must be LF on every platform — see PR #475 self-review
        issue A. Without atomic_write_text(newline='\\n'), Path.write_text on
        Windows translates '\\n' into '\\r\\n' and the same regen produces
        byte-different output across hosts; `.gitattributes eol=lf` masks the
        diff at commit time but the working-copy `--check` step still drifts.
        """
        adr_dir, target = tiny_repo
        self._run("--write", "--adr-dir", str(adr_dir), "--target", str(target))
        # Read in binary mode to bypass Python's universal-newlines translation;
        # we want to see exactly what bytes hit disk.
        raw = target.read_bytes()
        assert b"\r\n" not in raw, (
            "Regenerated file contains CRLF — atomic_write_text(newline='\\n') "
            "is supposed to force LF on every platform."
        )
        assert raw.endswith(b"\n"), "File should terminate with a final LF."

    def test_mode_flag_required(self, tiny_repo):
        adr_dir, target = tiny_repo
        # Neither --check nor --write → argparse exit code 2.
        proc = self._run(
            "--adr-dir", str(adr_dir), "--target", str(target),
            expect_returncode=2,
        )
        assert "one of the arguments" in proc.stderr or "required" in proc.stderr

    # #3980: the doc is read before it is rewritten. A --target that is not
    # there, or is a directory, is the caller's mistake: rc 2 and one line
    # naming the flag — not a traceback (which under pytest ends at the crash
    # code DA_TEST_CRASH_EXIT_CODE, not 2).
    @pytest.mark.parametrize("mode", ["--check", "--write"])
    def test_absent_target_is_named_not_a_traceback(self, tiny_repo, mode):
        adr_dir, target = tiny_repo
        absent = target.parent / "no-such-dir" / "arch.md"
        proc = self._run(mode, "--adr-dir", str(adr_dir), "--target", str(absent),
                         expect_returncode=2)
        assert "Traceback" not in proc.stderr
        assert "does not exist" in proc.stderr and "--target" in proc.stderr
        assert not absent.exists()

    def test_target_that_is_a_directory_is_named_not_a_traceback(self, tiny_repo):
        adr_dir, target = tiny_repo
        as_dir = target.parent / "as-dir.md"
        as_dir.mkdir()
        proc = self._run("--check", "--adr-dir", str(adr_dir), "--target", str(as_dir),
                         expect_returncode=2)
        assert "Traceback" not in proc.stderr
        assert "not a regular file" in proc.stderr and "--target" in proc.stderr

    # #3981: a FIFO is judged before it is read or written; opened, it would
    # block until the subprocess timeout.
    @pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs on this platform")
    @pytest.mark.parametrize("mode", ["--check", "--write"])
    def test_target_that_is_a_fifo_is_named_not_a_hang(self, tiny_repo, mode):
        adr_dir, target = tiny_repo
        fifo = target.parent / "fifo.md"
        os.mkfifo(fifo)
        proc = self._run(mode, "--adr-dir", str(adr_dir), "--target", str(fifo),
                         expect_returncode=2)
        assert "Traceback" not in proc.stderr
        assert "not a regular file" in proc.stderr and "--target" in proc.stderr


# ---------------------------------------------------------------------------
# Status consistency across frontmatter / `## 狀態` / `.en.md` (#2664)
# ---------------------------------------------------------------------------
def _write_en(path: Path, status_block: str) -> None:
    path.write_text(
        '---\ntitle: "ADR-001: Alpha"\nlang: en\n---\n\n# ADR-001: Alpha\n\n'
        f"## Status\n\n{status_block}\n\n## Context\n\nbody\n",
        encoding="utf-8",
    )


class TestStatusMismatches:
    def _entries(self, adr_dir):
        return [gai.parse_adr(p) for p in gai.discover_adrs(adr_dir)]

    def test_consistent_zh_and_en_is_clean(self, tmp_path):
        _write_adr(tmp_path / "001-alpha.md", title="ADR-001: Alpha",
                   status_block="✅ **Accepted** (v1.0.0)")
        # Emoji is not compared: 🟢 vs ✅ both mean Accepted.
        _write_en(tmp_path / "001-alpha.en.md", "🟢 **Accepted** (v1.0.0)")
        assert gai.status_mismatches(self._entries(tmp_path)) == []

    def test_frontmatter_disagrees_with_body(self, tmp_path):
        _write_adr(tmp_path / "001-alpha.md", title="ADR-001: Alpha",
                   status_block="✅ **Accepted**", fm_status="proposed")
        [line] = gai.status_mismatches(self._entries(tmp_path))
        assert "ADR-001" in line and "status: proposed" in line and "'Accepted'" in line

    @pytest.mark.parametrize("fm", ["Accepted", "in progress"])
    def test_frontmatter_not_spelled_as_planning_status(self, tmp_path, fm):
        # Normalised it would match, but the planning index compares verbatim
        # and silently drops the entry, so the gate must not normalise it.
        block = "✅ **Accepted**" if fm == "Accepted" else "🔵 **In Progress**"
        _write_adr(tmp_path / "001-alpha.md", title="ADR-001: Alpha",
                   status_block=block, fm_status=fm)
        [line] = gai.status_mismatches(self._entries(tmp_path))
        assert "is not one of" in line and "planning index drops" in line

    def test_status_outside_planning_vocabulary(self, tmp_path):
        # All three places agree, but `extended` is not a planning status.
        _write_adr(tmp_path / "001-alpha.md", title="ADR-001: Alpha",
                   status_block="🔵 **Extended**", fm_status="extended")
        [line] = gai.status_mismatches(self._entries(tmp_path))
        assert "status: extended" in line and "is not one of" in line

    def test_frontmatter_missing(self, tmp_path):
        _write_adr(tmp_path / "001-alpha.md", title="ADR-001: Alpha",
                   status_block="✅ **Accepted**", fm_status=None)
        [line] = gai.status_mismatches(self._entries(tmp_path))
        assert "no frontmatter `status:`" in line

    def test_en_disagrees_with_zh(self, tmp_path):
        _write_adr(tmp_path / "001-alpha.md", title="ADR-001: Alpha",
                   status_block="✅ **Accepted**")
        _write_en(tmp_path / "001-alpha.en.md", "🟡 **Proposed**")
        [line] = gai.status_mismatches(self._entries(tmp_path))
        assert "001-alpha.en.md" in line and "'Proposed'" in line

    def test_en_without_status_line(self, tmp_path):
        _write_adr(tmp_path / "001-alpha.md", title="ADR-001: Alpha",
                   status_block="✅ **Accepted**")
        _write_en(tmp_path / "001-alpha.en.md", "Accepted, without the marker")
        [line] = gai.status_mismatches(self._entries(tmp_path))
        assert "no `**Status**` line" in line

    def test_zh_only_adr_needs_no_en(self, tmp_path):
        _write_adr(tmp_path / "001-alpha.md", title="ADR-001: Alpha",
                   status_block="🟡 **Proposed**")
        assert gai.status_mismatches(self._entries(tmp_path)) == []

    def test_multiword_name_matches_hyphenated_frontmatter(self, tmp_path):
        _write_adr(tmp_path / "001-alpha.md", title="ADR-001: Alpha",
                   status_block="🔵 **In Progress**", fm_status="in-progress")
        assert gai.status_mismatches(self._entries(tmp_path)) == []

    @pytest.mark.parametrize("mode", ["--check", "--write"])
    def test_cli_exits_1_and_writes_nothing(self, tmp_path, mode):
        adr_dir = tmp_path / "adr"
        adr_dir.mkdir()
        _write_topic_adr(adr_dir, "100", "Alpha", "Accepted", fm_status="proposed")
        target = tmp_path / "arch.md"
        before = f"# Hub\n\n{gai.SENTINEL_START}\nstale\n{gai.SENTINEL_END}\n"
        target.write_text(before, encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(_DX_DIR / "generate_adr_index.py"), mode,
             "--adr-dir", str(adr_dir), "--target", str(target)],
            capture_output=True, text=True, encoding="utf-8", timeout=30,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        assert proc.returncode == 1, proc.stderr
        assert "STATUS MISMATCH: ADR-100" in proc.stderr
        assert target.read_text(encoding="utf-8") == before


# ---------------------------------------------------------------------------
# Real-corpus integration — guards the live drift gate
# ---------------------------------------------------------------------------
class TestRealCorpus:
    def test_all_shipped_adrs_parse(self):
        files = gai.discover_adrs()
        assert len(files) >= 20, "expected at least 20 ZH ADRs in docs/adr/"
        for f in files:
            entry = gai.parse_adr(f)
            assert entry.title, f"{f.name}: empty title"
            assert entry.status_emoji, f"{f.name}: empty emoji"
            assert entry.status_name, f"{f.name}: empty status name"

    def test_shipped_adrs_keep_the_numbering_conventions(self):
        entries = [gai.parse_adr(p) for p in gai.discover_adrs()]
        assert gai.convention_problems(entries, topics_lib.load_topics(REPO_ROOT)) == []

    def test_every_shipped_adr_is_in_the_reading_order_once(self):
        numbers = [gai.parse_adr(p).number for p in gai.discover_adrs()]
        sections = topics_lib.parse_reading(
            (REPO_ROOT / topics_lib.TOPICS_FILE).read_text(encoding="utf-8"))
        assert topics_lib.reading_problems(sections, numbers) == []

    def test_shipped_adrs_state_one_status(self):
        """If this fails, make the ADR's three status places agree (#2664)."""
        entries = [gai.parse_adr(p) for p in gai.discover_adrs()]
        assert gai.status_mismatches(entries) == []

    @pytest.mark.parametrize("target,prefix,lang", gai.DEFAULT_TARGETS,
                             ids=lambda v: v.name if isinstance(v, Path) else v)
    def test_live_targets_in_sync(self, target, prefix, lang):
        """If this fails, run `make adr-index` to regenerate the tables."""
        adr_files = gai.discover_adrs()
        entries = [gai.parse_adr(p) for p in adr_files]
        topics = topics_lib.load_topics(REPO_ROOT)
        current = target.read_text(encoding="utf-8")
        sections = topics_lib.parse_reading(
            (REPO_ROOT / topics_lib.TOPICS_FILE).read_text(encoding="utf-8"))
        new = gai.render_target(current, entries, target, prefix, lang, topics, sections)
        assert new == current, (
            f"ADR index in {target.name} is stale. Run `make adr-index` to refresh."
        )


# ---------------------------------------------------------------------------
# mkdocs.yml ADR nav (#4570)
# ---------------------------------------------------------------------------
def _yaml_load(text: str):
    """mkdocs.yml as YAML, its `!!python/name:` tags read as plain strings."""
    import yaml  # noqa: PLC0415

    class _Loader(yaml.SafeLoader):
        pass

    _Loader.add_multi_constructor("tag:yaml.org,2002:python/",
                                  lambda loader, suffix, node: suffix)
    return yaml.load(text, Loader=_Loader)  # noqa: S506  (SafeLoader subclass)


_MKDOCS = """\
plugins:
  - i18n:
      languages:
        - locale: en
          nav_translations:
            Home: Home
            # ADR_NAV_EN_START (generated)
            stale: stale
            # ADR_NAV_EN_END
nav:
  - Home: index.md
  - ADR:
      - Overview: adr/README.md
      # ADR_NAV_START (generated)
      - stale: adr/000-x.md
      # ADR_NAV_END
"""


def _entry(number, title, en_title=""):
    return gai.AdrEntry(number=number, title=title,
                        status_name="Accepted", rel_path=f"adr/{number}-x.md",
                        en_title=en_title, en_filename=f"{number}-x.en.md" if en_title else "")


class TestMkdocsNav:
    ENTRIES = [
        _entry("001", "嚴重度：Dedup", "Severity: Dedup # with a hash"),
        _entry("002", "只有中文版"),
        _entry("003", "Same Title", "Same Title"),
    ]

    def test_every_adr_is_a_nav_item_in_order_and_parses_as_yaml(self):
        doc = _yaml_load(gai.render_mkdocs(_MKDOCS, self.ENTRIES))
        adr = doc["nav"][1]["ADR"]
        assert adr == [{"Overview": "adr/README.md"},
                       {"ADR-001 嚴重度：Dedup": "adr/001-x.md"},
                       {"ADR-002 只有中文版": "adr/002-x.md"},
                       {"ADR-003 Same Title": "adr/003-x.md"}]

    def test_the_english_label_comes_from_the_en_title(self):
        doc = _yaml_load(gai.render_mkdocs(_MKDOCS, self.ENTRIES))
        tr = doc["plugins"][0]["i18n"]["languages"][0]["nav_translations"]
        # A ZH-only ADR keeps its label, as its page does; an equal label
        # needs no translation; a title holding ": " and " #" survives.
        assert tr == {"Home": "Home",
                      "ADR-001 嚴重度：Dedup": "ADR-001 Severity: Dedup # with a hash"}

    SECTIONS = [
        topics_lib.Section("later", "先讀", "First", "因為。", "Because.", ("003", "001")),
        topics_lib.Section("rest", "其餘", "Rest", "其他。", "Others.", ("002",)),
    ]

    def test_the_nav_is_grouped_and_ordered_by_the_reading_order(self):
        doc = _yaml_load(gai.render_mkdocs(_MKDOCS, self.ENTRIES, sections=self.SECTIONS))
        assert doc["nav"][1]["ADR"] == [
            {"Overview": "adr/README.md"},
            {"1. 先讀": [{"ADR-003 Same Title": "adr/003-x.md"},
                        {"ADR-001 嚴重度：Dedup": "adr/001-x.md"}]},
            {"2. 其餘": [{"ADR-002 只有中文版": "adr/002-x.md"}]}]
        tr = doc["plugins"][0]["i18n"]["languages"][0]["nav_translations"]
        assert (tr["1. 先讀"], tr["2. 其餘"]) == ("1. First", "2. Rest")

    def test_the_guide_lists_each_section_in_order(self):
        assert gai.render_reading(self.ENTRIES, "./", "zh", self.SECTIONS) == (
            "### 1. 先讀\n\n因為。\n\n1. [ADR-003 Same Title](./003-x.md)\n"
            "2. [ADR-001 嚴重度：Dedup](./001-x.md)\n\n"
            "### 2. 其餘\n\n其他。\n\n1. [ADR-002 只有中文版](./002-x.md)\n")
        en = gai.render_reading(self.ENTRIES, "./", "en", self.SECTIONS)
        assert en.startswith("### 1. First\n\nBecause.\n\n1. [ADR-003 Same Title](./003-x.en.md)\n")

    @pytest.mark.parametrize("target", [gai.ADR_DIR / "README.md", Path("docs/adr/README.md")])
    def test_a_readme_without_the_guide_markers_is_refused(self, target, monkeypatch):
        monkeypatch.chdir(REPO_ROOT)
        text = f"{gai.SENTINEL_START}\n{gai.SENTINEL_END}\n"
        with pytest.raises(ValueError, match="ADR_READING_START"):
            gai.render_target(text, self.ENTRIES, target, "./", "zh",
                              None, self.SECTIONS)

    def test_rendering_twice_changes_nothing(self):
        once = gai.render_mkdocs(_MKDOCS, self.ENTRIES)
        assert gai.render_mkdocs(once, self.ENTRIES) == once

    @pytest.mark.parametrize("broken", [
        _MKDOCS.replace("      # ADR_NAV_END\n", ""),
        _MKDOCS + "      # ADR_NAV_START again\n",
        _MKDOCS.replace("      # ADR_NAV_END", "    # ADR_NAV_END"),
    ], ids=["no-end", "two-starts", "end-indented-differently"])
    def test_a_broken_sentinel_pair_is_refused(self, broken):
        with pytest.raises(ValueError, match="ADR_NAV"):
            gai.render_mkdocs(broken, self.ENTRIES)

    def test_the_live_nav_lists_every_adr_once(self):
        """Every ADR file is reachable from the site nav, by the generated block."""
        doc = _yaml_load((REPO_ROOT / "mkdocs.yml").read_text(encoding="utf-8"))

        def paths(node):
            if isinstance(node, dict):
                for v in node.values():
                    yield from paths(v)
            elif isinstance(node, list):
                for v in node:
                    yield from paths(v)
            elif isinstance(node, str):
                yield node

        listed = [
            p for p in paths(doc["nav"])
            if p.startswith("adr/") and gai.ADR_FILE_RE.match(p[len("adr/"):])
        ]
        assert sorted(listed) == [f"adr/{p.name}" for p in gai.discover_adrs()]

    def test_the_drift_gate_renders_the_nav(self):
        """`--check` / `--write` (and `make adr-index`) cover mkdocs.yml: a nav
        left out of the default targets would go stale with nothing red."""
        assert (gai.MKDOCS_YML, "", "mkdocs") in gai.DEFAULT_TARGETS

    @pytest.mark.parametrize(
        "ch",
        ["\x7f", "\x80", "\x85", "\x9f", "\u2028", "\u2029", "\ufffe", "\uffff",
         "\t", "\\", '"'],
    )
    def test_a_title_with_a_character_yaml_reads_differently_round_trips(self, ch):
        entries = [_entry("001", f"a{ch}b", f"c{ch}d")]
        doc = _yaml_load(gai.render_mkdocs(_MKDOCS, entries))
        assert doc["nav"][1]["ADR"][1] == {f"ADR-001 a{ch}b": "adr/001-x.md"}
        tr = doc["plugins"][0]["i18n"]["languages"][0]["nav_translations"]
        assert tr[f"ADR-001 a{ch}b"] == f"ADR-001 c{ch}d"
