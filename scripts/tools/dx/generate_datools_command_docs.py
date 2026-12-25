#!/usr/bin/env python3
"""generate_datools_command_docs.py — da-tools 命令依旅程階段分組的文件產生器（#4777）

Lint class & scope (lint-policy.md §3): drift-guard (map↔source)，作用域為
`components/da-tools/README.md` §4 的命令表，以及
`docs/cli-reference{,.en}.md` 「命令詳解／Command Reference」各命令章節的分組與順序。

命令的分組只有一個來源：`components/da-tools/app/entrypoint.py` 的 `STAGES`
（旅程階段，依序）與每列 `Cmd` 的 `stage`。`--help` 由同一張表渲染；本工具把
同一個分組寫進兩份文件，讓三處不再各自維護一套分類：

  * README §4：sentinel 之間整段由本工具產生——核心命令表（`CORE_COMMANDS`，
    與 `--help` 第一頁同一份）、總覽表（階段、在這階段做什麼、
    命令）與每個階段一張「命令／用途」表；用途就是該命令的 zh help 行。
  * cli-reference 開頭的核心命令表：同樣由 `CORE_COMMANDS` 產生。
  * cli-reference：各命令的 `#### <cmd>` 章節內文仍由人寫，本工具只決定它們放在
    哪個 `### <階段>` 底下、以什麼順序排列（階段依 STAGES，命令依 COMMANDS）。
    緊接在某命令章節之後、標題不是命令名的 `####`（例如「Rollback 程序」）跟著
    前一個命令一起移動。

表以 ast 讀取（`_lint_helpers.parse_command_table_text`／
`parse_command_stages_text`），不 import entrypoint。

用法:
  python3 scripts/tools/dx/generate_datools_command_docs.py            # 印出 README 區塊
  python3 scripts/tools/dx/generate_datools_command_docs.py --check    # CI 模式（drift → exit 1）
  python3 scripts/tools/dx/generate_datools_command_docs.py --generate # 就地寫入三份文件
"""
import os
import re
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
sys.path.insert(0, os.path.join(str(_THIS_DIR), "..", "lint"))
from _lib_output import (  # noqa: E402  (#2128, #3981, #4250)
    check_repo_artifact, exit_on_output_write_error, write_repo_artifacts)
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lint_helpers import (  # noqa: E402
    CommandTableError, parse_command_stages_text, parse_command_table_text,
    parse_core_commands_text)

REPO_ROOT = Path(__file__).resolve().parents[3]
ENTRYPOINT = REPO_ROOT / "components" / "da-tools" / "app" / "entrypoint.py"
README = REPO_ROOT / "components" / "da-tools" / "README.md"
CLI_REF = {
    "zh": REPO_ROOT / "docs" / "cli-reference.md",
    "en": REPO_ROOT / "docs" / "cli-reference.en.md",
}
#: The `## ` heading of the command sections, per language.
DETAILS_HEADING = {"zh": "## 命令詳解", "en": "## Command Reference"}

SENTINEL_START = "<!-- DATOOLS_STAGES_START -->"
SENTINEL_END = "<!-- DATOOLS_STAGES_END -->"
#: The core-command table at the top of cli-reference.
CORE_START = "<!-- DATOOLS_CORE_START -->"
CORE_END = "<!-- DATOOLS_CORE_END -->"

#: README §4's own section number: the map is 4.0, the stages 4.1 onward.
README_SECTION = 4
#: From components/da-tools/README.md to docs/cli-reference.md.
README_TO_CLI_REF = "../../docs/cli-reference.md"

_FENCE = re.compile(r"^\s*(```|~~~)")


class DocShapeError(ValueError):
    """A document is not in a shape this tool can rewrite without guessing."""


def load_table():
    """(COMMANDS rows, STAGES, CORE_COMMANDS) from entrypoint.py, read with ast."""
    source = ENTRYPOINT.read_text(encoding="utf-8-sig")
    table = parse_command_table_text(source)
    stages = parse_command_stages_text(source)
    core = parse_core_commands_text(source)
    if not table or not stages or not core:
        raise CommandTableError(f"{ENTRYPOINT}: COMMANDS, STAGES or CORE_COMMANDS is missing")
    unknown = sorted(n for n, row in table.items() if row["stage"] not in stages)
    if unknown:
        raise CommandTableError(f"stage not in STAGES for: {', '.join(unknown)}")
    unknown = sorted({c for _zh, _en, cmds in core.values() for c in cmds} - set(table))
    if unknown:
        raise CommandTableError(f"CORE_COMMANDS names no command: {', '.join(unknown)}")
    return table, stages, core


def commands_by_stage(table, stages):
    """{stage: [command, ...]} in STAGES order, each in COMMANDS order."""
    return {stage: [n for n, row in table.items() if row["stage"] == stage]
            for stage in stages}


def _cell(text: str) -> str:
    """One help text as a table cell: its lines joined, `|` escaped."""
    return " ".join(line.strip() for line in text.split("\n")).replace("|", "\\|")


def _cmd_link(name: str) -> str:
    return f"[`{name}`]({README_TO_CLI_REF}#{name})"


def render_readme_block(table, stages, core) -> str:
    """The README §4 block between the sentinels (ends with a newline)."""
    grouped = commands_by_stage(table, stages)
    out = [
        "<!-- 由 scripts/tools/dx/generate_datools_command_docs.py 從 "
        "components/da-tools/app/entrypoint.py 的 STAGES／COMMANDS／CORE_COMMANDS 產生；"
        "要改分組或用途，改那張表後跑 --generate，不要直接改這裡。 -->",
        "",
        "### 先學這幾個",
        "",
        "`da-tools --help` 只列這些；全部命令用 `da-tools --help --all`。",
    ]
    for zh, _en, cmds in core.values():
        out += ["", f"**{zh}**", "", "| 命令 | 用途 |", "|------|------|"]
        out += [f"| {_cmd_link(c)} | {_cell(table[c]['zh'])} |" for c in cmds]
    out += [
        "",
        f"### {README_SECTION}.0 Journey Map（全部命令）",
        "",
        "| 階段 | 你想做什麼 | 用哪些命令 |",
        "|------|------------|------------|",
    ]
    for stage, (name, zh, _en) in stages.items():
        cmds = "、".join(f"`{c}`" for c in grouped[stage])
        out.append(f"| **{name}** | {_cell(zh)} | {cmds} |")
    for i, (stage, (name, zh, _en)) in enumerate(stages.items(), 1):
        out += ["", f"### {README_SECTION}.{i} {name}", "", f"{zh}。", "",
                "| 命令 | 用途 |", "|------|------|"]
        out += [f"| {_cmd_link(c)} | {_cell(table[c]['zh'])} |" for c in grouped[stage]]
    return "\n".join(out) + "\n"


def render_core_table(core, lang: str) -> str:
    """cli-reference's table of the core commands per role (ends with a newline)."""
    out = ["| 你的角色 | 你最常用的命令 |" if lang == "zh" else "| Your role | Commands you use most |",
           "|---|---|"]
    for zh, en, cmds in core.values():
        links = " · ".join(f"[`{c}`](#{c})" for c in cmds)
        out.append(f"| **{zh if lang == 'zh' else en}** | {links} |")
    return "\n".join(out) + "\n"


def replace_sentinel_block(content: str, block: str, doc: Path,
                           start: str = SENTINEL_START, end: str = SENTINEL_END) -> str:
    """Replace what is between the sentinels with *block* (idempotent: the end
    sentinel takes no newline; *block* ends with one)."""
    pattern = re.compile(
        r"(" + re.escape(start) + r"\n)" r".*?" r"(" + re.escape(end) + r")",
        re.DOTALL)
    if not pattern.search(content):
        raise DocShapeError(
            f"{doc.relative_to(REPO_ROOT).as_posix()} 內找不到 sentinel 區塊。"
            f"請在命令表的位置加上這兩行：\n"
            f"  {start}\n  {end}")
    return pattern.sub(lambda m: m.group(1) + block + m.group(2), content)


def stage_heading(name: str, gist: str) -> str:
    """A stage's `###` heading in cli-reference. The gist is part of it so the
    anchor never collides with a command's (`validate`, `migrate`)."""
    return f"### {name} — {gist}"


def reorder_details(content: str, lang: str, table, stages, doc: Path) -> str:
    """*content* with its command sections regrouped under stage headings.

    The section runs from the DETAILS_HEADING line to the next `## ` heading.
    Its preamble (before the first `###`/`####`) is kept; every `###` heading
    in it is dropped and rendered again from STAGES; every `#### <cmd>` chunk
    (to the next `###`/`####`) moves, with any non-command `####` chunks that
    follow it, under its stage. Fenced code is never read as a heading.
    """
    lines = content.split("\n")
    shown = doc.relative_to(REPO_ROOT).as_posix()
    try:
        start = lines.index(DETAILS_HEADING[lang])
    except ValueError:
        raise DocShapeError(f"{shown}: 找不到 `{DETAILS_HEADING[lang]}` 標題") from None
    end, fenced = len(lines), False
    for i in range(start + 1, len(lines)):
        if _FENCE.match(lines[i]):
            fenced = not fenced
        elif not fenced and lines[i].startswith("## "):
            end = i
            break

    preamble, chunks, current, fenced = [], [], None, False
    for line in lines[start + 1:end]:
        if _FENCE.match(line):
            fenced = not fenced
        heading = None if fenced else re.match(r"^(#{3,4}) (.+?)\s*$", line)
        if heading and heading.group(1) == "###":
            current = None          # a stage heading: rendered again below
            continue
        if heading:
            title = heading.group(2)
            if title in table:
                current = [title, [line]]
                chunks.append(current)
                continue
            if current is None:
                raise DocShapeError(
                    f"{shown}: `#### {title}` 不是命令名，而且前面沒有命令章節可以"
                    f"跟著移動")
        if current is None:
            if chunks and not line.strip():
                continue            # the blank line under a stage heading
            if chunks:              # text between a stage heading and its first command
                raise DocShapeError(
                    f"{shown}: 階段標題與第一個命令之間有內文（{line.strip()[:40]!r}），"
                    f"重排時無處安放；請移進某個命令章節")
            preamble.append(line)
        else:
            current[1].append(line)

    by_name = {}
    for name, body in chunks:
        if name in by_name:
            raise DocShapeError(f"{shown}: `#### {name}` 出現兩次")
        while body and not body[-1].strip():
            body.pop()
        by_name[name] = body
    missing = [n for n in table if n not in by_name]
    if missing:
        raise DocShapeError(f"{shown}: 缺少命令章節：{', '.join(missing)}")

    while preamble and not preamble[-1].strip():
        preamble.pop()
    out = preamble + [""]
    for stage, cmds in commands_by_stage(table, stages).items():
        name, zh, en = stages[stage]
        out += [stage_heading(name, zh if lang == "zh" else en), ""]
        for cmd in cmds:
            out += by_name[cmd] + [""]
    return "\n".join(lines[:start + 1] + out + lines[end:])


def render_all(table, stages, core, texts: dict) -> dict:
    """{path: new text} for the three documents, from their current *texts*."""
    return {
        README: replace_sentinel_block(texts[README], render_readme_block(table, stages, core), README),
        **{doc: replace_sentinel_block(
            reorder_details(texts[doc], lang, table, stages, doc),
            render_core_table(core, lang), doc, CORE_START, CORE_END)
           for lang, doc in CLI_REF.items()},
    }


@exit_on_output_write_error
def main() -> int:
    """CLI 入口。回傳 0（無 drift／已寫入）、1（drift，`--check`）、2（caller error）。"""
    ap = ToolArgumentParser(
        description="依 entrypoint.py 的 STAGES／COMMANDS 產生 da-tools README §4 命令表，"
                    "並依階段排列 cli-reference 的命令章節。")
    ap.add_argument("--check", action="store_true", help="CI 模式：有 drift 就 exit 1，不寫檔")
    ap.add_argument("--generate", action="store_true", help="就地寫入三份文件")
    args = ap.parse_args()
    try_utf8_stdout()

    try:
        table, stages, core = load_table()
    except (CommandTableError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if not args.check and not args.generate:
        print(render_readme_block(table, stages, core), end="")
        return 0

    docs = [README, CLI_REF["zh"], CLI_REF["en"]]
    try:
        if args.generate:
            for doc in docs:
                check_repo_artifact(doc)
        texts = {doc: doc.read_text(encoding="utf-8") for doc in docs}
        rendered = render_all(table, stages, core, texts)
    except (OSError, UnicodeDecodeError, DocShapeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.generate and not args.check:
        write_repo_artifacts([(doc, rendered[doc]) for doc in docs
                              if rendered[doc] != texts[doc]])

    drift = False
    for doc in docs:
        rel = doc.relative_to(REPO_ROOT).as_posix()
        same = rendered[doc] == texts[doc]
        if args.check and not same:
            print(f"❌ {rel} 的命令分組已過期。請跑 `python3 "
                  f"scripts/tools/dx/generate_datools_command_docs.py --generate`。")
            drift = True
        elif args.check:
            print(f"✅ {rel} 的命令分組是最新的。")
        else:
            print(f"✅ {rel}：{'無變更' if same else '已更新'}")
    return EXIT_VIOLATION if drift else 0


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
