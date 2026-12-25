#!/usr/bin/env python3
"""check_cli_coverage.py — CLI 命令覆蓋率檢查

從 entrypoint.py 的 COMMANDS 表（單一真相源；COMMAND_MAP 與 help 都由它推導）
雙向驗證——每處都要列出表裡的每個命令，也不得列出表裡沒有的命令：
  1. cheat-sheet.md / cheat-sheet.en.md — 每個命令都出現在速查表中
  2. cli-reference.md / cli-reference.en.md — 每個命令都有詳解章節
  3. entrypoint.py help text（zh 與 en 各渲染一次）— 每列都是表裡的命令，
     表裡每個命令都有一列；表的每一列 zh、en 說明皆非空，所屬 stage 皆有宣告，
     每個宣告的 stage 都至少有一個命令
  4. components/da-tools/README.md — component README 覆蓋每個命令
     (v2.8.0 PR-1: 接住 v2.7.0 README 漏寫 22 條命令的 drift)
  5. 雙語一致性 — zh/en 文件涵蓋相同的命令集

Usage:
    python3 scripts/tools/lint/check_cli_coverage.py [--ci] [--json]

Exit codes:
    0 = all checks passed
    1 = errors found (must fix)
"""

import importlib.util
import os
import re
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, Report  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)

from _lint_helpers import (  # noqa: E402
    CommandTableError,
    ENTRYPOINT_PATH,
    REPO_ROOT,
    parse_command_stages_text,
    parse_command_table_text,
    parse_core_commands_text,
)

# Make stdout tolerate non-ASCII (the ⊘ warning glyph) on Windows shells
# (cp950, cp1252) so a Windows-host dev running this guard gets a report
# instead of a UnicodeEncodeError crash. CI (utf-8) is unaffected.
# Import-time, environment-dependent defensive shim → not unit-testable.
if hasattr(sys.stdout, "reconfigure"):  # pragma: no cover
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

CHEAT_SHEET_ZH = REPO_ROOT / "docs" / "cheat-sheet.md"
CHEAT_SHEET_EN = REPO_ROOT / "docs" / "cheat-sheet.en.md"
CLI_REF_ZH = REPO_ROOT / "docs" / "cli-reference.md"
CLI_REF_EN = REPO_ROOT / "docs" / "cli-reference.en.md"
COMPONENT_README = REPO_ROOT / "components" / "da-tools" / "README.md"


# ---------------------------------------------------------------------------
# Parsers
# ---------------------------------------------------------------------------


HELP_LANGS = ("zh", "en")


def render_help(path: Path) -> dict:
    """{lang: the help text entrypoint.py prints in that language}.

    Rendered by the entrypoint's own ``_build_help_text``, loaded from *path*
    (stdlib-only, no side effects at import), so the rows checked are the rows
    a user sees — not a second rendering kept here.
    """
    spec = importlib.util.spec_from_file_location("_da_tools_entrypoint", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return {lang: module._build_help_text(lang) for lang in HELP_LANGS}


def parse_help_text_commands(help_text: str) -> set:
    """Command names of the rows in a rendered help text.

    A row is ``    command-name   description`` (four spaces, then the name);
    the fixed lines that share the indentation are skipped by name. Spaces,
    not any whitespace: a row whose description is empty must not reach into the
    next line and swallow that row's name.
    """
    skip_words = {"da", "da-tools", "Usage", "Commands", "Global",
                  "PROMETHEUS_URL", "DA_LANG"}
    return {m.group(1) for m in re.finditer(
                r"^ {4}([a-z][a-z0-9]+(?:-[a-z0-9]+)*) +\S",
                help_text, re.MULTILINE)
            if m.group(1) not in skip_words}


def check_command_table(table: dict, stages: dict) -> list:
    """Every row has both help texts and a declared stage; every declared
    stage has a command, a name and a gist in both languages."""
    errors = []
    for name, row in table.items():
        for lang in HELP_LANGS:
            if not row[lang].strip():
                errors.append(("error", f"COMMANDS[{name!r}]: empty {lang} help"))
        if row["stage"] not in stages:
            errors.append(("error", f"COMMANDS[{name!r}]: stage "
                                    f"{row['stage']!r} is not in STAGES"))
    used = {row["stage"] for row in table.values()}
    for stage, texts in stages.items():
        if stage not in used:
            errors.append(("error", f"STAGES[{stage!r}]: no command is in it "
                                    f"(the help would print an empty heading)"))
        for part, text in zip(("name",) + HELP_LANGS, texts):
            if not text.strip():
                errors.append(("error", f"STAGES[{stage!r}]: empty {part}"))
    return errors


#: How many commands an audience's core list holds: enough to do the job,
#: few enough to read at a glance.
CORE_SIZE = range(5, 9)


def check_core_commands(core: dict, table: dict) -> list:
    """Every core list is named, of a readable size, and lists each of its
    commands once; every one of them is in COMMANDS."""
    errors = []
    for audience, (zh, en, commands) in core.items():
        where = f"CORE_COMMANDS[{audience!r}]"
        if not zh.strip() or not en.strip():
            errors.append(("error", f"{where}: empty name"))
        if len(commands) not in CORE_SIZE:
            errors.append(("error", f"{where}: {len(commands)} commands; keep "
                                    f"{CORE_SIZE.start} to {CORE_SIZE.stop - 1}"))
        for cmd in sorted(c for c in set(commands) if commands.count(c) > 1):
            errors.append(("error", f"{where}: {cmd!r} is given twice"))
        for cmd in commands:
            if cmd not in table:
                errors.append(("error", f"{where}: {cmd!r} is not in COMMANDS"))
    return errors


def check_help_rows(command_map: set, help_texts: dict) -> list:
    """Both directions, per language: each command has a help row and each
    help row is a command."""
    errors = []
    for lang, text in help_texts.items():
        rows = parse_help_text_commands(text)
        for cmd in sorted(command_map - rows):
            errors.append(("error", f"entrypoint help text ({lang}): missing `{cmd}`"))
        for cmd in sorted(rows - command_map):
            errors.append(("error", f"entrypoint help text ({lang}): lists "
                                    f"`{cmd}`, which is not in COMMANDS"))
    return errors


def parse_cheat_sheet_commands(path: Path) -> set:
    """Parse commands from cheat-sheet markdown table.

    Matches rows: | `command-name` | description | flags | example |
    """
    commands = set()
    if not path.exists():
        return commands
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = re.match(r"\|\s*`([a-z][a-z0-9-]+)`\s*\|", line.strip())
            if m:
                commands.add(m.group(1))
    return commands


def parse_cli_reference_commands(path: Path) -> set:
    """Parse commands from cli-reference markdown h4 sections.

    Matches: #### command-name
    """
    commands = set()
    if not path.exists():
        return commands
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = re.match(r"^####\s+([a-z][a-z0-9-]+)\s*$", line.strip())
            if m:
                commands.add(m.group(1))
    return commands


def parse_component_readme_commands(path: Path) -> set:
    """Parse commands from da-tools component README markdown tables.

    The README's §4 tables are generated by generate_datools_command_docs.py
    (#4777) with rows of form:

        | [`command-name`](../../docs/cli-reference.md#command-name) | 用途 |

    A bare `` `command-name` `` first cell (a hand-written table) also
    counts. This check reads what the README actually shows, so a README
    whose generated block was dropped or never regenerated still fails here.
    """
    commands = set()
    if not path.exists():
        return commands
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = re.match(r"\|\s*\[?`([a-z][a-z0-9-]+)`", line.strip())
            if m:
                commands.add(m.group(1))
    return commands


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

def check_coverage(command_map: set, doc_commands: set,
                   doc_name: str) -> list:
    """Compare the COMMANDS table against a doc's command set, both ways:
    a command the doc lacks and a command the doc names that the table does
    not have are both errors (the latter is a doc sending a reader to a
    subcommand the image answers with `Unknown command`).

    Returns list of (severity, message) tuples.
    """
    errors = []
    missing = command_map - doc_commands
    extra = doc_commands - command_map

    for cmd in sorted(missing):
        errors.append(("error", f"{doc_name}: missing command `{cmd}`"))
    for cmd in sorted(extra):
        errors.append(("error",
                       f"{doc_name}: extra command `{cmd}` "
                       f"not in COMMANDS"))
    return errors


def check_bilingual_consistency(zh_commands: set, en_commands: set,
                                doc_pair: str) -> list:
    """Check that zh and en versions cover the same commands."""
    errors = []
    zh_only = zh_commands - en_commands
    en_only = en_commands - zh_commands

    for cmd in sorted(zh_only):
        errors.append(("error",
                       f"{doc_pair}: `{cmd}` in zh but missing in en"))
    for cmd in sorted(en_only):
        errors.append(("error",
                       f"{doc_pair}: `{cmd}` in en but missing in zh"))
    return errors


def run_all_checks() -> list:
    """Run all CLI coverage checks.

    Returns list of (severity, message) tuples.
    """
    all_errors = []

    # Parse source of truth
    if not ENTRYPOINT_PATH.exists():
        all_errors.append(("error",
                           f"entrypoint.py not found: {ENTRYPOINT_PATH}"))
        return all_errors

    source = ENTRYPOINT_PATH.read_text(encoding="utf-8-sig")
    try:
        table = parse_command_table_text(source)
        stages = parse_command_stages_text(source)
        core = parse_core_commands_text(source)
    except CommandTableError as exc:
        all_errors.append(("error", f"COMMANDS / STAGES / CORE_COMMANDS unreadable: {exc}"))
        return all_errors
    if not table:
        all_errors.append(("error", "COMMANDS is empty or missing"))
        return all_errors
    if stages is None:
        all_errors.append(("error", "STAGES is missing"))
        return all_errors
    if not core:
        all_errors.append(("error", "CORE_COMMANDS is empty or missing"))
        return all_errors
    command_map = set(table)

    all_errors.extend(check_command_table(table, stages))
    all_errors.extend(check_core_commands(core, table))
    try:
        help_texts = render_help(ENTRYPOINT_PATH)
    except Exception as exc:  # noqa: BLE001 — reported, never read as "no rows"
        all_errors.append(("error", f"entrypoint help text could not be "
                                    f"rendered: {type(exc).__name__}: {exc}"))
        help_texts = {}

    # Parse docs
    cs_zh = parse_cheat_sheet_commands(CHEAT_SHEET_ZH)
    cs_en = parse_cheat_sheet_commands(CHEAT_SHEET_EN)
    cr_zh = parse_cli_reference_commands(CLI_REF_ZH)
    cr_en = parse_cli_reference_commands(CLI_REF_EN)
    component_readme = parse_component_readme_commands(COMPONENT_README)

    # 1. Help text coverage, both directions, per language
    all_errors.extend(check_help_rows(command_map, help_texts))

    # 2. Cheat sheet coverage
    all_errors.extend(check_coverage(command_map, cs_zh, "cheat-sheet.md"))
    all_errors.extend(check_coverage(command_map, cs_en, "cheat-sheet.en.md"))

    # 3. CLI reference coverage
    all_errors.extend(check_coverage(command_map, cr_zh, "cli-reference.md"))
    all_errors.extend(check_coverage(command_map, cr_en,
                                     "cli-reference.en.md"))

    # 4. Component README coverage (da-tools/README.md is the customer-
    #    facing landing page; v2.7.0 drifted 22 commands behind COMMAND_MAP
    #    + advertised 2 unregistered commands as public. v2.8.0 PR-1
    #    closes both gaps and wires this lint to keep them closed.)
    all_errors.extend(check_coverage(
        command_map, component_readme,
        "components/da-tools/README.md"))

    # 5. Bilingual consistency
    all_errors.extend(check_bilingual_consistency(
        cs_zh, cs_en, "cheat-sheet zh/en"))
    all_errors.extend(check_bilingual_consistency(
        cr_zh, cr_en, "cli-reference zh/en"))

    return all_errors


# ---------------------------------------------------------------------------
# Output formatters
# ---------------------------------------------------------------------------

def format_text_report(errors: list, command_map: set) -> str:
    """Format human-readable text report."""
    lines = []
    lines.append("=" * 60)
    lines.append("CLI Command Coverage Check")
    lines.append("=" * 60)
    lines.append(f"COMMANDS commands: {len(command_map)}")
    lines.append("")

    if not errors:
        lines.append("✓ All commands covered in all docs.")
        return "\n".join(lines)

    error_count = sum(1 for sev, _ in errors if sev == "error")
    warn_count = sum(1 for sev, _ in errors if sev == "warning")

    for sev, msg in errors:
        sym = "✗" if sev == "error" else "⊘"
        lines.append(f"  {sym} {msg}")

    lines.append("")
    lines.append(f"Result: {error_count} error(s), {warn_count} warning(s)")
    return "\n".join(lines)


def json_document(errors: list, command_map: set) -> dict:
    """The --json document (run() encodes it, #3216)."""
    return {
        "check": "cli_coverage",
        "command_count": len(command_map),
        "errors": [{"severity": s, "message": m} for s, m in errors],
        "error_count": sum(1 for s, _ in errors if s == "error"),
        "warning_count": sum(1 for s, _ in errors if s == "warning"),
        "status": "pass" if not any(s == "error" for s, _ in errors)
                  else "fail",
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = ToolArgumentParser(
        description="Check CLI command coverage across docs"
    )
    parser.add_argument("--ci", action="store_true",
                        help="CI mode: exit 1 on any error")
    parser.add_argument("--json", action="store_true",
                        help="Output as JSON")
    args = parser.parse_args()

    command_map = set()
    if ENTRYPOINT_PATH.exists():
        try:
            command_map = set(parse_command_table_text(
                ENTRYPOINT_PATH.read_text(encoding="utf-8-sig")) or {})
        except CommandTableError:
            pass  # run_all_checks reports it

    errors = run_all_checks()

    has_errors = any(s == "error" for s, _ in errors)
    status = EXIT_VIOLATION if args.ci and has_errors else EXIT_OK
    if args.json:
        return Report(json_document(errors, command_map), status)
    print(format_text_report(errors, command_map))
    sys.exit(status)


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)  # #3216: run() encodes the --json document
