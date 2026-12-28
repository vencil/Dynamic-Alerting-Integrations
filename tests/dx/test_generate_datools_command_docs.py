"""Contract tests for scripts/tools/dx/generate_datools_command_docs.py (#4777).

The command grouping lives in one place — entrypoint.py's STAGES and each
Cmd's stage — and this generator writes it into README and the order of
cli-reference's command sections. These tests pin the rewrite (content is
moved, never lost or invented), its refusals, and that --check goes red on a
hand edit and green after --generate.
"""
import argparse
import shutil
import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
import generate_datools_command_docs as gen  # noqa: E402
from _cli_catalog import capture_in_child, describe_tables  # noqa: E402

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


def _parser():
    p = argparse.ArgumentParser()
    p.add_argument("tenant", help="Tenant ID")
    p.add_argument("--output", "-o", metavar="FILE", help="Write $OUT to conf.d/_defaults.yaml")
    p.add_argument("--period", default="30d", metavar="DURATION",
                   help="How far back (default: 30d)")
    p.add_argument("--format", choices=["text", "json"], default="text",
                   help="a | b_c <x> (default: text)")
    p.add_argument("--dir", required=True, help="Input")
    p.add_argument("--ci", action="store_true", help="CI mode")
    p.add_argument("--secret", help=argparse.SUPPRESS)
    return p


class TestArgsBlock:
    def test_tables_come_from_the_parser(self):
        block = gen.render_args_block("x", describe_tables(_parser()), "en")
        rows = [l for l in block.split("\n") if l.startswith("| `")]
        assert rows == [
            "| `<tenant>` | Tenant ID |",
            "| `-o, --output <FILE>` | Write `$OUT` to `conf.d/_defaults.yaml` | — |",
            "| `--period <DURATION>` | How far back | `30d` |",
            "| `--format {text\\|json}` | a \\| `b_c` &lt;x&gt; | `text` |",
            "| `--dir <DIR>` | Input | required |",
            "| `--ci` | CI mode | — |",
        ]
        assert "secret" not in block and "--help" not in block

    def test_a_metavar_listing_a_subset_of_the_choices_is_shown_as_choices(self):
        p = argparse.ArgumentParser()
        p.add_argument("--kind", choices=["a", "b", "refused"], metavar="{a,b}", help="Kind")
        block = gen.render_args_block("x", describe_tables(p), "en")
        assert "| `--kind {a\\|b}` | Kind | — |" in block.split("\n")

    @pytest.mark.parametrize("said, lang", [
        ("How far back (default: 7d)", "en"), ("往回看多久（預設：7d）", "zh")])
    def test_a_help_default_that_is_not_the_parser_default_is_refused(self, said, lang):
        p = argparse.ArgumentParser()
        p.add_argument("--period", default="30d", help=said)
        with pytest.raises(gen.DocShapeError, match="'7d'.*'30d'"):
            gen.render_args_block("x", describe_tables(p), lang)

    @pytest.mark.parametrize("default, said, ok", [
        (True, "true", True), (True, "True", True), (False, "false", True),
        (True, "false", False), (False, "true", False)])
    def test_a_switch_default_is_checked_against_the_help(self, default, said, ok):
        p = argparse.ArgumentParser()
        p.add_argument("--strict", action=argparse.BooleanOptionalAction, default=default,
                       help=f"Strict (default: {said})")
        if ok:
            assert f"| Strict | `{said.lower()}` |" in gen.render_args_block(
                "x", describe_tables(p), "en")
        else:
            with pytest.raises(gen.DocShapeError, match="x --strict"):
                gen.render_args_block("x", describe_tables(p), "en")

    def test_a_default_only_the_help_knows_fills_the_default_cell(self):
        p = argparse.ArgumentParser()
        p.add_argument("--prometheus", metavar="URL", help="URL（預設：$PROMETHEUS_URL）")
        block = gen.render_args_block("x", describe_tables(p), "zh")
        assert "| `--prometheus <URL>` | URL | `$PROMETHEUS_URL` |" in block

    @pytest.mark.parametrize("default, refused", [
        ("7d", True), (0, True), (None, False), (False, False), ("", False)])
    def test_a_parser_default_the_help_leaves_out_is_refused(self, default, refused):
        p = argparse.ArgumentParser()
        p.add_argument("--lookback", default=default, help="Lookback period")
        if refused:
            with pytest.raises(gen.DocShapeError, match="x --lookback.*沒寫預設值"):
                gen.render_args_block("x", describe_tables(p), "en")
        else:
            assert "| Lookback period | — |" in gen.render_args_block("x", describe_tables(p), "en")

    def test_an_option_without_help_is_refused(self):
        p = argparse.ArgumentParser()
        p.add_argument("--bare")
        with pytest.raises(gen.DocShapeError, match="x --bare"):
            gen.render_args_block("x", describe_tables(p), "zh")

    def test_each_sub_command_has_its_own_tables(self):
        p = argparse.ArgumentParser()
        sub = p.add_subparsers()
        sub.add_parser("one").add_argument("--a", help="A")
        sub.add_parser("two").add_argument("--b", help="B")
        block = gen.render_args_block("x", describe_tables(p), "en")
        assert block.index("**Options: `one`**") < block.index("`--a <A>`") \
            < block.index("**Options: `two`**") < block.index("`--b <B>`")

    @pytest.mark.parametrize("body, match", [
        ("#### a-cmd\n\n@S\n\n#### b-cmd\n", "沒有對應"),
        ("#### a-cmd\n\n@S\n", "沒有對應"),
        ("#### a-cmd\n\n@E\n", "前面沒有"),
        ("#### Rollback\n\n@S\n@E\n", "必須在命令章節裡"),
        ("#### a-cmd\n\n@S\n@E\n@S\n@E\n", "最多一個"),
    ])
    def test_misplaced_sentinels_are_refused(self, body, match):
        body = body.replace("@S", gen.ARGS_START).replace("@E", gen.ARGS_END)
        with pytest.raises(gen.DocShapeError, match=match):
            gen.args_commands(body, TABLE, REPO_ROOT / "docs" / "x.md")

    def test_both_languages_are_read_in_their_own_language(self):
        zh = capture_in_child("zh", "tables")["check-alert"][0]["args"][1]
        en = capture_in_child("en", "tables")["check-alert"][0]["args"][1]
        assert (zh["help"], en["help"]) == ("租戶 ID", "Tenant ID")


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

    def test_a_hand_edit_of_an_option_table_is_red(self, repo_copy, monkeypatch, capsys):
        zh = repo_copy["zh"]
        text = zh.read_text(encoding="utf-8")
        edited = text.replace("| `--warn-days <N>` | ", "| `--warn-days <N>` | 手改 ", 1)
        assert edited != text
        zh.write_text(edited, encoding="utf-8")
        assert _main(monkeypatch, "--check") == 1
        assert _main(monkeypatch, "--generate") == 0
        assert zh.read_text(encoding="utf-8") == text

    def test_an_args_block_in_one_language_only_is_refused(self, repo_copy, monkeypatch, capsys):
        en = repo_copy["en"]
        text = en.read_text(encoding="utf-8")
        a, b = text.index(gen.ARGS_START), text.index(gen.ARGS_END) + len(gen.ARGS_END)
        en.write_text(text[:a] + text[b:], encoding="utf-8")
        assert _main(monkeypatch, "--check") == 2
        assert "只有一種語言" in capsys.readouterr().err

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
