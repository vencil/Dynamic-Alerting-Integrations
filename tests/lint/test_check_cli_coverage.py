#!/usr/bin/env python3
"""Tests for check_cli_coverage.py — CLI command coverage lint."""

import json
import textwrap

import pytest

import check_cli_coverage as cc  # noqa: E402
from _lint_helpers import parse_command_map_keys  # noqa: E402
from _lib_exitcodes import emit_result  # noqa: E402  (#3216: in-process main() → exit status)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def tmp_entrypoint(tmp_path):
    """Create a minimal entrypoint.py with COMMAND_MAP."""
    content = textwrap.dedent("""\
        COMMAND_MAP = {
            "check-alert": "check_alert.py",
            "diagnose": "diagnose.py",
            "scaffold": "scaffold_tenant.py",
        }
    """)
    p = tmp_path / "entrypoint.py"
    p.write_text(content, encoding="utf-8")
    return p


@pytest.fixture
def tmp_cheat_sheet(tmp_path):
    """Create a minimal cheat-sheet.md."""
    content = textwrap.dedent("""\
        | Command | Description |
        |---------|-------------|
        | `check-alert` | Query alert status |
        | `diagnose` | Health check |
        | `scaffold` | Generate config |
    """)
    p = tmp_path / "cheat-sheet.md"
    p.write_text(content, encoding="utf-8")
    return p


@pytest.fixture
def tmp_cli_reference(tmp_path):
    """Create a minimal cli-reference.md."""
    content = textwrap.dedent("""\
        ## Commands

        #### check-alert

        Description here.

        #### diagnose

        Description here.

        #### scaffold

        Description here.
    """)
    p = tmp_path / "cli-reference.md"
    p.write_text(content, encoding="utf-8")
    return p


@pytest.fixture
def tmp_component_readme(tmp_path):
    """Create a minimal component README with command tables.

    Mirrors the v2.8.0+ da-tools README structure: §4 Command Reference
    uses tables where the first cell is `command-name` (sometimes with a
    trailing ✨v2.8.0 badge), description in 2nd cell, min args in 3rd —
    which may itself contain backtick-quoted subcommand names that the
    parser MUST NOT count as top-level commands.
    """
    content = textwrap.dedent("""\
        # da-tools (v2.7.0)

        ## 4. Command Reference

        ### 4.1 Discover

        | 命令 | 用途 | 最小參數 |
        |------|------|----------|
        | `check-alert` | Query alert | `<alert> <tenant>` |
        | `diagnose` | Health check | `<tenant>` |
        | `parser` ✨v2.8.0 | Parse PromRule | `import <file>` |

        ### 4.2 Onboard

        | 命令 | 用途 | 最小參數 |
        |------|------|----------|
        | `scaffold` | Generate config | `--tenant <name>` |
    """)
    p = tmp_path / "README.md"
    p.write_text(content, encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# TestParseCommandMap
# ---------------------------------------------------------------------------

class TestParseCommandMap:
    def test_basic(self, tmp_entrypoint):
        result = parse_command_map_keys(tmp_entrypoint)
        assert result == {"check-alert", "diagnose", "scaffold"}

    def test_with_comments(self, tmp_path):
        content = textwrap.dedent("""\
            COMMAND_MAP = {
                # Group A
                "check-alert": "check_alert.py",
                # Group C
                "lint": "lint_custom_rules.py",
            }
        """)
        p = tmp_path / "ep.py"
        p.write_text(content, encoding="utf-8")
        result = parse_command_map_keys(p)
        assert result == {"check-alert", "lint"}

    def test_empty_map(self, tmp_path):
        content = "COMMAND_MAP = {\n}\n"
        p = tmp_path / "ep.py"
        p.write_text(content, encoding="utf-8")
        result = parse_command_map_keys(p)
        assert result == set()

    def test_no_command_map(self, tmp_path):
        p = tmp_path / "ep.py"
        p.write_text("print('hello')\n", encoding="utf-8")
        result = parse_command_map_keys(p)
        assert result == set()


# ---------------------------------------------------------------------------
# TestParseHelpText
# ---------------------------------------------------------------------------

class TestParseHelpText:
    def test_basic(self):
        text = ("Commands:\n"
                "    check-alert       Query alert\n"
                "    diagnose          Health check\n"
                "    scaffold          Generate config\n")
        assert cc.parse_help_text_commands(text) == {
            "check-alert", "diagnose", "scaffold"}

    def test_filters_non_commands(self):
        text = textwrap.dedent("""\
            Usage:
                da-tools <command>
            Commands:
                check-alert    query
            Global environment variables:
                PROMETHEUS_URL  endpoint
                DA_LANG         language
        """)
        result = cc.parse_help_text_commands(text)
        assert result == {"check-alert"}

    def test_an_empty_description_does_not_swallow_the_next_row(self):
        """The row is still not a command (it has no text), but the next one is."""
        text = ("Commands:\n"
                "    validate-config   \n"
                "    config-diff       Directory-level diff\n")
        assert cc.parse_help_text_commands(text) == {"config-diff"}


_TABLE_SRC = textwrap.dedent("""\
    from typing import NamedTuple


    class Cmd(NamedTuple):
        script: str
        stage: str
        zh: str
        en: str


    STAGES = {
        "a": ("A", "階段 A", "Stage A"),
    }
    COMMANDS = {
        "check-alert": Cmd("check_alert.py", "a", "查詢", "Query"),
        "diagnose": Cmd("diagnose.py", stage="a", zh="健康", en="Health"),
    }
    CORE_COMMANDS = {
        "tenant": ("租戶", "Tenant", ("check-alert", "diagnose")),
    }
""")


class TestCommandTable:
    """The COMMANDS table, read with ast — and every way it can be wrong."""

    def test_reads_rows_positional_and_keyword(self):
        from _lint_helpers import parse_command_table_text, parse_command_stages_text
        table = parse_command_table_text(_TABLE_SRC)
        assert table == {
            "check-alert": {"script": "check_alert.py", "stage": "a",
                            "zh": "查詢", "en": "Query"},
            "diagnose": {"script": "diagnose.py", "stage": "a",
                         "zh": "健康", "en": "Health"},
        }
        assert parse_command_stages_text(_TABLE_SRC) == {
            "a": ("A", "階段 A", "Stage A")}
        assert cc.check_command_table(table, parse_command_stages_text(_TABLE_SRC)) == []

    def test_a_syntax_error_is_named_not_reported_as_a_missing_table(self):
        from _lint_helpers import CommandTableError, parse_command_table_text
        with pytest.raises(CommandTableError, match="not valid Python"):
            parse_command_table_text("COMMANDS = {\n")

    @pytest.mark.parametrize("row", [
        'Cmd("x.py", "a", NAME, "en")',      # not a literal
        'Cmd("x.py", "a", "zh")',            # a field missing
        'make("x.py", "a", "zh", "en")',     # not a Cmd row
        'Cmd("x.py", "a", "zh", "en", "z")', # too many
    ])
    def test_a_row_it_cannot_read_raises(self, row):
        from _lint_helpers import CommandTableError, parse_command_table_text
        src = _TABLE_SRC.replace('Cmd("check_alert.py", "a", "查詢", "Query")', row)
        with pytest.raises(CommandTableError):
            parse_command_table_text(src)

    @pytest.mark.parametrize("src, match", [
        # A second assignment: which one the dispatcher uses is not the
        # reader's to guess.
        (_TABLE_SRC + "COMMANDS = {}\n", "assigns COMMANDS 2 time"),
        (_TABLE_SRC + "COMMANDS = dict(COMMANDS)\n", "assigns COMMANDS 2 time"),
        # Built, not written: the rows are not in the source to read.
        (_TABLE_SRC.split("COMMANDS = {")[0] + "COMMANDS = build_table()\n",
         "not as a dict literal"),
        (_TABLE_SRC.replace('"diagnose": Cmd(', '**EXTRA, "diagnose": Cmd('),
         "unpacking is not a row"),
        (_TABLE_SRC.replace('zh="健康", en="Health"', 'zh="健康", en="Health", lang="x"'),
         "unknown or repeated field 'lang'"),
        (_TABLE_SRC.replace('Cmd("diagnose.py", stage="a",', 'Cmd("diagnose.py", "a", stage="a",'),
         "unknown or repeated field 'stage'"),
        # Python keeps the last of two equal keys; the reader must not.
        (_TABLE_SRC.replace('"diagnose": Cmd(', '"check-alert": Cmd('),
         "'check-alert' is given twice"),
    ], ids=["assigned-twice", "reassigned-by-call", "built-by-call",
            "unpacking", "unknown-keyword", "repeated-field", "duplicate-key"])
    def test_a_table_it_cannot_read_unambiguously_raises(self, src, match):
        from _lint_helpers import CommandTableError, parse_command_table_text
        with pytest.raises(CommandTableError, match=match):
            parse_command_table_text(src)

    @pytest.mark.parametrize("stages, match", [
        ('STAGES = {\n    **BASE,\n    "a": ("A", "A", "A"),\n}\n', "unpacking is not a stage"),
        ('STAGES = {\n    "a": ("A", "zh"),\n}\n', r"STAGES\['a'\]: not a \(name, zh, en\) triple"),
        ('STAGES = {\n    "a": ["A", "zh", "en"],\n}\n', r"STAGES\['a'\]: not a \(name, zh, en\) triple"),
        ('STAGES = {\n    "a": ("A", "zh", EN),\n}\n', r"STAGES\['a'\]\[2\]: not a string literal"),
    ], ids=["unpacking", "two-parts", "list-not-tuple", "gist-not-literal"])
    def test_stages_it_cannot_read_raise(self, stages, match):
        from _lint_helpers import CommandTableError, parse_command_stages_text
        with pytest.raises(CommandTableError, match=match):
            parse_command_stages_text(stages)

    def test_stages_absent_or_unparseable_is_none(self):
        """None, not {}: the caller tells "no STAGES" from "STAGES with no
        stages". Invalid Python is the table reader's to name (it runs
        first and raises), so the stages reader does not raise a second time."""
        from _lint_helpers import parse_command_stages_text
        assert parse_command_stages_text('COMMAND_MAP = {}\n') is None
        assert parse_command_stages_text("STAGES = {\n") is None
        assert parse_command_stages_text("STAGES = {}\n") == {}

    def test_parse_command_table_of_a_file_without_the_table_raises(self, tmp_path):
        """The path reader is for HEAD's entrypoint, which has the table: a
        file without it is an error there, not the legacy fallback."""
        from _lint_helpers import CommandTableError, parse_command_table
        legacy = tmp_path / "entrypoint.py"
        legacy.write_text('COMMAND_MAP = {\n    "a": "a.py",\n}\n', encoding="utf-8")
        with pytest.raises(CommandTableError, match="no COMMANDS table"):
            parse_command_table(legacy)
        good = tmp_path / "good.py"
        good.write_text(_TABLE_SRC, encoding="utf-8")
        assert list(parse_command_table(good)) == ["check-alert", "diagnose"]

    def test_a_source_without_the_table_is_none_not_empty(self):
        from _lint_helpers import parse_command_map_text, parse_command_table_text
        legacy = 'COMMAND_MAP = {\n    "check-alert": "check_alert.py",\n}\n'
        assert parse_command_table_text(legacy) is None
        # An entrypoint from before the table (a tag) still reads.
        assert parse_command_map_text(legacy) == {"check-alert": "check_alert.py"}

    def test_missing_help_text_and_undeclared_stage_are_errors(self):
        table = {"x": {"script": "x.py", "stage": "a", "zh": " ", "en": "X"},
                 "y": {"script": "y.py", "stage": "nope", "zh": "Y", "en": ""}}
        stages = {"a": ("A", "A", "A"), "empty": ("E", "E", "E")}
        msgs = [m for _, m in cc.check_command_table(table, stages)]
        assert any("'x'" in m and "empty zh help" in m for m in msgs), msgs
        assert any("'y'" in m and "empty en help" in m for m in msgs), msgs
        assert any("'nope' is not in STAGES" in m for m in msgs), msgs
        assert any("STAGES['empty']: no command" in m for m in msgs), msgs

    def test_help_rows_both_directions(self):
        texts = {"zh": "    a   x\n    ghost   y\n", "en": "    a   x\n"}
        msgs = [m for _, m in cc.check_help_rows({"a", "b"}, texts)]
        assert "entrypoint help text (zh): missing `b`" in msgs
        assert "entrypoint help text (en): missing `b`" in msgs
        assert any("(zh): lists `ghost`" in m for m in msgs), msgs

    def test_a_stage_with_a_blank_gist_is_named_by_language(self):
        """A stage gist blank in one language prints an empty heading in
        that language's help only — the error says which one."""
        table = {"x": {"script": "x.py", "stage": "a", "zh": "X", "en": "X"}}
        msgs = [m for _, m in cc.check_command_table(table, {"a": ("A", "A", "  ")})]
        assert msgs == ["STAGES['a']: empty en"]

    def test_core_commands_read_back(self):
        from _lint_helpers import parse_core_commands_text
        assert parse_core_commands_text(_TABLE_SRC) == {
            "tenant": ("租戶", "Tenant", ("check-alert", "diagnose"))}
        assert parse_core_commands_text("STAGES = {}\n") is None

    @pytest.mark.parametrize("src, match", [
        ('CORE_COMMANDS = {\n    **BASE,\n}\n', "unpacking is not an audience"),
        ('CORE_COMMANDS = {\n    "t": ("T", "T", NAMES),\n}\n', "triple"),
        ('CORE_COMMANDS = {\n    "t": ("T", "T", (NAME,)),\n}\n', "not a string literal"),
    ])
    def test_core_commands_must_be_literal(self, src, match):
        from _lint_helpers import CommandTableError, parse_core_commands_text
        with pytest.raises(CommandTableError, match=match):
            parse_core_commands_text(src)

    def test_core_list_faults_are_named(self):
        table = {c: {} for c in "abcdef"}
        good = {"t": ("T", "T", tuple("abcde"))}
        assert cc.check_core_commands(good, table) == []
        msgs = [m for _, m in cc.check_core_commands(
            {"x": ("", "X", tuple("aabz"))}, table)]
        assert msgs == ["CORE_COMMANDS['x']: empty name",
                        "CORE_COMMANDS['x']: 4 commands; keep 5 to 8",
                        "CORE_COMMANDS['x']: 'a' is given twice",
                        "CORE_COMMANDS['x']: 'z' is not in COMMANDS"]


class TestRunAllChecksEntrypointFaults:
    """run_all_checks against an entrypoint it cannot fully read: each fault is
    reported by name, never read as "no commands" (which would pass every doc)
    nor as "no help rows" (which would flag every command as missing)."""

    @pytest.fixture
    def entrypoint(self, tmp_path, monkeypatch):
        path = tmp_path / "entrypoint.py"
        monkeypatch.setattr(cc, "ENTRYPOINT_PATH", path)
        for attr in ("CHEAT_SHEET_ZH", "CHEAT_SHEET_EN", "CLI_REF_ZH",
                     "CLI_REF_EN", "COMPONENT_README"):
            monkeypatch.setattr(cc, attr, tmp_path / f"absent-{attr}.md")
        return path

    def test_invalid_python_stops_with_the_parse_error(self, entrypoint):
        entrypoint.write_text("COMMANDS = {\n", encoding="utf-8")
        errors = cc.run_all_checks()
        assert len(errors) == 1, errors
        sev, msg = errors[0]
        assert sev == "error"
        assert msg.startswith("COMMANDS / STAGES / CORE_COMMANDS unreadable: ")
        assert "not valid Python" in msg

    def test_a_legacy_entrypoint_without_the_table_is_an_error(self, entrypoint):
        entrypoint.write_text(
            'COMMAND_MAP = {\n    "check-alert": "check_alert.py",\n}\n',
            encoding="utf-8")
        assert cc.run_all_checks() == [("error", "COMMANDS is empty or missing")]

    def test_a_table_without_stages_is_an_error(self, entrypoint):
        src = _TABLE_SRC.replace(
            'STAGES = {\n    "a": ("A", "階段 A", "Stage A"),\n}\n', "")
        assert "STAGES" not in src
        entrypoint.write_text(src, encoding="utf-8")
        assert cc.run_all_checks() == [("error", "STAGES is missing")]

    def test_a_table_without_core_commands_is_an_error(self, entrypoint):
        entrypoint.write_text(_TABLE_SRC.split("CORE_COMMANDS")[0], encoding="utf-8")
        assert cc.run_all_checks() == [("error", "CORE_COMMANDS is empty or missing")]

    def test_help_that_cannot_render_is_reported_not_read_as_empty(self, entrypoint):
        # _TABLE_SRC is a readable table but has no _build_help_text.
        entrypoint.write_text(_TABLE_SRC, encoding="utf-8")
        msgs = [m for s, m in cc.run_all_checks() if s == "error"]
        assert any(m.startswith("entrypoint help text could not be rendered: "
                                "AttributeError") for m in msgs), msgs
        # No per-row "missing" errors: an unrendered help has no rows to judge.
        assert not any(m.startswith("entrypoint help text (") for m in msgs), msgs

    def test_main_ci_fails_on_an_unreadable_entrypoint(self, entrypoint, capsys,
                                                       cli_argv):
        entrypoint.write_text("COMMANDS = {\n", encoding="utf-8")
        cli_argv("check_cli_coverage.py", "--ci", "--json")
        report = cc.main()
        assert emit_result(report) == 1
        data = json.loads(capsys.readouterr().out)
        assert data["command_count"] == 0
        assert data["status"] == "fail"
        assert any("unreadable" in e["message"] for e in data["errors"])


# ---------------------------------------------------------------------------
# TestParseCheatSheet
# ---------------------------------------------------------------------------

class TestParseCheatSheet:
    def test_basic(self, tmp_cheat_sheet):
        result = cc.parse_cheat_sheet_commands(tmp_cheat_sheet)
        assert result == {"check-alert", "diagnose", "scaffold"}

    def test_header_row_excluded(self, tmp_path):
        content = "| Command | Description |\n|---------|-------------|\n"
        p = tmp_path / "cs.md"
        p.write_text(content, encoding="utf-8")
        result = cc.parse_cheat_sheet_commands(p)
        assert result == set()

    def test_missing_file(self, tmp_path):
        result = cc.parse_cheat_sheet_commands(tmp_path / "nope.md")
        assert result == set()


# ---------------------------------------------------------------------------
# TestParseCliReference
# ---------------------------------------------------------------------------

class TestParseCliReference:
    def test_basic(self, tmp_cli_reference):
        result = cc.parse_cli_reference_commands(tmp_cli_reference)
        assert result == {"check-alert", "diagnose", "scaffold"}

    def test_ignores_h2_and_h3(self, tmp_path):
        content = textwrap.dedent("""\
            ## Commands
            ### Prometheus API
            #### check-alert
            desc
        """)
        p = tmp_path / "cr.md"
        p.write_text(content, encoding="utf-8")
        result = cc.parse_cli_reference_commands(p)
        assert result == {"check-alert"}

    def test_missing_file(self, tmp_path):
        result = cc.parse_cli_reference_commands(tmp_path / "nope.md")
        assert result == set()


# ---------------------------------------------------------------------------
# TestParseComponentReadme
# ---------------------------------------------------------------------------

class TestParseComponentReadme:
    def test_basic(self, tmp_component_readme):
        result = cc.parse_component_readme_commands(tmp_component_readme)
        assert result == {"check-alert", "diagnose", "parser", "scaffold"}

    def test_emoji_badge_tolerated(self, tmp_path):
        content = "| `parser` ✨v2.8.0 | desc | flags |\n"
        p = tmp_path / "r.md"
        p.write_text(content, encoding="utf-8")
        result = cc.parse_component_readme_commands(p)
        assert result == {"parser"}

    def test_subcommand_in_third_cell_ignored(self, tmp_path):
        # Third-cell `import <file>` is a subcommand mention, not a
        # top-level command. The lint anchors on first-cell only.
        content = "| `parser` | Parse PromRule | `import <file>` |\n"
        p = tmp_path / "r.md"
        p.write_text(content, encoding="utf-8")
        result = cc.parse_component_readme_commands(p)
        assert result == {"parser"}

    def test_header_separator_excluded(self, tmp_path):
        content = textwrap.dedent("""\
            | 命令 | 用途 |
            |------|------|
            | `check-alert` | desc |
        """)
        p = tmp_path / "r.md"
        p.write_text(content, encoding="utf-8")
        result = cc.parse_component_readme_commands(p)
        assert result == {"check-alert"}

    def test_missing_file(self, tmp_path):
        result = cc.parse_component_readme_commands(tmp_path / "nope.md")
        assert result == set()


# ---------------------------------------------------------------------------
# TestCheckCoverage
# ---------------------------------------------------------------------------

class TestCheckCoverage:
    def test_full_coverage(self):
        cm = {"check-alert", "diagnose"}
        doc = {"check-alert", "diagnose"}
        errors = cc.check_coverage(cm, doc, "test-doc")
        assert errors == []

    def test_missing_command(self):
        cm = {"check-alert", "diagnose", "scaffold"}
        doc = {"check-alert", "diagnose"}
        errors = cc.check_coverage(cm, doc, "test-doc")
        assert len(errors) == 1
        assert errors[0][0] == "error"
        assert "scaffold" in errors[0][1]

    def test_extra_command(self):
        cm = {"check-alert"}
        doc = {"check-alert", "old-cmd"}
        errors = cc.check_coverage(cm, doc, "test-doc")
        assert len(errors) == 1
        assert errors[0][0] == "error"
        assert "old-cmd" in errors[0][1]

    def test_both_missing_and_extra(self):
        cm = {"check-alert", "diagnose"}
        doc = {"check-alert", "old-cmd"}
        errors = cc.check_coverage(cm, doc, "test-doc")
        assert len(errors) == 2


# ---------------------------------------------------------------------------
# TestBilingualConsistency
# ---------------------------------------------------------------------------

class TestBilingualConsistency:
    def test_consistent(self):
        zh = {"check-alert", "diagnose"}
        en = {"check-alert", "diagnose"}
        errors = cc.check_bilingual_consistency(zh, en, "test-pair")
        assert errors == []

    def test_zh_only(self):
        zh = {"check-alert", "diagnose"}
        en = {"check-alert"}
        errors = cc.check_bilingual_consistency(zh, en, "test-pair")
        assert len(errors) == 1
        assert "diagnose" in errors[0][1]
        assert "in zh but missing in en" in errors[0][1]

    def test_en_only(self):
        zh = {"check-alert"}
        en = {"check-alert", "scaffold"}
        errors = cc.check_bilingual_consistency(zh, en, "test-pair")
        assert len(errors) == 1
        assert "scaffold" in errors[0][1]
        assert "in en but missing in zh" in errors[0][1]


# ---------------------------------------------------------------------------
# TestOutputFormatting
# ---------------------------------------------------------------------------

class TestOutputFormatting:
    def test_text_all_pass(self):
        report = cc.format_text_report([], {"a", "b"})
        assert "All commands covered" in report
        assert "2" in report

    def test_text_with_errors(self):
        errors = [("error", "missing cmd"), ("warning", "extra cmd")]
        report = cc.format_text_report(errors, {"a", "b"})
        assert "✗" in report
        assert "⊘" in report
        assert "1 error(s)" in report
        assert "1 warning(s)" in report

    def test_json_pass(self):
        data = cc.json_document([], {"a", "b"})
        assert data["status"] == "pass"
        assert data["command_count"] == 2
        assert data["error_count"] == 0

    def test_json_fail(self):
        errors = [("error", "missing cmd")]
        data = cc.json_document(errors, {"a"})
        assert data["status"] == "fail"
        assert data["error_count"] == 1


# ---------------------------------------------------------------------------
# TestCLI
# ---------------------------------------------------------------------------

class TestCLI:
    def test_main_no_ci_always_zero(self, monkeypatch, capsys, cli_argv):
        """Without --ci, main() exits 0 even with errors (display-only mode)."""
        monkeypatch.setattr(cc, "ENTRYPOINT_PATH",
                            cc.Path("/nonexistent"))
        cli_argv("check_cli_coverage.py")
        with pytest.raises(SystemExit) as exc_info:
            cc.main()
        assert exc_info.value.code == 0

    def test_main_ci_with_errors(self, monkeypatch, capsys, cli_argv):
        """With --ci and errors, main() exits 1."""
        monkeypatch.setattr(cc, "ENTRYPOINT_PATH",
                            cc.Path("/nonexistent"))
        cli_argv("check_cli_coverage.py", "--ci")
        with pytest.raises(SystemExit) as exc_info:
            cc.main()
        assert exc_info.value.code == 1

    def test_main_json_flag(self, monkeypatch, capsys, cli_argv):
        """Test main() with --json flag."""
        monkeypatch.setattr(cc, "ENTRYPOINT_PATH",
                            cc.Path("/nonexistent"))
        cli_argv("check_cli_coverage.py", "--json")
        assert emit_result(cc.main()) == 0
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert data["check"] == "cli_coverage"


# ---------------------------------------------------------------------------
# TestIntegration — uses real project files
# ---------------------------------------------------------------------------

class TestIntegration:
    """Integration tests using actual project files (skip if not in repo)."""

    @pytest.fixture(autouse=True)
    def _skip_if_no_repo(self):
        if not cc.ENTRYPOINT_PATH.exists():
            pytest.skip("Not running inside project repo")

    def test_real_help_renders_every_command_in_both_languages(self):
        cmds = parse_command_map_keys(cc.ENTRYPOINT_PATH)
        texts = cc.render_help(cc.ENTRYPOINT_PATH)
        assert set(texts) == {"zh", "en"}
        for lang, text in texts.items():
            assert cc.parse_help_text_commands(text) == cmds, lang

    def test_parse_real_command_map(self):
        cmds = parse_command_map_keys(cc.ENTRYPOINT_PATH)
        assert len(cmds) >= 20, f"Expected >=20 commands, got {len(cmds)}"
        assert "check-alert" in cmds
        assert "scaffold" in cmds
        assert "threshold-recommend" in cmds
        assert "test-notification" in cmds

    def test_real_cheat_sheets_consistent(self):
        zh = cc.parse_cheat_sheet_commands(cc.CHEAT_SHEET_ZH)
        en = cc.parse_cheat_sheet_commands(cc.CHEAT_SHEET_EN)
        # Should have the same commands
        assert zh == en, f"zh-only: {zh - en}, en-only: {en - zh}"

    def test_real_cli_references_consistent(self):
        zh = cc.parse_cli_reference_commands(cc.CLI_REF_ZH)
        en = cc.parse_cli_reference_commands(cc.CLI_REF_EN)
        assert zh == en, f"zh-only: {zh - en}, en-only: {en - zh}"

    def test_real_component_readme_matches_command_map(self):
        """v2.8.0 PR-1 invariant: da-tools README first-cell commands ==
        COMMAND_MAP. v2.7.0 README drifted 22 commands behind + advertised
        2 unregistered commands; the rewrite + this lint close that gap."""
        cmds = parse_command_map_keys(cc.ENTRYPOINT_PATH)
        readme = cc.parse_component_readme_commands(cc.COMPONENT_README)
        assert cmds - readme == set(), (
            f"README missing commands: {sorted(cmds - readme)}")
        assert readme - cmds == set(), (
            f"README has unregistered commands: {sorted(readme - cmds)}")

    def test_full_coverage_check(self):
        errors = cc.run_all_checks()
        error_msgs = [m for s, m in errors if s == "error"]
        assert error_msgs == [], (
            f"CLI coverage errors found:\n"
            + "\n".join(f"  - {m}" for m in error_msgs)
        )
