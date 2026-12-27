"""Contract tests for scripts/tools/dx/generate_datools_command_docs.py (#4777).

The command grouping lives in one place — entrypoint.py's STAGES and each
Cmd's stage — and this generator writes it into README and the order of
cli-reference's command sections. These tests pin the rewrite (content is
moved, never lost or invented), its refusals, and that --check goes red on a
hand edit and green after --generate.
"""
import shutil
import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
import generate_datools_command_docs as gen  # noqa: E402

TABLE = {
    "b-cmd": {"script": "b.py", "stage": "one", "zh": "乙 | 管", "en": "B"},
    "a-cmd": {"script": "a.py", "stage": "two", "zh": "甲\n第二行", "en": "A"},
    "c-cmd": {"script": "c.py", "stage": "one", "zh": "丙", "en": "C"},
}
STAGES = {"one": ("One", "第一階段", "Stage one"),
          "two": ("Two", "第二階段", "Stage two")}

DOC = textwrap.dedent("""\
    # Title

    ## 命令詳解

    Intro text kept.

    ### Old Group

    #### a-cmd

    A body.

    #### Rollback 程序

    Follows a-cmd.

    ### Another Old Group

    #### c-cmd

    ```bash
    #### not-a-heading
    ## nor this
    ```

    #### b-cmd

    B body.

    ---

    ## 環境變數

    Tail kept.
""")


def _reorder(text=DOC, lang="zh"):
    return gen.reorder_details(text, lang, TABLE, STAGES, REPO_ROOT / "docs" / "x.md")


class TestReorder:
    def test_regroups_by_stage_in_table_order(self):
        out = _reorder()
        assert out.index("### One — 第一階段") < out.index("#### b-cmd") \
            < out.index("#### c-cmd") < out.index("### Two — 第二階段") \
            < out.index("#### a-cmd") < out.index("## 環境變數")
        assert "Old Group" not in out

    def test_moves_content_without_losing_or_adding_lines(self):
        def body(text):
            return sorted(l for l in text.split("\n")
                          if l.strip() and not l.startswith("### "))
        assert body(_reorder()) == body(DOC)

    def test_a_non_command_heading_travels_with_the_command_before_it(self):
        out = _reorder()
        assert out.index("#### a-cmd") < out.index("#### Rollback 程序") \
            < out.index("Follows a-cmd.")

    def test_fenced_lines_are_not_headings(self):
        out = _reorder()
        assert out.index("#### c-cmd") < out.index("#### not-a-heading") < out.index("### Two")
        assert "Tail kept." in out and out.startswith("# Title\n\n## 命令詳解\n\nIntro text kept.\n")

    def test_idempotent(self):
        once = _reorder()
        assert _reorder(once) == once

    def test_english_uses_the_english_heading_and_gist(self):
        out = _reorder(DOC.replace("## 命令詳解", "## Command Reference"), lang="en")
        assert "### One — Stage one" in out

    @pytest.mark.parametrize("edit, match", [
        (lambda d: d.replace("#### b-cmd\n\nB body.\n", ""), "缺少命令章節：b-cmd"),
        (lambda d: d.replace("#### b-cmd", "#### a-cmd"), "`#### a-cmd` 出現兩次"),
        (lambda d: d.replace("### Old Group\n\n#### a-cmd", "### Old Group\n\n#### Stray\n\n#### a-cmd"),
         "不是命令名"),
        (lambda d: d.replace("### Another Old Group\n", "### Another Old Group\n\nOrphan prose.\n"),
         "階段標題與第一個命令之間有內文"),
        (lambda d: d.replace("## 命令詳解", "## Something"), "找不到"),
    ], ids=["missing", "duplicate", "stray-heading", "orphan-prose", "no-section"])
    def test_refuses_what_it_cannot_place(self, edit, match):
        with pytest.raises(gen.DocShapeError, match=match):
            _reorder(edit(DOC))


class TestReadmeBlock:
    def test_map_and_tables(self):
        core = {"t": ("租戶", "Tenant", ("a-cmd", "b-cmd"))}
        block = gen.render_readme_block(TABLE, STAGES, core)
        assert "**租戶**\n\n| 命令 | 用途 |\n|------|------|\n| [`a-cmd`]" in block
        ref = "../../docs/cli-reference.md"
        assert f"| **One** | 第一階段 | [`b-cmd`]({ref}#b-cmd)、[`c-cmd`]({ref}#c-cmd) |" in block
        assert "| **Two** |" in block
        # Multi-line help joins; a pipe is escaped so the row keeps its cells.
        assert "| [`a-cmd`](../../docs/cli-reference.md#a-cmd) | 甲 第二行 |" in block
        assert "乙 \\| 管" in block
        assert block.endswith("\n")

    def test_core_table_links_every_core_command_in_order(self):
        core = {"r": ("甲方", "Side A", ("c-cmd", "a-cmd"))}
        assert gen.render_core_table(core, "en").splitlines()[2:] == [
            "| **Side A** | [`c-cmd`](#c-cmd) · [`a-cmd`](#a-cmd) |"]
        assert "**甲方**" in gen.render_core_table(core, "zh")

    def test_sentinel_replacement_is_idempotent_and_named_when_absent(self):
        doc = f"x\n{gen.SENTINEL_START}\nold\n{gen.SENTINEL_END}\ny\n"
        once = gen.replace_sentinel_block(doc, "new\n", REPO_ROOT / "r.md")
        assert once == f"x\n{gen.SENTINEL_START}\nnew\n{gen.SENTINEL_END}\ny\n"
        assert gen.replace_sentinel_block(once, "new\n", REPO_ROOT / "r.md") == once
        with pytest.raises(gen.DocShapeError, match="sentinel"):
            gen.replace_sentinel_block("x\n", "new\n", REPO_ROOT / "r.md")


class TestRealTable:
    def test_every_command_is_in_exactly_one_stage_and_every_stage_is_used(self):
        table, stages, _core = gen.load_table()
        grouped = gen.commands_by_stage(table, stages)
        flat = [c for cmds in grouped.values() for c in cmds]
        assert sorted(flat) == sorted(table)
        assert all(grouped.values())

    def test_stage_headings_do_not_collide_with_command_anchors(self):
        """`### Validate` would slug to #validate, the `validate` command's
        anchor; the gist in the heading keeps them apart."""
        table, stages, _core = gen.load_table()
        for name, zh, en in stages.values():
            for gist in (zh, en):
                assert gen.stage_heading(name, gist).lower() not in {
                    f"### {c}" for c in table}


@pytest.fixture
def repo_copy(tmp_path, monkeypatch):
    """The three docs copied out, the module pointed at the copies."""
    paths = {}
    for key, src in (("readme", gen.README), ("zh", gen.CLI_REF["zh"]), ("en", gen.CLI_REF["en"])):
        dst = tmp_path / src.relative_to(gen.REPO_ROOT)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, dst)
        paths[key] = dst
    monkeypatch.setattr(gen, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gen, "README", paths["readme"])
    monkeypatch.setattr(gen, "CLI_REF", {"zh": paths["zh"], "en": paths["en"]})
    return paths


def _main(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["generate_datools_command_docs.py", *argv])
    return gen.main()


class TestCli:
    def test_committed_docs_are_current(self, repo_copy, monkeypatch, capsys):
        assert _main(monkeypatch, "--check") == 0

    @pytest.mark.parametrize("which", ["readme", "zh", "en"])
    def test_a_hand_edit_is_red_and_generate_makes_it_green(self, repo_copy, monkeypatch, which, capsys):
        path = repo_copy[which]
        text = path.read_text(encoding="utf-8")
        if which == "readme":
            edited = text.replace("| [`guard`]", "| [`guard-renamed`]", 1)
        else:
            # Swap two command sections' order inside one stage.
            a, b = text.index("#### lint\n"), text.index("#### analyze-gaps\n")
            end = text.index("#### validate-config\n")
            edited = text[:a] + text[b:end] + text[a:b] + text[end:]
        assert edited != text
        path.write_text(edited, encoding="utf-8")
        assert _main(monkeypatch, "--check") == 1
        assert "已過期" in capsys.readouterr().out
        assert _main(monkeypatch, "--generate") == 0
        assert path.read_text(encoding="utf-8") == text
        assert _main(monkeypatch, "--check") == 0

    def test_an_unplaceable_doc_is_a_caller_error_and_writes_nothing(self, repo_copy, monkeypatch, capsys):
        readme = repo_copy["readme"].read_text(encoding="utf-8")
        zh = repo_copy["zh"]
        zh.write_text(zh.read_text(encoding="utf-8").replace("#### diagnose\n", "#### diagnose-gone\n"),
                      encoding="utf-8")
        repo_copy["readme"].write_text(readme.replace("| [`guard`]", "| [`x`]", 1), encoding="utf-8")
        assert _main(monkeypatch, "--generate") == 2
        assert "缺少命令章節：diagnose" in capsys.readouterr().err
        # Judged before any write: the README's drift is left as it was.
        assert "| [`x`]" in repo_copy["readme"].read_text(encoding="utf-8")
