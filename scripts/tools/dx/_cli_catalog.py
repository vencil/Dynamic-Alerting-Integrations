"""_cli_catalog.py — da-tools CLI 互動場的命令目錄，讀自 da-tools 本身

命令、說明、階段與「最常用」清單來自 `components/da-tools/app/entrypoint.py`，
參數與旗標來自每支工具自己的 argparse 與它的 `--help` 文字（中英各讀一次）。
輸出是 `tools/portal/src/interactive/tools/cli-playground/commands.js` 兩行
sentinel 之間的 `COMMANDS`。由 `generate_portal_reference.py` 寫入與檢查。

`generate_datools_command_docs.py` 也從這裡取 cli-reference 選項表的資料（`tables`）。

說明的語言在工具載入時就定了，所以每種語言各用一個子行程讀（本檔的 `__main__`）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
for _p in (_THIS_DIR.parent, _THIS_DIR.parent / "lint"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import _lib_exitcodes  # noqa: E402
from _lib_input import DocumentError, decode_bytes  # noqa: E402
from _lint_helpers import (  # noqa: E402
    ENTRYPOINT_PATH, parse_command_stages_text, parse_command_table_text,
    parse_core_commands_text)

COMMANDS_START = "// COMMANDS_START"
COMMANDS_END = "// COMMANDS_END"

#: An issue number in a help text means nothing on the page.
_ISSUE_REF = re.compile(r"\s*[(（]#\d+[^()（）]*[)）]")
#: Where a help text's first sentence ends.
_SENTENCE_END = re.compile(r"(?<=。)|(?<=[^.\s]{2}\.)\s+(?=[A-Z])")
#: A longer first sentence is cut at the last clause that still fits.
_MAX_HELP = 160
_CLAUSE_END = re.compile(r"[；：，]|[;:,](?=\s)|\s—\s")


class CatalogError(ValueError):
    """The command catalog could not be read from da-tools."""


def first_sentence(text: str) -> str:
    """The first sentence of a help text; the page links to the rest."""
    flat = _ISSUE_REF.sub("", " ".join(text.split()))
    first = _SENTENCE_END.split(flat, maxsplit=1)[0].strip()
    if len(first) <= _MAX_HELP:
        return first
    cuts = [m.start() for m in _CLAUSE_END.finditer(first, 0, _MAX_HELP)]
    return first[:cuts[-1] if cuts else _MAX_HELP].rstrip() + "…"


def _field(parser: argparse.ArgumentParser, action: argparse.Action) -> dict:
    """One argument or flag, as the page needs it. Only true keys are kept."""
    help_text = parser._get_formatter()._expand_help(action) if action.help else ""
    listed = action.nargs in ("+", "*")
    repeat = isinstance(action, argparse._AppendAction) or (
        type(action).__name__ == "_ManyAction" and not listed)
    env = getattr(action, "env_fallback", None)
    out = {
        "name": next((o for o in action.option_strings if o.startswith("--")),
                     action.option_strings[0] if action.option_strings else action.dest),
        "help": first_sentence(help_text),
        "required": bool(action.required) and action.nargs not in ("?", "*"),
        "choices": [str(c) for c in action.choices] if action.choices else None,
        "type": "checkbox" if action.nargs == 0 else None,
        "list": listed,       # takes several values: `a b c`
        "repeat": repeat,     # given once per value: `--x a --x b`
        "env": env,
    }
    return {k: v for k, v in out.items() if v or k in ("name", "help")}


def describe(parser: argparse.ArgumentParser) -> dict:
    """{args, flags} of *parser*; {} when it hands over to subcommands."""
    if any(isinstance(a, argparse._SubParsersAction) for a in parser._actions):
        return {}
    exclusive = {id(a): n for n, g in enumerate(parser._mutually_exclusive_groups, 1)
                 for a in g._group_actions}
    args, flags = [], []
    for action in parser._actions:
        if isinstance(action, argparse._HelpAction) or action.help == argparse.SUPPRESS:
            continue
        field = _field(parser, action)
        if id(action) in exclusive:
            field["oneOf"] = exclusive[id(action)]  # at most one of the group
        (flags if action.option_strings else args).append(field)
    flags.sort(key=lambda f: not f.get("required"))
    return {"args": args, "flags": flags}


def describe_tables(parser: argparse.ArgumentParser, sub: str = "") -> list:
    """*parser* and its sub-parsers as cli-reference's tables need them, one entry
    per (sub-)command: ``{"sub", "args", "opts"}``. ``help=SUPPRESS`` and ``--help`` are left out."""
    args, opts, children = [], [], []
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, child in action.choices.items():
                children += describe_tables(child, f"{sub} {name}".strip())
            continue
        if action.help == argparse.SUPPRESS or isinstance(action, argparse._HelpAction):
            continue
        text = action.help or ""
        if "%" in text:
            text = text % dict(vars(action), prog=parser.prog)
        value = None
        if action.nargs != 0:
            if action.metavar:
                value = (action.metavar if isinstance(action.metavar, str)
                         else " ".join(action.metavar))
            elif action.choices is not None:
                value = "|".join(str(c) for c in action.choices)
            else:
                value = action.dest.upper() if action.option_strings else action.dest
        # A metavar written as argparse's own `{a,b}` names a subset of the choices
        # (one kept only to be refused by name): shown as choices, not `<{a,b}>`.
        shown = action.choices is not None and not action.metavar
        if action.choices is not None and value.startswith("{") and value.endswith("}"):
            value, shown = value[1:-1].replace(",", "|"), True
        default = action.default
        row = {
            "flags": sorted(action.option_strings, key=lambda s: (s.startswith("--"), s)),
            "value": value,
            "choices": shown,
            "nargs": action.nargs if isinstance(action.nargs, str) else None,
            "help": text,
            "required": bool(action.required and action.option_strings),
            "default": (default if isinstance(default, bool)
                        else None if default is None or default == []
                        or default == argparse.SUPPRESS
                        else ",".join(map(str, default)) if isinstance(default, (list, tuple))
                        else str(default)),
        }
        (opts if action.option_strings else args).append(row)
    own = [{"sub": sub, "args": args, "opts": opts}] if args or opts else []
    return own + children


#: What the child hands back per command: the page's fields, or the tables'.
_SHAPES = {"page": describe, "tables": describe_tables}


def capture(lang: str, shape: str = "page") -> dict:
    """{command: its parser in *shape*}, help texts in *lang*. Runs in the child."""
    from check_cli_contract import _resolve
    from check_cli_default_drift import capture_argparser
    from _lint_helpers import parse_command_map
    out = {}
    for command, script in parse_command_map().items():
        path = _resolve(script)
        if path is None:
            raise CatalogError(f"{command}: script {script} not found")
        parser, _why, crash = capture_argparser(path, lang=lang)
        if crash is not None:
            raise CatalogError(f"{command}: {crash}")
        # No parser: a front for a Go binary (guard, parser) with subcommands
        # of its own, so the page can only point at its documentation.
        out[command] = _SHAPES[shape](parser) if parser is not None else {}
    return out


def capture_in_child(lang: str, shape: str = "page") -> dict:
    """`capture` run in a process of its own, one per language."""
    result = subprocess.run([sys.executable, "-X", "utf8", str(Path(__file__).resolve()), lang, shape],
                            capture_output=True, timeout=120,
                            env={**os.environ, "DA_LANG": lang})
    if result.returncode != 0:
        raise CatalogError(f"reading the da-tools parsers ({lang}) failed: "
                           + (result.stderr.decode("utf-8", "replace").strip().splitlines() or ["no message"])[-1])
    try:
        return decode_bytes(result.stdout, fmt="json", name="the da-tools parsers")
    except DocumentError as exc:
        raise CatalogError(f"the da-tools parsers ({lang}) gave no JSON: {exc}") from exc


def _js(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _t(zh: str, en: str) -> str:
    """A bilingual label; one string when the tool says the same in both."""
    if zh == en:
        return _js(zh)
    return f"t({_js(zh)}, {_js(en)})"


def _render_field(zh: dict, en: dict) -> str:
    extra = "".join(f", {k}: {_js(v)}" for k, v in en.items() if k not in ("name", "help"))
    return f"      {{ name: {_js(en['name'])}, help: {_t(zh['help'], en['help'])}{extra} }},"


def render_commands(source: str, zh: dict, en: dict) -> str:
    """The `COMMANDS` literal, commands in the order da-tools lists them."""
    table = parse_command_table_text(source)
    stages = parse_command_stages_text(source)
    core = parse_core_commands_text(source)
    if not table or not stages or not core:
        raise CatalogError(f"{ENTRYPOINT_PATH.name}: COMMANDS, STAGES or CORE_COMMANDS not found")
    popular = {name for _zh, _en, names in core.values() for name in names}
    out = ["const COMMANDS = {"]
    for stage, (name, stage_zh, stage_en) in stages.items():
        for command, row in table.items():
            if row["stage"] != stage:
                continue
            desc = [" ".join(_ISSUE_REF.sub("", row[k]).split()) for k in ("zh", "en")]
            out += [f"  '{command}': {{",
                    f"    description: {_t(*desc)},",
                    f"    category: {_t(f'{name} — {stage_zh}', f'{name} — {stage_en}')},"]
            if command in popular:
                out.append("    popular: true,")
            if not en[command]:
                out.append("    docsOnly: true,")
            for kind in ("args", "flags"):
                rows = [_render_field(z, e) for z, e in
                        zip(zh[command].get(kind, []), en[command].get(kind, []), strict=True)]
                out += [f"    {kind}: [", *rows, "    ],"] if rows else [f"    {kind}: [],"]
            out.append("  },")
    out.append("};")
    return "\n".join(out) + "\n"


def replace_catalog(content: str) -> str:
    """commands.js with the block between the sentinels regenerated."""
    if content.count(COMMANDS_START) != 1 or content.count(COMMANDS_END) != 1:
        raise CatalogError(f"commands.js: expected one {COMMANDS_START} … {COMMANDS_END} pair")
    block = render_commands(ENTRYPOINT_PATH.read_text(encoding="utf-8"),
                            capture_in_child("zh"), capture_in_child("en"))
    before, rest = content.split(COMMANDS_START)
    head, _old = rest.split("\n", 1)
    return f"{before}{COMMANDS_START}{head}\n{block}{COMMANDS_END}{rest.split(COMMANDS_END)[1]}"


def main() -> _lib_exitcodes.Report:
    return _lib_exitcodes.Report(capture(*sys.argv[1:]))


if __name__ == "__main__":
    _lib_exitcodes.run(main)
