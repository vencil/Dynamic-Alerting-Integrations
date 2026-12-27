#!/usr/bin/env python3
"""Generate each Helm chart's VALUES.md, the table of its values, from values.yaml.

One page per chart (``helm/<chart>/VALUES.md``): every key, its default, and
the first sentence of the comment above it (or beside it). The comment in
values.yaml is the only place a description is written, so the page cannot
name a key the chart lacks or a default it no longer has. Each key links to
its line, where the rest of the comment is.

A mapping none of whose keys carries a comment (``resources``, probes, a
security context) is one row, not one row per leaf.

    python generate_chart_values.py            # rewrite the pages
    python generate_chart_values.py --check    # exit 1 if a committed page drifted

Exit codes: 0 wrote / in-sync · 1 drift (--check) · 2 caller error (no chart
found, a values.yaml that does not parse or is not a mapping).
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_THIS_DIR))
import _lib_exitcodes  # noqa: E402
from _lib_compat import require_project_root  # noqa: E402
from _lib_i18n import detect_cli_lang  # noqa: E402
from _lib_output import OutputWriteError, write_repo_artifacts  # noqa: E402
from _lib_yaml_strict import strict_compose_all  # noqa: E402

PAGE = "VALUES.md"

#: A default longer than this is shown cut; the link leads to the whole value.
_DEFAULT_MAX = 48
#: Comment lines that are instructions to a tool or decoration, not prose.
_NOT_PROSE = re.compile(r"(renovate:|[─=-]{3,}\s*$)")
_BANNER = re.compile(r"^─+\s*(.*?)\s*─*$")
#: A sentence ends at 。 or at a period and a space; the period of "e.g." /
#: "i.e." / "vs." / "etc." does not end one.
_SENTENCE_END = re.compile(
    r"(?<=。)|(?<!e\.g\.)(?<!i\.e\.)(?<!vs\.)(?<!etc\.)(?<=[^.\s]\.)\s+")
#: Tracker references are history for maintainers; the comment keeps them.
_ISSUE_REFS = re.compile(
    r"\s*[(（](?:issue\s+)?#\d+[^()（）]*[)）]"
    r"|,?\s*(?:issue\s+)?#\d{3,}(?:\s+[A-Z]\d[a-z]?\b)?")


def _comment_above(lines: "list[str]", key: ScalarNode) -> "list[str]":
    """The comment lines directly above *key*, at its indent, top first."""
    indent, out = key.start_mark.column, []
    for i in range(key.start_mark.line - 1, -1, -1):
        if not lines[i].startswith(" " * indent + "#"):
            break
        out.insert(0, lines[i].strip()[1:].removeprefix(" ").rstrip())
    return out


def _comment_beside(lines: "list[str]", key: ScalarNode, value: Node) -> str:
    """The comment after a value on the key's own line, else empty."""
    line = key.start_mark.line
    if value.start_mark.line == line != value.end_mark.line and getattr(value, "style", None) not in ("|", ">"):
        return ""  # the rest of the line is the value's own text: a "#" in it may be quoted
    same_line = value.end_mark.line == line and value.start_mark.line == line
    start = value.end_mark.column if same_line else key.end_mark.column
    m = re.search(r"(?:^|\s)#\s*(.*)$", lines[line][start:])
    return m.group(1).strip() if m else ""


def summary(comment: "list[str]") -> str:
    """The first sentence of the comment's first paragraph, on one line."""
    prose: "list[str]" = []
    for raw in comment:
        banner = _BANNER.match(raw)
        text = (banner.group(1) if banner else raw).strip()
        if not text or _NOT_PROSE.match(text):
            if prose:
                break
            continue
        prose.append(text)
        if banner:
            break
    joined = _ISSUE_REFS.sub("", " ".join(prose)).strip()
    return _SENTENCE_END.split(joined, maxsplit=1)[0].strip()


def _cell(text: str) -> str:
    """*text* as prose in a table cell: outside code spans, nothing is markup."""
    parts = re.split(r"(`[^`]*`)", text)
    for i in range(0, len(parts), 2):
        parts[i] = re.sub(r"([<*_\[\]`])", r"\\\1", parts[i])
    return "".join(parts).replace("|", "\\|")


def _default(value: Node) -> str:
    if not isinstance(value, ScalarNode):
        if not value.value:
            return "`{}`" if isinstance(value, MappingNode) else "`[]`"
        return "（見 values.yaml）"
    text = value.value
    if not text:
        return '`""`' if value.tag == "tag:yaml.org,2002:str" else "`null`"
    if "\n" in text:
        return "（見 values.yaml）"
    if len(text) > _DEFAULT_MAX:
        text = text[:_DEFAULT_MAX].rstrip() + "…"
    fence = "``" if "`" in text else "`"
    return f"{fence}{text}{fence}".replace("|", "\\|")


def rows(source: str) -> "list[tuple[str, int, str, str]]":
    """(key, line, default cell, description) for every row of the table."""
    documents = strict_compose_all(source)
    if len(documents) != 1 or not isinstance(documents[0], MappingNode):
        raise ValueError("is not one mapping")
    root = documents[0]
    lines = source.splitlines()

    def describe(key: ScalarNode, value: Node) -> str:
        return summary(_comment_above(lines, key)) or summary([_comment_beside(lines, key, value)])

    def commented(node: Node) -> bool:
        return isinstance(node, MappingNode) and any(
            describe(k, v) or commented(v) for k, v in node.value)

    out: "list[tuple[str, int, str, str]]" = []

    def walk(node: MappingNode, prefix: str) -> None:
        for key, value in node.value:
            name, line, text = prefix + key.value, key.start_mark.line + 1, describe(key, value)
            if commented(value):
                if text:
                    out.append((name, line, "", text))
                walk(value, name + ".")
            else:
                out.append((name, line, _default(value), text))

    walk(root, "")
    return out


def render(chart: str, source: str) -> str:
    """The whole page for *chart*."""
    body = [
        f"# {chart} chart 參數",
        "",
        f"<!-- 此檔由 scripts/tools/dx/generate_chart_values.py 從 helm/{chart}/values.yaml 產生，"
        "請勿手改；改完 values.yaml 跑 `make chart-values`。 -->",
        "",
        "> 說明取自 [`values.yaml`](values.yaml) 註解的第一句；點參數名稱看完整註解。",
        ">",
        "> Descriptions are the first sentence of each comment in "
        "[`values.yaml`](values.yaml); a key links to the full comment.",
        "",
        "| 參數 | 預設 | 說明 |",
        "|---|---|---|",
    ]
    for name, line, default, text in rows(source):
        body.append(f"| [`{name}`](values.yaml#L{line}) | {default} | {_cell(text)} |")
    return "\n".join(body) + "\n"


def pages(repo: Path) -> "list[tuple[Path, str]]":
    """(path, content) for every chart with a values.yaml, in name order."""
    out = []
    for values in sorted(repo.glob("helm/*/values.yaml")):
        if not (values.parent / "Chart.yaml").is_file():
            continue
        try:
            out.append((values.parent / PAGE,
                        render(values.parent.name, values.read_text(encoding="utf-8"))))
        except (ValueError, yaml.YAMLError) as exc:
            raise ValueError(f"{values.relative_to(repo).as_posix()}: {exc}") from exc
    if not out:
        raise ValueError(f"no helm/*/values.yaml under {repo}")
    return out


def main() -> int:
    zh = detect_cli_lang() == "zh"
    parser = _lib_exitcodes.ToolArgumentParser(description=(
        "由 values.yaml 產生每個 Helm chart 的 VALUES.md" if zh else
        "Generate each Helm chart's VALUES.md from its values.yaml"))
    parser.add_argument("--check", action="store_true", help=(
        "檢查已提交的頁面是否同步；不同步時結束碼 1" if zh else
        "verify the committed pages match; exit 1 on drift"))
    args = parser.parse_args()

    repo = require_project_root(_THIS_DIR)
    try:
        stale = [(p, text) for p, text in pages(repo)
                 if not p.is_file() or p.read_text(encoding="utf-8") != text]
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    names = [p.relative_to(repo).as_posix() for p, _ in stale]
    if not stale:
        print("OK: every chart's VALUES.md matches its values.yaml.")
        return 0
    if args.check:
        print("DRIFT: run `make chart-values`; stale: " + ", ".join(names), file=sys.stderr)
        return 1
    try:
        write_repo_artifacts(stale)
    except OutputWriteError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print("WROTE: " + ", ".join(names))
    return 0


if __name__ == "__main__":
    _lib_exitcodes.run(main)
