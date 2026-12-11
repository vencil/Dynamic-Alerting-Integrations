#!/usr/bin/env python3
"""check_cli_contract.py — 文件裡教人抄的 da-tools 命令 ↔ 活的 argparse 契約（#1379 / TRK-370）。

判定（每條都從兩個獨立來源推導後比對，不列舉壞拼法）：

  V0  ``da-tools <x>`` 的 ``x`` 不是 ``COMMAND_MAP`` 的鍵
  V1  旗標不在該 subcommand 的 parser ``option_strings``（含二層 ``add_subparsers`` 的 choices）
  V2  旗標是恰一個長旗標的前綴——argparse ``allow_abbrev`` 會收下並綁到別的旗標、rc 0；一律違規
  V3  cli-reference 選項表第一欄的旗標不在 parser
  V4  script 以 AST 可達的非零結束碼不在 cli-reference 該命令節的結束碼表（只判「可達但未列」）
  V6  反向：結束碼表列的非零碼，script 沒有任何出口以 AST 解得到它（argparse 的 2 算可達）。
      script 有解不開的出口時整支不判（揭露）。只有未捕捉例外（traceback）會給的 1 沒有出口
      可追，那一列以 ``datools-cmd-ignore: <理由>`` 豁免
  V7  V3 的反向（#3110）：parser 宣告的每個選項字串（含短旗標、子命令的選項）都要是該命令
      cli-reference 選項表第一欄的一列；同節的散文、code span、範例都不算。沒有選項表的章節
      = 每個選項都報。``-h``／``--help`` 與 ``help=argparse.SUPPRESS`` 的選項不要求（後者揭露
      計數）；可省略的 ``--prometheus``（``$PROMETHEUS_URL`` 後備，``add_prometheus_arg`` 宣告）
      只要 parser 自己宣告就照樣要列。沒有 ``####`` 章節的命令不判——那是 check_cli_coverage 的事。
      逃生門只有帳本（沒有列可以掛 ``datools-cmd-ignore``）
  V5  fence 裡的命令交給該 subcommand 真的 ``ArgumentParser.parse_args`` 會失敗（缺必填、多餘的
      位置參數、``choices``／``type=`` 不收、互斥、個數不對）——只在 V0–V2 沒抓到東西時判；
      synopsis 行（``[options]``、``...``）不判；含 placeholder 的命令只判「缺必填」與「多餘位置參數」；
      ``env_fallback`` 宣告的旗標（``--prometheus``）視為可補上。inline span 與 CLI Playground 不判。

契約來源：``parse_command_map`` 給 subcommand→script，每支 script 用 runpy 跑到 ``parse_args``
被攔下為止拿到真的 ``ArgumentParser``；``--prometheus`` 可省略（``$PROMETHEUS_URL`` 後備）與否從 parser 上
``add_prometheus_arg`` 留的 ``env_fallback`` 宣告讀（#3528；entrypoint 不再注入）。
不在 COMMAND_MAP 的 ``python3 scripts/…/<x>.py``（#4466）：路徑在 checkout 裡找得到、
腳本走得到 ``parse_args`` 的，拿它自己的 parser、以 repo 相對路徑當命令名照 V1／V2／V5 判；
路徑含變數、絕對路徑、找不到或沒有 parser 的仍只揭露。寫法包含 ``python3.11``、
``python3 -m scripts.x.y``、直接執行 ``./scripts/…/x.py`` 或帶引數的 ``scripts/…/x.py``，以及
``$(…)``（含雙引號內）裡的命令；沒有直譯器、沒有 ``./``、也沒有引數的裸路徑（散文 code span
點名一支檔案）不是命令，不判也不執行。
會執行什麼、在哪裡執行（``capture_script_parser``）：原始碼（AST）完全沒有建 ``ArgumentParser``
（含 ``from argparse import ArgumentParser as X``）的腳本不執行、只揭露；其餘的在**子行程**裡以
``__main__`` 執行模組層程式碼與 ``__main__`` 區塊，直到第一個 ``parse_args``／``parse_known_args``
被攔下——parser 只建在沒被呼叫的 helper 裡的腳本因此會一路跑到底（揭露為沒走到 parse_args）。
子行程的 cwd 是暫存目錄、環境變數照 drift check 清洗、stdin 是 ``/dev/null``、結束時不跑腳本的
``atexit``；寫絕對路徑或 ``__file__`` 相對路徑的副作用**不**被隔離。parser 留在子行程裡回答 V5
的解析請求，父行程只拿序列化的模型（選項、nargs、choices、子命令）。子行程拋例外、以任何其他方式
結束（``os._exit``、signal）或逾時（``_CAPTURE_TIMEOUT``）一律 fatal（rc 2、點名），不是揭露。
擷取本身與 COMMAND_MAP 子命令共用同一支 ``capture_parser``；差別只在子命令在本行程裡跑（V5 與
``env_fallback`` 直接讀活的 parser），外部腳本在子行程裡跑。
載體：fenced block 的邏輯行（``diff`` fence 只看 ``+`` 行、段首 ``$ `` 提示字元不算）、fence 之外的
inline code span、manifest 的 ``command:``／``args:`` 清單（行尾 YAML 註解剝掉、整個容器的 key 收齊
再判、清單行不再被 fenced 行載體重判）、shell 真的會執行的 ``sh -c "…"`` 字串（``-c`` 可在其他
選項之後），以及 cli-reference 的選項表與結束碼表；裸 ``da-tools`` 只在命令位置或 ``docker run``
的 image 位置才是主語。portal CLI Playground（``cli-playground/{commands,engine}.js``）以 node 求值：
用頁面自己的 ``buildCommand`` 把每個命令的參數與旗標全部填上後組出字串，連同 preview 首行一起判；
node 經 ``_lib_engine`` 定位與判定，沒有 node、或 node 沒跑出命令清單，一律是硬錯（rc 2，#3611）。

帳本 ``docs/internal/cli-contract-baseline.yaml`` 每列 (file, command, verdict, token, count, ticket)，
比對是集合相等——少於 count 是 stale 硬錯、多出來的是新 finding、ticket 必須是 ``#NNNN``。
逃生門 ``datools-cmd-ignore: <理由>``（fence 內 shell 註解、manifest 的 ``args:``／``command:`` 行尾、
散文行尾或表格末格的 HTML 註解）：理由空是硬錯，該行沒有 finding 可豁免（stale）是硬錯，同一
finding 同時被帳本與 ignore 豁免是硬錯。

結束碼：閘門自己跑不完回 2；有 finding 或內容面硬錯在 ``--ci`` 下回 1。
輸出末尾的 NOT scored 是揭露不是涵蓋：列在那裡的東西這支工具看不到。

分工：無 parser 的 Go wrapper（``guard``／``parser``）只揭露不判，其子命令合法性歸
``check_doc_datools_cmds``；表頭 pin、環境變數清洗與掃描面恆等式直接 import
``check_cli_default_drift``，不抄第二份。
"""
from __future__ import annotations

import argparse
import ast
import io
import json
import os
import re
import runpy
import shlex
import shutil
import subprocess
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, Iterator, NamedTuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # repo subdir layout
import _lib_engine  # noqa: E402
import _lib_exitcodes  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION, Report, encode_json  # noqa: E402
from _lib_output import exit_on_output_write_error, write_repo_artifact  # noqa: E402  (#3981)
from _lint_helpers import parse_command_map  # noqa: E402
# Imported, not copied: a second transcription of these pins is a second
# thing that can drift.
from check_cli_default_drift import (  # noqa: E402
    _HEADER_DEFAULT_COL, _HEADER_NO_DEFAULT, _SCRUBBED_ENV, _resolve,
    _scan_surface_faults,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
CLI_REFERENCE_DOCS = (REPO_ROOT / "docs" / "cli-reference.md",
                      REPO_ROOT / "docs" / "cli-reference.en.md")
BASELINE_PATH = REPO_ROOT / "docs" / "internal" / "cli-contract-baseline.yaml"
# Customer landing pages outside docs/, enumerated by file (same tuple as
# check_doc_datools_cmds); a missing one is a hard error, never a silent shrink.
EXTRA_DOC_FILES = (
    "components/da-tools/README.md",
    "components/da-tools/app/QUICKSTART.md",
    "try-local/README.md",
)
# Carrier B (#1379 portal half): the CLI Playground's command catalog. Not read
# as text — evaluated with node through the page's own `buildCommand`, so what
# is judged is the exact string a user copies, not a regex guess at it.
PORTAL_PLAYGROUND_DIR = REPO_ROOT / "tools/portal/src/interactive/tools/cli-playground"
PORTAL_PLAYGROUND_FILES = ("commands.js", "engine.js")
_JS_FRONTMATTER = re.compile(r"\A---\n.*?\n---\n", re.S)
INLINE_IGNORE = "datools-cmd-ignore"
VERDICTS = ("V0", "V1", "V2", "V3", "V4", "V5", "V6", "V7")
_TICKET_RE = re.compile(r"^#\d+$")

# Tokens the dispatcher itself answers before any script runs.
_ENTRYPOINT_GLOBAL = frozenset({"-h", "--help", "help", "--version"})
# Flags argparse itself provides on every parser.
_PARSER_GLOBAL = frozenset({"-h", "--help"})
# Words after which the NEXT word is a command: the container runtimes' `run`
# / `exec`, POSIX `--` (end of options) and the coreutils / POSIX wrappers
# that exec their operand.
_COMMAND_WRAPPERS = frozenset({"run", "exec", "--", "sudo", "env", "time",
                               "nohup", "xargs"})
# POSIX shell reserved words after which a command begins (`if da-tools …;
# then`, `if ! da-tools …`, `{ da-tools …; }`).
_RESERVED_WORDS = frozenset({"if", "!", "{", "then", "else", "elif", "do",
                             "while", "until"})
_DASH_C = re.compile(r"^-[A-Za-z]*c[A-Za-z]*$")   # `-c`, `-lc`, `-ec`, `-cl`
# Container runtimes whose `run` takes an image operand — used only to count
# a `run` we could not resolve to a da-tools image.
_CONTAINER_RUNTIMES = frozenset({"docker", "podman", "nerdctl", "kubectl"})
# CI/manifest keys whose value IS a command line (GitHub Actions / GitLab CI /
# compose / k8s schemas), so `run: da-tools …` starts at da-tools.
_COMMAND_KEYS = frozenset({"run:", "script:", "command:", "entrypoint:", "cmd:",
                           "before_script:", "after_script:"})
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SHELLS = frozenset({"sh", "bash", "dash", "zsh"})

_HEADING = re.compile(r"^####\s+`?([A-Za-z][\w-]*)`?\s*$")
_H4 = re.compile(r"^####\s")
_SECTION_END = re.compile(r"^#{1,3}\s")
_FLAG_IN_CELL = re.compile(r"(?<![\w./-])(--?[A-Za-z][\w-]*)")
# A first cell that IS a flag spec: an optional single code span whose text
# starts with a flag. `\`--json\` 的 \`coverage[]\`` (two spans, prose between)
# is a description that mentions a flag, not a flag row.
_FLAG_ROW = re.compile(r"^`?-{1,2}[A-Za-z][\w-]*(?:[^`]*`)?\s*$")
# `\`1\``, `1`, or several codes in one cell: `\`1\` / \`2\``.
_CODE_CELL = re.compile(r"^`?\d+`?(?:\s*/\s*`?\d+`?)*$")
_UNESCAPED_PIPE = re.compile(r"(?<!\\)\|")
# A marker is the token at the START of the comment, then a colon, then the
# reason: `# see datools-cmd-ignore in docs` is prose about the marker and
# `datools-cmd-ignored` is another word. A marker without the colon has no
# reason and is the same hard error as an empty one.
_ROW_IGNORE = re.compile(r"<!--\s*" + INLINE_IGNORE + r"\b\s*(:)?\s*(.*?)\s*-->")
_FENCE_IGNORE = re.compile(r"^\s*" + INLINE_IGNORE + r"\b\s*(:)?\s*(.*)$")
_FENCE_OPEN = re.compile(r"^(`{3,}|~{3,})\s*([^`\s]*)")
_SPAN = re.compile(r"`([^`\n]+)`")
_IMAGE_REF = re.compile(r"^(?:[\w.-]+/)*da-tools(?:[:@][^\s\\]+)?$")
# `python`, `python3`, `python3.11`, `py`, `/usr/bin/python3` (#4466: the
# versioned spellings were not recognised at all).
_PY_INTERPRETER = re.compile(r"^(?:python(?:\d+(?:\.\d+)?)?|py)$")
# Any repository script (`scripts/tools/`, `scripts/ops/`, …): the docs
# teach scripts outside `scripts/tools/` as well (#4466).
_SCRIPT_TREE = "scripts/"
_REDIRECT = re.compile(r"^(\d*>|<)")
# argparse's own `_negative_number_matcher`: `-1` and `-.5` are values, `-1d`
# is an option string (rc=2 when undeclared).
_NEGATIVE_NUMBER = re.compile(r"^-\d+$|^-\d*\.\d+$")
_PLACEHOLDER_CHARS = "<>${}[]…"
_SHELL_PUNCT = "();|&"
_PUNCT_UNIT = re.compile(r"\(|\)|\|\||&&|;;|;|\||&")
_SUBSTITUTION = "$(...)"
# A `$ ` prompt at the start of a line is not the `$` of `$(…)`: shlex drops the
# whitespace that tells them apart, so the prompt is stripped before lexing.
_PROMPT = re.compile(r"^\s*\$\s+")
# Exit-code table headers = the pinned no-default headers whose first column
# names a code. Derived from the shared pin, not transcribed.
_EXIT_HEADERS: frozenset[tuple[str, ...]] = frozenset(
    h for h in _HEADER_NO_DEFAULT if h[0] in ("代碼", "Code", "Exit Code"))
_OPTION_HEADERS: frozenset[tuple[str, ...]] = frozenset(
    set(_HEADER_DEFAULT_COL) | (set(_HEADER_NO_DEFAULT) - _EXIT_HEADERS))
_EXIT_NAMES = {"EXIT_OK": 0, "EXIT_VIOLATION": 1, "EXIT_CALLER_ERROR": 2}


class Finding(NamedTuple):
    verdict: str
    file: str
    line: int
    command: str
    token: str
    message: str
    ignored: str | None = None  # the ignore reason when suppressed inline

    def key(self) -> tuple[str, str, str, str]:
        return (self.file, self.command, self.verdict, self.token)


class ParserModel(NamedTuple):
    options: frozenset[str]           # every option string, all actions
    arity: dict[str, Any]             # option string -> 0 | 1 | int | "var" | "?"
    positionals: tuple[tuple[str, Any, tuple[str, ...] | None], ...]
    subparsers: dict[str, "ParserModel"] | None
    subparser_slot: int | None        # index among positional tokens, or None
    # The live parser the model was read from. V5 hands it the documented
    # argv (``judge_parse``); None for a model built without one.
    parser: argparse.ArgumentParser | None = None
    # Option strings of actions declared ``help=argparse.SUPPRESS``: parsed,
    # but the tool itself says they are not public. V7 does not require them.
    hidden: frozenset[str] = frozenset()


class _Captured(BaseException):
    # BaseException, not Exception: a tool entered through
    # `_lib_exitcodes.run(main)` (#3115) turns any Exception into a crash
    # exit, so the capture must pass through it like SystemExit does.
    def __init__(self, parser: argparse.ArgumentParser) -> None:
        self.parser = parser


# ---------------------------------------------------------------------------
# Contract side: parsers, injected flags, exit codes
# ---------------------------------------------------------------------------
def _arity(action: argparse.Action) -> Any:
    n = action.nargs
    if n == 0:
        return 0
    if n is None:
        return 1
    if isinstance(n, int):
        return n
    if n == "?":
        return "?"
    return "var"


def _model(parser: argparse.ArgumentParser) -> ParserModel:
    options: set[str] = set()
    hidden: set[str] = set()
    arity: dict[str, Any] = {}
    positionals: list[tuple[str, Any, tuple[str, ...] | None]] = []
    subparsers: dict[str, ParserModel] | None = None
    slot: int | None = None
    # Positional TOKENS consumed before the subparsers action: a positional
    # with nargs=2 is two tokens, and one with a variable nargs makes the
    # slot undecidable (None) — the walk then stops judging at that point.
    tokens_before = 0
    decidable = True
    for action in parser._actions:
        if action.option_strings:
            for opt in action.option_strings:
                options.add(opt)
                arity[opt] = _arity(action)
            if action.help == argparse.SUPPRESS:
                hidden.update(action.option_strings)
            continue
        if isinstance(action, argparse._SubParsersAction):
            subparsers = {name: _model(sub) for name, sub in action.choices.items()}
            slot = tokens_before if decidable else None
            continue
        choices = tuple(str(c) for c in action.choices) if action.choices else None
        positionals.append((action.dest, _arity(action), choices))
        if isinstance(_arity(action), int):
            tokens_before += _arity(action)
        else:
            decidable = False
    return ParserModel(frozenset(options), arity, tuple(positionals),
                       subparsers, slot, parser, frozenset(hidden))


def introspect_parsers() -> tuple[dict[str, ParserModel], list[str], list[str],
                                  list[str]]:
    """subcommand -> ParserModel, plus unscoreable / blind / scan-surface faults.

    The same four channels as ``check_cli_default_drift.introspect_defaults``
    (blind ≠ unscoreable; the accounting identity is re-read from
    COMMAND_MAP, not from the loop's copy), but NOT the same routing for an
    early exit: there any ``SystemExit`` before argparse is unscoreable,
    while here (``capture_parser``, #4466) only ``SystemExit(0 | None)`` is —
    a non-zero one is a crash, so the subcommand lands in *blind* and the
    run ends with exit code 2.
    """
    captured: dict[str, ParserModel] = {}
    unscoreable: list[str] = []
    blind: list[str] = []
    command_map = parse_command_map()
    for command, script in sorted(command_map.items()):
        path = _resolve(script)
        if path is None:
            unscoreable.append(f"{command} (script {script} not found)")
            continue
        model, why, crash = capture_parser(path)
        if model is not None:
            captured[command] = model
        elif crash is not None:
            blind.append(f"{command} ({crash})")
        else:
            unscoreable.append(f"{command} ({why})")
    faults = _scan_surface_faults(parse_command_map(), captured, unscoreable, blind)
    return captured, unscoreable, blind, faults


def capture_parser(path: Path) -> tuple[ParserModel | None, str | None, str | None]:
    """Run one script with runpy until it reaches ``parse_args``; return
    (model, why-not, crash). Exactly one of the three is set.

    The ONE capture behind both COMMAND_MAP subcommands (run here, in this
    process) and the documented ``python3 scripts/…/<x>.py`` invocations of
    scripts outside it (#4466; run inside a child process by
    ``_capture_child``): two capture routines would be two answers to "what
    does this script accept".
    """
    saved_env = {k: os.environ.pop(k, None) for k in _SCRUBBED_ENV}
    real_parse = argparse.ArgumentParser.parse_args
    real_parse_known = argparse.ArgumentParser.parse_known_args

    def _capture(self: argparse.ArgumentParser, *_a: Any, **_k: Any) -> Any:
        raise _Captured(self)

    argparse.ArgumentParser.parse_args = _capture  # type: ignore[method-assign]
    argparse.ArgumentParser.parse_known_args = _capture  # type: ignore[method-assign]
    saved_argv, saved_path = sys.argv[:], sys.path[:]
    # A tool run as __main__ may set this process's crash exit code
    # (#3090) and caller-error code (#3124) — none does since #3393
    # (tenant_verify set both to 1 until then); neither may outlive
    # the run.
    saved_crash = _lib_exitcodes.get_crash_exit_code()
    saved_caller = _lib_exitcodes.get_caller_error_code()
    sys.argv = [str(path)]
    sys.path.insert(0, str(path.parent))
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "tools"))
    err = io.StringIO()
    try:
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            runpy.run_path(str(path), run_name="__main__")
        return None, "no argparse parser reached", None
    except _Captured as hit:
        return _model(hit.parser), None, None
    except SystemExit as exc:
        if exc.code in (None, 0):
            return None, "SystemExit before argparse", None
        # A non-zero exit before any parser is the script FAILING (e.g.
        # `_lib_exitcodes.run(main)` turning an exception into rc 2), not
        # a clean early exit: a crash, with the script's own last word.
        lines = err.getvalue().strip().splitlines()
        return None, None, (f"SystemExit({exc.code!r}) before argparse"
                            + (f"; stderr: {lines[-1]}" if lines else ""))
    except BaseException as exc:  # noqa: BLE001 - report, never swallow
        return None, None, f"{type(exc).__name__}: {exc}"
    finally:
        sys.argv, sys.path = saved_argv, saved_path
        _lib_exitcodes.set_crash_exit_code(saved_crash)
        _lib_exitcodes.set_caller_error_code(saved_caller)
        argparse.ArgumentParser.parse_args = real_parse  # type: ignore[method-assign]
        argparse.ArgumentParser.parse_known_args = real_parse_known  # type: ignore[method-assign]
        for key, value in saved_env.items():
            if value is not None:
                os.environ[key] = value


# ---------------------------------------------------------------------------
# Scripts outside COMMAND_MAP: captured in a child process (#4466)
# ---------------------------------------------------------------------------
# A documented `python3 scripts/…/<x>.py` can name ANY repository script, not
# just the da-tools surface, so its capture runs in a child process: a script
# that calls `os._exit(0)` at import, or hangs, must not end or stall the lint
# with a status that reads as a verdict.
#
# One child answers ONE question and exits: "capture the parser" (request
# `null`), or "capture it, then parse this argv" (request: the argv). The
# request goes in on the child's stdin and the answer comes back as one JSON
# document on its stdout (both written by the repo's one encoder,
# `encode_json`) — plain `subprocess.run(input=…, timeout=…)`, nothing held
# open between questions, so it runs the same on native Windows (where
# the hooks also run, `make win-commit`) as on POSIX: no `pass_fds`, no
# `select` on a pipe. A V5 parse request therefore re-runs the script's
# module-level code up to `parse_args` in a fresh child; the parent keeps only
# the serialised model.
_CAPTURE_TIMEOUT = 60.0      # seconds per child (one capture, or capture + one parse)
_CHILD_BOOT = ("import sys; sys.path.insert(0, sys.argv[1]); "
               "import check_cli_contract as m; m._capture_child(sys.argv[2])")


def _model_to_json(model: ParserModel) -> dict[str, Any]:
    return {"options": sorted(model.options), "arity": model.arity,
            "positionals": [list(p) for p in model.positionals],
            "subparsers": None if model.subparsers is None else {
                k: _model_to_json(v) for k, v in model.subparsers.items()},
            "slot": model.subparser_slot, "hidden": sorted(model.hidden)}


def _model_from_json(data: dict[str, Any], parser: Any = None) -> ParserModel:
    subs = data["subparsers"]
    return ParserModel(
        frozenset(data["options"]), dict(data["arity"]),
        tuple((d, a, None if c is None else tuple(c))
              for d, a, c in data["positionals"]),
        None if subs is None else {k: _model_from_json(v) for k, v in subs.items()},
        data["slot"], parser, frozenset(data["hidden"]))


def _parse_outcome(parser: argparse.ArgumentParser, argv: list[str]
                   ) -> tuple[str, str]:
    """``parser.parse_args(argv)`` as ("ok" | "exit" | "crash", stderr)."""
    err = io.StringIO()
    cwd = os.getcwd()
    scratch = tempfile.mkdtemp(prefix="cli-contract-")
    try:
        # A `type=` callable runs during parsing; a scratch cwd keeps any path
        # it touches away from the checkout.
        os.chdir(scratch)
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            parser.parse_args(argv)
        return "ok", ""
    except SystemExit as exc:
        return ("ok" if exc.code in (0, None) else "exit"), err.getvalue()
    except Exception as exc:  # noqa: BLE001 - a crashing type= is disclosed, not judged
        return "crash", f"{type(exc).__name__}: {exc}"
    finally:
        os.chdir(cwd)
        shutil.rmtree(scratch, ignore_errors=True)


def _capture_child(path: str) -> None:
    """Child-process side of ``_ask_child``: the same ``capture_parser`` the
    subcommands use, run here. Reads the request (``null`` or one argv) from
    stdin, answers with one JSON document on the ORIGINAL stdout. Before the
    script runs, fd 0 becomes the null device and fd 1 is pointed at stderr,
    so nothing the script writes — ``print``, a subprocess it starts — can be
    read as the answer. Ends with ``os._exit`` so the script's own ``atexit``
    handlers never run."""
    request = json.loads(sys.stdin.read() or "null")
    answer = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")  # dup: not inherited
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.dup2(2, 1)
    model, why, crash = capture_parser(Path(path))
    msg: dict[str, Any]
    if model is not None:
        msg = {"status": "parser", "model": _model_to_json(model)}
        if request is not None:
            kind, text = _parse_outcome(model.parser, request)
            msg.update(kind=kind, stderr=text)
    elif crash is not None:
        msg = {"status": "crash", "error": crash}
    else:
        msg = {"status": "none", "why": why}
    answer.write(encode_json(msg) + "\n")
    answer.flush()
    os._exit(0)


class _ChildLost(Exception):
    pass


def _ask_child(path: Path, argv: list[str] | None) -> dict[str, Any]:
    """One child process (``_capture_child``) for *path*: its answer, or
    ``_ChildLost`` when it exits without one or misses ``_CAPTURE_TIMEOUT``.

    What runs, in the child (cwd a scratch directory, the drift check's
    scrubbed environment, stdin the null device): the script's module-level
    code and its ``__main__`` block up to the first ``parse_args`` — or, when
    it reaches none, to the end. Never its ``atexit`` handlers."""
    scratch = tempfile.mkdtemp(prefix="cli-contract-child-")
    env = {k: v for k, v in os.environ.items() if k not in _SCRUBBED_ENV}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        # stderr to a file, not a pipe: a process the script leaves running
        # would hold a pipe open and stall the read past the timeout.
        with open(os.path.join(scratch, ".stderr"), "w+b") as err:
            try:
                proc = subprocess.run(
                    [sys.executable, "-c", _CHILD_BOOT, _THIS_DIR, str(path)],
                    input=encode_json(argv).encode("utf-8"), stdout=subprocess.PIPE,
                    stderr=err, cwd=scratch, env=env, timeout=_CAPTURE_TIMEOUT,
                    check=False)
            except subprocess.TimeoutExpired:
                raise _ChildLost(f"no answer within {_CAPTURE_TIMEOUT:g}s (killed)") from None
            answer = proc.stdout.decode("utf-8", "replace").strip()
            if proc.returncode != 0 or not answer:
                err.seek(0)
                lines = err.read().decode("utf-8", "replace").strip().splitlines()
                raise _ChildLost(
                    f"the child exited rc={proc.returncode} without answering "
                    f"(os._exit, a signal, or a crash outside the script)"
                    + (f"; stderr: {lines[-1]}" if lines else ""))
            return json.loads(answer)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


class _RemoteParser:
    """The parser of a script captured in a child process: V5 hands it an
    argv through ``outcome`` and a fresh child captures the parser again and
    parses it. A child that does not answer is recorded in *lost* under
    *key* (``scan`` makes every entry fatal), and every later request for the
    script answers "crash" without starting another child. An argv asked
    before (the same line in a page and its translation) is answered from
    the first child's reply."""

    def __init__(self, path: Path, key: str, lost: dict[str, str]) -> None:
        self.path, self.key, self.lost = path, key, lost
        self._answers: dict[tuple[str, ...], tuple[str, str]] = {}

    def outcome(self, argv: list[str]) -> tuple[str, str]:
        if self.key in self.lost:
            return "crash", self.lost[self.key]
        if tuple(argv) in self._answers:
            return self._answers[tuple(argv)]
        try:
            reply = _ask_child(self.path, argv)
        except _ChildLost as exc:
            reply = {"status": "lost", "error": str(exc)}
        if "kind" not in reply:
            self.lost[self.key] = (
                f"lost the child process while parse-checking {argv!r}: "
                f"{reply.get('error') or reply.get('why') or reply['status']} — "
                f"V5 did not run for the rest of its lines")
            return "crash", self.lost[self.key]
        self._answers[tuple(argv)] = (reply["kind"], reply["stderr"])
        return self._answers[tuple(argv)]


def capture_script_parser(path: Path, key: str | None = None,
                          lost: dict[str, str] | None = None
                          ) -> tuple[ParserModel | None, str | None, str | None]:
    """(model, why-not, crash) for a script outside COMMAND_MAP, captured in a
    child process (``_ask_child``). Exactly one of the three is set.

    A script whose capture raises, exits non-zero before ``parse_args``,
    exits the child any other way (``os._exit``, a signal) or does not answer
    within ``_CAPTURE_TIMEOUT`` is a crash: the caller makes it fatal. The
    model's parser is a ``_RemoteParser`` that records a later loss in
    *lost* under *key*."""
    try:
        msg = _ask_child(path, None)
    except _ChildLost as exc:
        return None, None, str(exc)
    if msg["status"] == "crash":
        return None, None, msg["error"]
    if msg["status"] != "parser":
        return None, msg["why"], None
    remote = _RemoteParser(path, key or str(path), {} if lost is None else lost)
    return _model_from_json(msg["model"], remote), None, None


def prometheus_commands(parsers: dict) -> set[str]:
    """Subcommands whose ``--prometheus`` may be left out because
    ``$PROMETHEUS_URL`` stands in — read off the captured parsers, where
    ``_lib_io.add_prometheus_arg`` declares it (``action.env_fallback``,
    #3528). The dispatcher no longer appends the flag; this is the one
    declaration."""
    import argparse

    def declares(parser) -> bool:
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                if any(declares(sub) for sub in action.choices.values()):
                    return True
            elif "--prometheus" in action.option_strings \
                    and getattr(action, "env_fallback", None) == "PROMETHEUS_URL":
                return True
        return False
    return {command for command, model in parsers.items()
            if getattr(model, "parser", None) is not None and declares(model.parser)}


class ExitCodes(NamedTuple):
    reachable: dict[int, list[int]]   # code -> source lines
    undecidable: list[int]            # lines whose exit expression is opaque


def _own_returns(fn: ast.AST) -> Iterator[ast.Return]:
    """``return`` statements of *fn* itself — nested defs and lambdas return
    to their own callers, not to ``sys.exit``."""
    stack = list(ast.iter_child_nodes(fn))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Return):
            yield node
        stack.extend(ast.iter_child_nodes(node))


def reachable_exit_codes(source: str) -> ExitCodes:
    """Non-zero exit codes a script can produce, by AST.

    Resolves ``sys.exit(<expr>)`` / ``raise SystemExit(<expr>)`` /
    ``die_caller_error(...)`` / ``exit_caller_error(...)`` (=2), where
    ``<expr>`` is an ``EXIT_*`` name, an int literal, an ``IfExp`` (both
    arms), a module-level name bound to an int literal, or a module-level
    function whose own ``return`` statements resolve by the same rules
    (``sys.exit(main())``, and ``_lib_exitcodes.run(main)``, which exits with
    main's return value the same way), or a ``Report(doc[, status])`` — the
    ``--json`` document handed to ``run()``, which exits with its *status*
    (0 when omitted, #3216). Anything else is
    undecidable and disclosed with its line. argparse's own rc 2 is not looked
    for here: the caller adds it for every command that HAS a parser.
    """
    tree = ast.parse(source)
    consts = dict(_EXIT_NAMES)
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, int) \
                and not isinstance(node.value.value, bool):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    consts[t.id] = node.value.value
    funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    reachable: dict[int, list[int]] = {}
    undecidable: list[int] = []

    def _add(code: int, line: int) -> None:
        reachable.setdefault(code, []).append(line)

    def _resolve_expr(expr: ast.AST | None, line: int, depth: int) -> None:
        if expr is None:
            _add(0, line)
        elif isinstance(expr, ast.Constant) and isinstance(expr.value, int) \
                and not isinstance(expr.value, bool):
            _add(expr.value, line)
        elif isinstance(expr, ast.Constant) and expr.value is None:
            _add(0, line)
        elif isinstance(expr, ast.Name) and expr.id in consts:
            _add(consts[expr.id], line)
        elif isinstance(expr, ast.Attribute) and expr.attr in consts:
            _add(consts[expr.attr], line)
        elif isinstance(expr, ast.IfExp):
            _resolve_expr(expr.body, line, depth)
            _resolve_expr(expr.orelse, line, depth)
        elif isinstance(expr, ast.Call) and ast.unparse(expr.func).split(".")[-1] == "Report":
            status = expr.args[1] if len(expr.args) > 1 else next(
                (k.value for k in expr.keywords if k.arg == "status"), None)
            _resolve_expr(status, line, depth)  # None: Report's default, 0
        elif isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) \
                and expr.func.id in funcs and depth < 3:
            for ret in _own_returns(funcs[expr.func.id]):
                _resolve_expr(ret.value, ret.lineno, depth + 1)
        else:
            undecidable.append(line)

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else (
                f.id if isinstance(f, ast.Name) else None)
            if name == "exit" and isinstance(f, ast.Attribute) \
                    and isinstance(f.value, ast.Name) and f.value.id == "sys":
                _resolve_expr(node.args[0] if node.args else None, node.lineno, 0)
            elif name in ("die_caller_error", "exit_caller_error"):
                _add(EXIT_CALLER_ERROR, node.lineno)
            elif name == "run" and isinstance(f, ast.Attribute) \
                    and isinstance(f.value, ast.Name) \
                    and f.value.id == "_lib_exitcodes" and node.args:
                # #3115: `_lib_exitcodes.run(main)` exits with main's return
                # value, exactly as `sys.exit(main())` does.
                entry = node.args[0]
                if isinstance(entry, ast.Name):
                    entry = ast.Call(func=entry, args=[], keywords=[])
                _resolve_expr(entry, node.lineno, 0)
        elif isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) \
                and isinstance(node.exc.func, ast.Name) \
                and node.exc.func.id == "SystemExit":
            _resolve_expr(node.exc.args[0] if node.exc.args else None,
                          node.lineno, 0)
    return ExitCodes(reachable, sorted(set(undecidable)))


# ---------------------------------------------------------------------------
# Shell-ish text helpers
# ---------------------------------------------------------------------------
def _cells(line: str) -> list[str]:
    r"""Table cells, splitting only on unescaped pipes.

    Not the sibling's ``_cells``, which splits on every ``|`` and cuts a
    flag cell such as ``\`--format md\|json\``` in two. No header carries an
    escaped pipe, so both readers still agree on which table they are in.
    """
    return [c.strip() for c in _UNESCAPED_PIPE.split(line.strip().strip("|"))]


def _unquote_md(line: str) -> str:
    s = line.lstrip()
    return s[2:] if s.startswith("> ") else (s[1:] if s.startswith(">") else line)


class _Fence(NamedTuple):
    char: str
    size: int
    info: str
    block: int          # ordinal of the block in the file: two equal fences differ


def _fence_open(line: str, block: int) -> _Fence | None:
    m = _FENCE_OPEN.match(line.lstrip())
    if not m:
        return None
    return _Fence(m.group(1)[0], len(m.group(1)), m.group(2).lower(), block)


def walk_lines(lines: list[str]) -> Iterator[tuple[int, str, _Fence | None]]:
    """(number, unquoted line, open fence or None) with CommonMark fence rules.

    A fence closes only on a run of the SAME character at least as long as
    the one that opened it, so a ```` fence containing ``` blocks keeps them
    as content — the same command lines pymdownx.superfences renders.
    """
    fence: _Fence | None = None
    quoted = False
    blocks = 0
    for number, raw in enumerate(lines, 1):
        unquoted = _unquote_md(raw)
        # ⛔ Inside a fence a leading `>` is content, not a blockquote marker,
        # unless the fence itself opened inside a blockquote. Stripping it
        # everywhere turned a continuation line `  > out.json` (a shell
        # redirect) into the bare word `out.json`, which the argv then carried
        # as a stray positional.
        line = raw if fence is not None and not quoted else unquoted
        opened = _fence_open(line, blocks)
        if fence is None:
            if opened:
                fence = opened
                quoted = unquoted != raw
                blocks += 1
                continue
            yield number, line, None
            continue
        if opened and opened.char == fence.char and opened.size >= fence.size \
                and not opened.info:
            fence = None
            continue
        yield number, line, fence


def split_shell_comment(line: str) -> tuple[str, str | None]:
    """(code, comment) — ``#`` opens a comment at a word start, never in quotes."""
    quote = ""
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i], line[i + 1:]
    return line, None


def _ignore_reason(m: re.Match[str]) -> str:
    """The reason of a matched marker; empty when the colon or the text is missing."""
    return m.group(2).strip() if m.group(1) else ""


def _is_placeholder(tok: str) -> bool:
    return any(c in tok for c in _PLACEHOLDER_CHARS) or tok == "..."


def _looks_like_flag(tok: str) -> bool:
    return tok.startswith("-") and tok != "-" and tok != "--" \
        and not _NEGATIVE_NUMBER.match(tok)


# Stands in for a `$` the shell does NOT expand (single-quoted, or escaped
# with a backslash) while shlex strips the quoting; turned back into `$` afterwards.
_LITERAL_DOLLAR = "\ue000"


def _mask_literal_dollars(code: str) -> str:
    """*code* with every `$` the shell would not expand replaced by
    ``_LITERAL_DOLLAR``: inside single quotes, or escaped with a backslash.

    shlex drops the quotes, after which `'$(cmd)'` and `"$(cmd)"` read the
    same; only the second runs `cmd` (#4466). Inside `"…"` a `'` is a plain
    character, so `"it's $(cmd)"` keeps its substitution.

    What this buys: a single-quoted `'$(cmd)'`, and a `\\$(cmd)` inside
    double quotes, are not read as a substitution, so `cmd` is not judged
    and not run. Known gap: an UNQUOTED `\\$(cmd)` (`echo \\$(python3
    scripts/…/x.py --flag)`) — the `$` is masked but the `(` is still lexed
    as an operator, so `cmd` is read as a command, judged, and its script
    run; a quoted lone `'('` token is likewise taken for an operator."""
    out: list[str] = []
    quote = ""
    i = 0
    while i < len(code):
        c = code[i]
        if quote == "'":
            out.append(_LITERAL_DOLLAR if c == "$" else c)
            quote = "" if c == "'" else quote
        elif c == "\\" and i + 1 < len(code):
            nxt = code[i + 1]
            out.append(_LITERAL_DOLLAR if nxt == "$" else c + nxt)
            i += 1
        else:
            out.append(c)
            if c == '"':
                quote = "" if quote == '"' else '"'
            elif c == "'" and not quote:
                quote = "'"
        i += 1
    return "".join(out)


def _unmask(tokens: list[str]) -> list[str]:
    """Undo ``_mask_literal_dollars`` on lexed tokens, and give each word
    with a `$(…)` the shell expands inside double quotes (`"$(cmd)"`, one
    shlex word) its bodies, as a ``_Subst``."""
    out: list[str] = []
    for tok in tokens:
        if isinstance(tok, _Subst):
            out.append(_Subst(tok.replace(_LITERAL_DOLLAR, "$"),
                              [_unmask(b) for b in tok.bodies]))
            continue
        bodies = [b for b in map(tokenize, _quoted_substitutions(tok)) if b]
        text = tok.replace(_LITERAL_DOLLAR, "$")
        out.append(_Subst(text, bodies) if bodies else text)
    return out


def tokenize(code: str) -> list[str] | None:
    lex = shlex.shlex(_mask_literal_dollars(_PROMPT.sub("", code)), posix=True,
                      punctuation_chars=_SHELL_PUNCT)
    lex.whitespace_split = True
    try:
        raw = [t for t in lex if t != "\\"]
        # shlex glues adjacent operators into one token (`);`, `)||`, `))`,
        # `((`); split them back into units so parentheses match one by one.
        units: list[str] = []
        for t in raw:
            units.extend(_PUNCT_UNIT.findall(t) if set(t) <= set(_SHELL_PUNCT) else [t])
        return _unmask(_collapse_substitutions(units))
    except ValueError:
        return None


class _Subst(str):
    """A word the shell expands a `$(…)` in — the ``$(...)`` placeholder of
    an unquoted one, or a double-quoted word — carrying the tokenised command
    of each (#4466: `out=$(python3 scripts/…)` runs that command too)."""
    bodies: list[list[str]]

    def __new__(cls, text: str, bodies: list[list[str]]) -> "_Subst":
        obj = super().__new__(cls, text)
        obj.bodies = bodies
        return obj


def _quoted_substitutions(word: str) -> list[str]:
    """The text of each top-level ``$( … )`` inside one shell word — the
    form a double-quoted ``"$(cmd)"`` reaches us in (#4466). Unbalanced
    parentheses give nothing (the word is not judged, as before)."""
    out: list[str] = []
    i = word.find("$(")
    while i != -1:
        depth, j = 0, i + 1
        while j < len(word):
            depth += (word[j] == "(") - (word[j] == ")")
            if depth == 0:
                break
            j += 1
        if depth != 0:
            return out
        out.append(word[i + 2:j])
        i = word.find("$(", j + 1)
    return out


def _collapse_substitutions(tokens: list[str]) -> list[str]:
    """``$( … )`` becomes ONE placeholder token, parentheses matched.

    shlex hands `$` `(` … `)` out separately, and `(` is also the subshell
    operator — without this, `--expect $(jq …) --next` is cut at the `(` and
    every flag after it goes unjudged.
    """
    out: list[str] = []
    i = 0
    while i < len(tokens):
        # `$` may carry a prefix: `$(id -u):$(id -g)` lexes as `$` `(` … `)`
        # `:$` `(` … `)`. `$((1+2))` and `$(dirname $(pwd))` nest: depth
        # counts every unit.
        if tokens[i].endswith("$") and i + 1 < len(tokens) and tokens[i + 1] == "(":
            depth = 0
            j = i + 1
            while j < len(tokens):
                depth += (tokens[j] == "(") - (tokens[j] == ")")
                if depth == 0:
                    break
                j += 1
            if depth != 0:
                raise ValueError("unbalanced $(")     # caller: unparseable
            body = _collapse_substitutions(tokens[i + 2:j])
            out.append(_Subst(tokens[i][:-1] + _SUBSTITUTION, [body] if body else []))
            i = j + 1
            continue
        out.append(tokens[i])
        i += 1
    return out


def split_commands(tokens: list[str]) -> list[list[str]]:
    """Command segments: split at control operators, redirects dropped.

    Control operators (``|`` ``&&`` ``;`` ``&`` ``(`` ``)``) start a new
    segment — `cmd && da-tools x --bad` has TWO commands and both are judged.
    A heredoc (``<<``) ends the line. A redirection (``> f``, ``>f``,
    ``2>/dev/null``, ``2>&1``, ``< f``) is dropped together with its target and
    the walk CONTINUES: the shell still hands ``--flag`` in ``cmd > out.json
    --flag`` to ``cmd``. ``<tenant>`` is a placeholder, not a redirect.
    """
    segments: list[list[str]] = []
    current: list[str] = []
    skip_next = False
    for tok in tokens:
        if skip_next:
            skip_next = tok == "&"       # `2>&1`: `&` dups, the fd follows
            continue
        if tok.startswith("<<"):
            break
        if set(tok) <= set(_SHELL_PUNCT):
            if current:
                segments.append(current)
            current = []
            continue
        if _REDIRECT.match(tok) and not (tok.startswith("<") and ">" in tok):
            skip_next = tok.rstrip("<>0123456789") == ""
            continue
        current.append(tok)
    if current:
        segments.append(current)
    return segments


class Subject(NamedTuple):
    kind: str          # "da-tools" | "image" | "python"
    command: str | None
    args: list[str]
    note: str | None   # disclosure when command is None
    # The script word of a `python3 scripts/…/<x>.py` outside
    # COMMAND_MAP (#4466): judged against its own parser when it resolves.
    script: str | None = None


def _command_start(segment: list[str]) -> int:
    """Index of the first token that can be a command word.

    Skips a `$` prompt, `VAR=value` assignments and a CI/manifest key
    (`run:`, `script:`) — the tokens that legitimately precede the command
    on the same line.
    """
    i = 0
    while i < len(segment):
        tok = segment[i]
        if tok == "$" or tok == "-" or _ASSIGNMENT.match(tok) \
                or tok in _COMMAND_KEYS:
            i += 1
            continue
        break
    return i


def _in_command_position(segment: list[str], i: int, start: int) -> bool:
    """Is token *i* where a shell would read a command word?

    Either the first word of the segment, or the word after a wrapper that
    execs its operand (`sudo`, `env`, `time`, `xargs -I{}`, `docker compose
    run --rm`, `kubectl exec pod --`). Walking back over the wrapper's own
    `-flags` is what lets `xargs -I{} da-tools` through; `docker build -t
    da-tools .` walks back to `build`, which execs nothing.
    """
    if i == start:
        return True
    j = i - 1
    while j > start and (_looks_like_flag(segment[j]) or _ASSIGNMENT.match(segment[j])):
        j -= 1
    return segment[j] in _COMMAND_WRAPPERS or segment[j] in _RESERVED_WORDS


def _script_subject(word: str, args: list[str],
                    by_script: dict[str, str]) -> "Subject | None":
    """A documented script run: its COMMAND_MAP subcommand, or a repository
    script outside the map (judged by ``script_command``), or None."""
    base = word.rsplit("/", 1)[-1]
    if base in by_script:
        return Subject("python", by_script[base], args, None)
    if "scripts/tools/" in word or word.removeprefix("./").startswith(_SCRIPT_TREE):
        return Subject("python", None, args, f"script not in COMMAND_MAP: {base}", word)
    return None


def find_subject(segment: list[str], command_map: dict[str, str],
                 stats: dict[str, int] | None = None) -> Subject | None:
    """The da-tools argv in one command segment, or None.

    Three forms: the bare binary (in command position only), an image
    reference after `run` (everything BEFORE it is a docker flag), and
    ``python3 …/<script>.py`` reverse-mapped through COMMAND_MAP.
    """
    by_script = {v: k for k, v in command_map.items()}
    start = _command_start(segment)

    def _image(i: int) -> Subject:
        if any(t == "--entrypoint" or t.startswith("--entrypoint=")
               for t in segment[:i]):
            return Subject("image", None, segment[i + 1:],
                           "entrypoint overridden; argv is not da-tools'")
        return Subject("image", None, segment[i + 1:], None)

    for i in range(start, len(segment)):
        tok = segment[i]
        if tok == "da-tools" or (tok.endswith("/da-tools") and tok[0] in "./~$"):
            if _in_command_position(segment, i, start):
                return Subject("da-tools", None, segment[i + 1:], None)
            if segment[start] in _CONTAINER_RUNTIMES and "run" in segment[start:i]:
                # `docker run -v a:b da-tools lint`: a locally built image
                # under its bare name, in the image operand's position.
                return _image(i)
            if stats is not None:
                nxt = segment[i + 1] if i + 1 < len(segment) else ""
                if nxt in command_map or nxt in _ENTRYPOINT_GLOBAL:
                    # `docker exec <ctr> da-tools lint`, `timeout 30 da-tools
                    # …` (a wrapper that eats an operand this check does not
                    # model), `│ da-tools migrate → …` (a box diagram), `[ ] 6.
                    # Sample: da-tools tenant-verify …` (a checklist item): an
                    # invocation outside command position. Disclosed, not judged.
                    stats["cmd_outside_command_position"] += 1
                else:
                    # `docker build -t da-tools .`, `helm install da-tools …`,
                    # `- name: da-tools`: the word names something.
                    stats["cmd_bare_not_command"] += 1
            continue
        if _IMAGE_REF.match(tok):
            # An image reference is a subject only where the image is RUN:
            # `docker pull/push/tag`, `kind load docker-image` and a YAML
            # `image:` line name the same reference and execute nothing.
            # "Something before it is `run`" is the derivable property
            # (docker / podman / nerdctl / `compose run` all spell it that way).
            if "run" not in segment[start:i]:
                continue
            return _image(i)
        if _PY_INTERPRETER.match(tok.rsplit("/", 1)[-1]) \
                and _in_command_position(segment, i, start):
            # Only where the shell runs it, like the `.py` branch below:
            # `echo python3 scripts/x.py` prints words and runs nothing, and
            # capturing x.py's parser would run x.py (#4466).
            # interpreter flags (`py -3`, `python3 -X utf8`) sit before the script
            j = i + 1
            while j < len(segment) and segment[j].startswith("-"):
                if segment[j] == "-m" and j + 1 < len(segment) \
                        and segment[j + 1].startswith("scripts."):
                    # `python3 -m scripts.tools.ops.x` (#4466): the module
                    # IS a repository script.
                    word = segment[j + 1].replace(".", "/") + ".py"
                    return _script_subject(word, segment[j + 2:], by_script)
                j += 1 + (segment[j] in ("-X", "-W", "-m", "-c"))
            if j < len(segment) and segment[j].endswith(".py"):
                found = _script_subject(segment[j], segment[j + 1:], by_script)
                if found is not None:
                    return found
            continue
        if tok.endswith(".py") and tok.removeprefix("./").startswith(_SCRIPT_TREE) \
                and _in_command_position(segment, i, start) \
                and (tok.startswith("./") or i + 1 < len(segment)):
            # `./scripts/…/x.py --flag`, `scripts/…/x.py --flag` (#4466): the
            # script run directly, through its shebang. A bare
            # `scripts/…/x.py` — no interpreter, no `./`, no argument — is
            # prose naming a file (an ADR's code span), not a command: it is
            # neither judged nor run.
            found = _script_subject(tok, segment[i + 1:], by_script)
            if found is not None:
                return found
    if stats is not None and segment and segment[start:start + 1] \
            and segment[start] in _CONTAINER_RUNTIMES and "run" in segment[start:]:
        # `docker run $IMAGE …`, `kubectl run x --image=… -- …`: something is
        # run and we cannot tell what. Disclosed, not guessed.
        stats["cmd_run_without_image"] += 1
    return None


# ---------------------------------------------------------------------------
# Judging one argv
# ---------------------------------------------------------------------------
class _Resolved(NamedTuple):
    verdict: str | None     # None = accepted; "V2" = unique prefix; "V1" = rejected
    option: str | None      # the option string argparse would bind
    attached: bool          # the value is inside the token (`-oVALUE`, `-vqoX`)


def resolve_flag(name: str, model: ParserModel) -> _Resolved:
    """One flag token against one parser, with argparse's own rules.

    Long: exact, else a UNIQUE prefix (V2), else rejected (unknown or an
    ambiguous prefix — argparse rc 2 either way). Short: exact, else a
    cluster `-vq[o[VALUE]]` where every character is a declared short option,
    all but the last take no value, and the last may carry its value inline.
    """
    if name in model.options or name in _PARSER_GLOBAL:
        return _Resolved(None, name, False)
    if name.startswith("--"):
        hits = sorted(o for o in model.options
                      if o.startswith("--") and o.startswith(name))
        if len(hits) == 1:
            return _Resolved("V2", hits[0], False)
        return _Resolved("V1", None, False)
    for k in range(1, len(name)):
        short = "-" + name[k]
        if short not in model.options:
            return _Resolved("V1", None, False)
        if model.arity.get(short) != 0:
            # this one takes a value: the rest of the token is that value
            return _Resolved(None, short, k + 1 < len(name))
    return _Resolved(None, "-" + name[-1], False)


def judge_argv(args: list[str], command: str, model: ParserModel | None,
               injected: frozenset[str], stats: dict[str, int],
               file: str, line: int) -> list[Finding]:
    """Findings for the tokens after the subcommand of one command."""
    findings: list[Finding] = []
    if model is None:
        stats["cmd_no_parser"] += 1
        return findings
    parser = model
    positional_index = 0
    after_double_dash = False
    i = 0
    while i < len(args):
        tok = args[i]
        i += 1
        if after_double_dash:
            stats["cmd_positionals"] += 1
            continue
        if tok == "--":
            after_double_dash = True
            continue
        if _looks_like_flag(tok):
            name, eq, _val = tok.partition("=")
            if _is_placeholder(name):
                stats["cmd_placeholder_flags"] += 1
                continue
            if name in injected:
                res = _Resolved(None, name, False)
                arity: Any = 1
            else:
                res = resolve_flag(name, parser)
                arity = parser.arity.get(res.option, 0) if res.option else 0
                if res.attached:
                    arity = 0
            stats["scored"] += 1
            if res.verdict == "V2":
                findings.append(Finding(
                    "V2", file, line, command, name,
                    f"`{name}` is not a flag of `{command}`; argparse accepts it "
                    f"only as an abbreviation of `{res.option}` (rc=0, bound to "
                    f"that flag — #1514). Spell it out as `{res.option}` AND "
                    f"re-check the value and the prose around it: the target "
                    f"flag's meaning (a directory vs a file, a different unit) "
                    f"is what the abbreviation was hiding, so the example and "
                    f"its expected output change with it (#1514)."))
            elif res.verdict == "V1":
                findings.append(Finding(
                    "V1", file, line, command, name,
                    f"`{command}` does not declare `{name}` — copying this line "
                    f"gives `unrecognized arguments`, rc=2. Use a flag the CLI "
                    f"declares (see `{_shown(command)} --help`); a deliberately "
                    f"aspirational example needs `# {INLINE_IGNORE}: <why>`."))
                if not eq and i < len(args) and not _looks_like_flag(args[i]):
                    # The word after an undeclared flag is most likely ITS
                    # value; read as a positional it would be a second, noise
                    # finding (`--repo r snapshot` → `r` "not an action").
                    stats["cmd_skipped_values"] += 1
                    i += 1
                continue
            if eq or arity == 0:
                continue
            if arity == "?" or arity == 1 or isinstance(arity, int):
                want = 1 if arity == "?" else arity
                while want > 0 and i < len(args) and not _looks_like_flag(args[i]):
                    i += 1
                    want -= 1
            else:  # "var": greedy until the next flag-looking token
                while i < len(args) and not _looks_like_flag(args[i]):
                    i += 1
            continue
        # a non-flag token: positional, or the sub-subcommand slot
        if parser.subparsers is not None and positional_index == parser.subparser_slot:
            if tok in parser.subparsers:
                parser = parser.subparsers[tok]
                positional_index = 0
                stats["scored"] += 1
                continue
            if _is_placeholder(tok):
                stats["cmd_placeholder_subcommands"] += 1
                return findings
            stats["scored"] += 1
            findings.append(Finding(
                "V1", file, line, command, tok,
                f"`{command}` has no action `{tok}` (choices: "
                f"{', '.join(sorted(parser.subparsers))})."))
            return findings
        positional_index += 1
        stats["cmd_positionals"] += 1
    return findings


def _shell_string_index(segment: list[str], k: int) -> int | None:
    """Index of the string a shell at *k* runs, or None when no `-c` follows.

    A shell reads its short options in any order and position (`-x -c`,
    `--norc -c`), `-o`/`+o` take a value, and `--` ends the options; the
    string is the first operand after all of that.
    """
    j = k + 1
    while j < len(segment):
        tok = segment[j]
        if _DASH_C.match(tok):
            j += 1
            if j < len(segment) and segment[j] == "--":
                j += 1
            return j
        if tok in ("-o", "+o"):
            j += 2
            continue
        if tok == "--" or not (tok.startswith("-") or tok.startswith("+")):
            return None
        j += 1
    return None


def _any_shell_c(segment: list[str], start: int) -> int | None:
    """Index of the string of the first `shell … -c` in the segment, wherever it sits."""
    for k in range(start, len(segment) - 1):
        if segment[k].rsplit("/", 1)[-1] in _SHELLS:
            idx = _shell_string_index(segment, k)
            if idx is not None:
                return idx
    return None


def _shell_c_index(segment: list[str], start: int) -> int | None:
    """Index of the string of a shell that RUNS with `-c`, or None.

    Three placements: `sh -c …` with the shell in command position;
    `docker run --entrypoint sh <image> -c …` (the `-c` follows the image);
    and `docker run … <image> sh -c …` under an image that is NOT da-tools.
    A shell after an operand-eating wrapper (`docker exec <ctr> sh -c …`) is
    not one of them: its string is disclosed by judge_tokens, not judged.
    """
    for k in range(start, len(segment) - 1):
        if segment[k].rsplit("/", 1)[-1] in _SHELLS:
            idx = _shell_string_index(segment, k)
            before = segment[start:k]
            if idx is not None and (
                    _in_command_position(segment, k, start)
                    or ("run" in before and not any(_IMAGE_REF.match(t) for t in before))):
                return idx
        if _IMAGE_REF.match(segment[k]):
            before = segment[start:k]
            if any(t in ("--entrypoint",) or t.startswith("--entrypoint=") for t in before):
                shell = next((before[i + 1] for i, t in enumerate(before[:-1])
                              if t == "--entrypoint"), "")
                shell = shell or next((t.split("=", 1)[1] for t in before
                                       if t.startswith("--entrypoint=")), "")
                idx = _shell_string_index(segment, k)
                if shell.rsplit("/", 1)[-1] in _SHELLS and idx is not None:
                    return idx
    return None


_SYNOPSIS_MARKS = ("[", "]", "...", "…")
_PARSE_ERROR = re.compile(r"error: (.*)$")
_VALUE_FREE_ERRORS = ("the following arguments are required:",
                      "unrecognized arguments:", "one of the arguments ")
_REQUIRED_GROUP = re.compile(r"^one of the arguments (.+) is required$")


def _is_synopsis(tok: str) -> bool:
    """`[options]`, `[--flag <x>]`, `<a>...`: usage notation, not an argv."""
    return tok.startswith("[") or tok.endswith("]") or tok.endswith(("...", "…"))


def _parse_error(parser: argparse.ArgumentParser, argv: list[str],
                 stats: dict[str, int]) -> str | None:
    """argparse's own error for ``argv`` (None when it parses; "" on a crash).

    A script captured in a child process (``_RemoteParser``) is parsed there."""
    remote = getattr(parser, "outcome", None)
    kind, text = remote(argv) if remote else _parse_outcome(parser, argv)
    if kind == "ok":
        stats["cmd_parse_ok"] += 1    # the parser answered and accepted it
        return None
    if kind == "crash":
        stats["cmd_parse_crashed"] += 1
        return ""
    last = (text.strip().splitlines() or [""])[-1]
    m = _PARSE_ERROR.search(last)
    return m.group(1) if m else last


def judge_parse(args: list[str], command: str, model: ParserModel,
                injected: frozenset[str], stats: dict[str, int],
                file: str, line: int, substituted: bool = False) -> list[Finding]:
    """V5: the documented argv handed to the subcommand's own ``parse_args``.

    V1 reads the argv one flag at a time against the option list, so a line
    whose every flag exists can still fail as a whole: a required flag left
    out, a word after a store_true flag that becomes an extra positional, a
    value ``choices``/``type=`` refuse. Only the real parser answers that.

    Placeholders are words standing for a value the reader fills in, so an
    error ABOUT a value is not judged while any placeholder is on the line;
    a missing required argument or an extra positional does not depend on
    what the values are, so those still are.

    A flag declared with an env fallback (``--prometheus`` made by
    ``_lib_io.add_prometheus_arg``, ``action.env_fallback``, #3528) is
    supplied only to answer "is it missing": ``$PROMETHEUS_URL`` stands in
    for it, so a line that fails for that reason alone passes on a retry with
    it and is disclosed. It is NOT added up front: where ``--prometheus``
    shares a mutually exclusive group with another source flag (``--endpoint``,
    issue 1513), adding it makes argparse refuse the line.
    """
    parser = model.parser
    if parser is None:
        return []
    if any(_is_synopsis(tok) for tok in args):
        stats["cmd_synopsis"] += 1
        return []
    # V1 accepts an injected flag even where the parser does not declare it
    # (it is the dispatcher's word); drop it with its value so V5 does not
    # report the same token a second time.
    argv: list[str] = []
    i = 0
    while i < len(args):
        name, eq, _ = args[i].partition("=")
        if name in injected and name not in model.options:
            i += 1 if eq or i + 1 >= len(args) or _looks_like_flag(args[i + 1]) else 2
            continue
        argv.append(args[i])
        i += 1
    reason = _parse_error(parser, argv, stats)
    if not reason:
        return []
    group = _REQUIRED_GROUP.match(reason)
    if reason.startswith(_VALUE_FREE_ERRORS[0]) or group:
        # "the following arguments are required: A, B" needs all of them;
        # a required mutually exclusive group ("one of the arguments A B is
        # required") needs any one — the injected one is enough.
        named = set((group.group(1) if group else reason.split(":", 1)[1])
                    .replace(",", " ").split())
        supply = named & injected & model.options if group else named
        if supply and supply <= injected and supply <= model.options:
            for flag in sorted(supply)[:1] if group else sorted(supply):
                argv += [flag, "http://injected.invalid"]
            retry = _parse_error(parser, argv, stats)
            if retry is None:
                stats["cmd_injected_assumed"] += 1
                return []
            if not retry:
                return []
            reason = retry
    if not reason.startswith(_VALUE_FREE_ERRORS) \
            and any(_is_placeholder(tok) for tok in args):
        stats["cmd_parse_placeholder_value"] += 1
        return []
    if reason.startswith(_VALUE_FREE_ERRORS[1]) and (
            substituted or any(_SUBSTITUTION in tok for tok in argv) or all(
                _is_placeholder(tok) for tok in reason.split(":", 1)[1].split())):
        # `$(pwd)/conf.d` is one shell word, but the tokenizer collapses the
        # substitution and leaves `/conf.d` beside it: with a `$(…)` on the
        # line the word boundaries are not the shell's, so a "stray word" is
        # not a finding. The `$(…)` need not survive into the argv: in
        # `> out-$(date +%F).json` the redirect drops `out-$(...)` with its
        # target and the residue `.json` is all the argv sees, so the caller
        # says whether the LINE had one (`substituted`).
        stats["cmd_parse_placeholder_value"] += 1
        return []
    stats["scored"] += 1
    return [Finding(
        "V5", file, line, command, reason,
        f"`{_shown(command)}` rejects this argv as a whole: `{reason}` — "
        f"copying the line gives rc=2 even though every flag on it exists. "
        f"Fix the line (a missing required flag, a stray word after a flag "
        f"that takes no value, a value outside `choices`); a deliberately "
        f"partial example needs `# {INLINE_IGNORE}: <why>`.")]


class _Ctx(NamedTuple):
    command_map: dict[str, str]
    parsers: dict[str, ParserModel]
    injected_for: dict[str, frozenset[str]]
    stats: dict[str, int]
    ignore_sites: set[tuple[str, int]]    # (file, line) of every marker with a reason
    repo_root: Path = REPO_ROOT
    # repo-relative script -> the stat its invocations count under (#4466),
    # asked once each.
    script_misses: dict[str, str] | None = None
    # repo-relative script -> what stopped its capture, or the child lost
    # while parse-checking one of its lines (V5): the gate did not finish
    # for it, so the scan reports every entry as fatal (rc 2).
    script_crashes: dict[str, str] | None = None


def _calls_argument_parser(source: str) -> bool:
    """Does *source* construct an ``ArgumentParser`` anywhere (AST)?

    Asked BEFORE a script outside COMMAND_MAP is run (#4466): a script whose
    source never builds one is disclosed and not run at all. Anywhere means
    anywhere — a parser built only in a helper nobody calls still passes this
    check, and that script is then run to the end (in the child process,
    ``capture_script_parser``). ``ArgumentParser(…)``, ``argparse.Argument
    Parser(…)`` under any module alias, ``from argparse import
    ArgumentParser as X`` then ``X(…)``, and a class this file derives from
    any of those (``class _P(argparse.ArgumentParser)`` then ``_P(…)``,
    ``waveform_score.py``) — through any number of local subclasses. The
    tools' own class, ``_lib_exitcodes.ToolArgumentParser`` (#4056), counts
    the same way, by either spelling."""
    tree = ast.parse(source)
    names = {"ArgumentParser", "ToolArgumentParser"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "argparse":
            names |= {a.asname for a in node.names
                      if a.name == "ArgumentParser" and a.asname}

    def _is_parser(f: ast.expr) -> bool:
        return (isinstance(f, ast.Name) and f.id in names) \
            or (isinstance(f, ast.Attribute)
                and f.attr in ("ArgumentParser", "ToolArgumentParser"))

    classes = [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
    grew = True
    while grew:
        found = {c.name for c in classes
                 if c.name not in names and any(map(_is_parser, c.bases))}
        names |= found
        grew = bool(found)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _is_parser(node.func):
            return True
    return False


def script_command(script: str, ctx: "_Ctx") -> str | None:
    """The parser key of a documented ``python3 <script>.py`` outside
    COMMAND_MAP, or None when it cannot be judged (#4466).

    The script word is read as the reader would run it from a checkout: a
    path relative to the repository root (`./` allowed), under
    ``scripts/``, naming a file that exists. Its parser is captured by
    ``capture_script_parser`` (a child process), once per script, and kept
    in ``ctx.parsers`` under that path — so every carrier, the ledger and the
    ignore marker treat it as one more command. A word with a variable or a
    placeholder in it, an absolute path, a file that is not there, a script
    whose source builds no ``ArgumentParser`` (not run at all), or one that
    never reaches ``parse_args`` stays a disclosure, each counted under its
    own stat. A script whose capture CRASHES — raises, ends the child any other
    way (``os._exit``, a signal) or does not answer in time — is not a
    disclosure: the gate did not run for it, so ``scan`` reports it fatal
    (rc 2), named."""
    rel = script[2:] if script.startswith("./") else script
    if (not rel.startswith(_SCRIPT_TREE) or ".." in rel.split("/")
            or any(c in rel for c in _PLACEHOLDER_CHARS + "$")):
        ctx.stats["cmd_script_unresolved"] += 1
        return None
    if rel in ctx.parsers:
        return rel
    misses = ctx.script_misses if ctx.script_misses is not None else {}
    crashes = ctx.script_crashes if ctx.script_crashes is not None else {}
    if rel not in misses and rel not in crashes:
        # Read and run the file the path RESOLVES to, and only when that is
        # still under the checkout's scripts/: a symlink pointing outside it
        # is a path this check does not follow (#4466).
        path = (ctx.repo_root / rel).resolve()
        if not path.is_relative_to((ctx.repo_root / _SCRIPT_TREE).resolve()) \
                or not path.is_file():
            misses[rel] = "cmd_script_unresolved"
        else:
            try:
                runnable = _calls_argument_parser(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, SyntaxError, ValueError) as exc:
                crashes[rel] = f"cannot read its source: {type(exc).__name__}: {exc}"
                return None
            if not runnable:
                misses[rel] = "cmd_script_not_run"
            else:
                model, _why, crash = capture_script_parser(path, rel, crashes)
                if crash is not None:
                    crashes[rel] = crash
                    return None
                if model is None:
                    misses[rel] = "cmd_script_no_parser"
                else:
                    ctx.parsers[rel] = model
                    return rel
    if rel in crashes:
        return None
    ctx.stats[misses[rel]] += 1
    return None


def _shown(command: str) -> str:
    """How the reader runs *command*: a subcommand, or a script path."""
    return f"python3 {command}" if command.endswith(".py") else f"da-tools {command}"


def judge_tokens(tokens: list[str], rel: str, number: int, ctx: _Ctx,
                 carrier: str, depth: int = 0) -> list[Finding]:
    """Every command segment of one tokenised line, judged."""
    findings: list[Finding] = []
    if depth < 3:
        # `out=$(python3 scripts/…)`: the command inside a substitution runs
        # too (#4466), so its body is judged like a line of its own.
        for tok in tokens:
            for body in getattr(tok, "bodies", ()):
                ctx.stats["cmd_substitutions"] += 1
                findings += judge_tokens(body, rel, number, ctx, carrier, depth + 1)
    for segment in split_commands(tokens):
        start = _command_start(segment)
        dash_c = _shell_c_index(segment, start)
        if dash_c is not None:
            # `sh -c "da-tools …"` / `bash -lc '…'`: the quoted string is the
            # command line, the rest is wrapper. Only when the shell really
            # runs: in command position, as `--entrypoint sh`, or as the argv
            # of a `run` under an image that is NOT da-tools. Under a da-tools
            # image with no --entrypoint, `sh` is argv[0] handed to
            # entrypoint.py — `Unknown command 'sh'` — and stays a V0 below
            # (the string's own da-tools is then disclosed, see subject is None).
            # Same rule at any depth (`out=$(sh -c '…')` runs it too), under
            # the same nesting cap as a substitution body.
            inner = tokenize(segment[dash_c]) if dash_c < len(segment) else None
            if inner is None:
                ctx.stats["cmd_unparseable"] += 1
            elif depth < 3:
                ctx.stats["cmd_sh_c_strings"] += 1
                findings += judge_tokens(inner, rel, number, ctx, carrier, depth + 1)
            continue
        # A shell string that does NOT run as such (`docker exec <ctr> sh -c
        # "da-tools …"`, `sh` as argv[0] of a da-tools image) may still carry
        # a da-tools inside: disclosed, not judged — at any depth.
        any_c = _any_shell_c(segment, start)
        inner = tokenize(segment[any_c]) \
            if any_c is not None and any_c < len(segment) else None
        if inner and any(find_subject(seg, ctx.command_map) is not None
                         for seg in split_commands(inner)):
            ctx.stats["cmd_outside_command_position"] += 1
        subject = find_subject(segment, ctx.command_map, ctx.stats)
        if subject is None:
            continue
        ctx.stats[carrier] += 1
        args = subject.args
        command = subject.command
        seg_findings: list[Finding] = []
        if command is None and subject.note and subject.script:
            command = script_command(subject.script, ctx)   # counts its own miss
            if command is None:
                continue
        if command is None and subject.note:
            ctx.stats["cmd_entrypoint_override" if subject.kind == "image"
                      else "cmd_script_unresolved"] += 1
            continue
        if command is None:
            if not args:
                continue
            head = args[0]
            if head in _ENTRYPOINT_GLOBAL:
                continue
            if _is_placeholder(head):
                ctx.stats["cmd_placeholder_subcommands"] += 1
                continue
            ctx.stats["scored"] += 1
            command = head
            if head not in ctx.command_map:
                seg_findings.append(Finding(
                    "V0", rel, number, head, head,
                    f"`da-tools {head}` — no such subcommand in COMMAND_MAP "
                    f"(rc=2). Use a real subcommand; a deliberately aspirational "
                    f"example needs `{INLINE_IGNORE}: <why>` (shell comment in a "
                    f"fence, `<!-- … -->` in prose or a table row)."))
            else:
                args = args[1:]
        if not seg_findings:
            seg_findings = judge_argv(
                args, command, ctx.parsers.get(command),
                ctx.injected_for.get(command, frozenset()), ctx.stats, rel, number)
        model = ctx.parsers.get(command)
        if not seg_findings and carrier == "cmd_segments" and model is not None:
            seg_findings = judge_parse(
                args, command, model, ctx.injected_for.get(command, frozenset()),
                ctx.stats, rel, number,
                substituted=any(_SUBSTITUTION in tok for tok in tokens))
        findings += seg_findings
    return findings


# ---------------------------------------------------------------------------
# Carrier A: fenced commands, inline spans, manifest args
# ---------------------------------------------------------------------------
def _logical_lines(lines: list[str]) -> list[tuple[int, str]]:
    """Fenced-block content as (first line number, joined text) pairs.

    In a ``diff`` fence only the ``+`` lines are commands a reader would copy
    (the ``+`` stripped); ``-`` lines are the OLD text and are not judged.
    """
    out: list[tuple[int, str]] = []
    buf: list[str] = []
    start = 0
    current: _Fence | None = None
    for number, line, fence in walk_lines(lines):
        if fence != current:
            if buf:
                out.append((start, " ".join(buf)))
                buf = []
            current = fence
        if fence is None:
            continue
        if fence.info == "diff":
            if not line.startswith("+"):
                continue
            line = line[1:]
        if not buf:
            start = number
        stripped = line.rstrip()
        if stripped.endswith("\\"):
            buf.append(stripped[:-1].rstrip())
            continue
        buf.append(line)
        out.append((start, " ".join(buf)))
        buf = []
    if buf:
        out.append((start, " ".join(buf)))
    return out


def _fence_blocks(lines: list[str]) -> list[tuple[int, list[str]]]:
    """(first line number, lines) of every fenced block."""
    blocks: list[tuple[int, list[str]]] = []
    buf: list[str] = []
    start = 0
    current: _Fence | None = None
    for number, line, fence in walk_lines(lines):
        if fence != current:
            if buf:
                blocks.append((start, buf))
                buf = []
            current = fence
            start = number
        if fence is not None:
            buf.append(line)
    if buf:
        blocks.append((start, buf))
    return blocks


_LIST_ITEM = re.compile(r"^(\s*)-\s+(.*)$")
_KEY = re.compile(r"^(\s*)(-\s+)?([A-Za-z_][\w-]*):\s*(.*)$")
_BLOCK_SCALAR = re.compile(r"^[|>][-+]?$")
_MANIFEST_KEYS = frozenset({"image", "entrypoint", "command", "args"})


def _yaml_code(raw: str) -> str:
    """The line without its trailing comment: YAML and the shell open one the same way."""
    return split_shell_comment(raw)[0]


def _yaml_list(value: str, following: list[str], indent: int
               ) -> tuple[list[str] | None, int]:
    """(items, lines used after the key line) of a YAML list.

    Given as a flow list (`[a, "b"]`, closed on this or a later line), as
    `- item` lines (which may sit at the key's own indent), or as one plain
    string that compose splits like a shell line. A `- |` item stays the
    literal `|`: its content lines are the fenced-line carrier's to judge.
    """
    value = value.strip()
    if value.startswith("["):
        used = 0
        while not value.endswith("]") and used < len(following):
            value += " " + _yaml_code(following[used]).strip()
            used += 1
        if not value.endswith("]"):
            return None, 0
        return [v.strip().strip("\"'") for v in value[1:-1].split(",") if v.strip()], used
    if value:
        return (None if _BLOCK_SCALAR.match(value) else tokenize(value)), 0
    items: list[str] = []
    used = 0
    for raw in following:
        m = _LIST_ITEM.match(_yaml_code(raw))
        if not m or len(m.group(1)) < indent:
            break
        items.append(m.group(2).strip().strip("\"'"))
        used += 1
    return items, used


class ManifestArgv(NamedTuple):
    at: int                 # block offset of the line the argv is reported at
    argv: list[str] | None  # None: the lines were read but run no da-tools
    consumed: set[int]      # block offsets the fenced-line carrier must skip


def _is_shell(word: str) -> bool:
    return word.rsplit("/", 1)[-1] in _SHELLS


def manifest_argvs(block: list[str], stats: dict[str, int] | None = None
                   ) -> list[ManifestArgv]:
    """da-tools argvs declared by ``command:``/``args:`` lists.

    Two schemas, told apart by the enclosing key: under k8s ``containers:``
    the ``command:`` REPLACES the image entrypoint (a da-tools image running
    ``["python3", "-m", "http.server"]`` runs no da-tools at all; counted as
    an entrypoint override), so only ``command: ["da-tools", …]``, a shell
    ``-c`` string, or ``args:`` under an untouched da-tools image are argv.
    Under compose ``services:`` the ``command:`` is the CMD and the entrypoint
    stays da-tools unless an ``entrypoint:`` key replaces it, so the whole
    list is argv. A container's keys are collected first and judged together,
    so their order in the file does not matter.
    """
    out: list[ManifestArgv] = []
    compose = False
    image: str | None = None
    keys: dict[str, tuple[list[str] | None, int, set[int]]] = {}
    key_indent: int | None = None    # column of the container's own keys

    def _flush() -> None:
        ep, command, args = (keys.get(k) for k in ("entrypoint", "command", "args"))
        is_datools = bool(image and _IMAGE_REF.match(image))
        used: set[int] = set().union(*(k[2] for k in (ep, command, args) if k))
        # The process the container runs, as (word, block offset it came from):
        # compose = entrypoint + command; k8s = command + args.
        parts: list[tuple[str, int]] = []
        overridden = False
        if compose and ep and ep[0] and ep[0][0].rsplit("/", 1)[-1] != "da-tools":
            parts += [(t, ep[1]) for t in ep[0]]
            overridden = True
        if command and command[0]:
            parts += [(t, command[1]) for t in command[0]]
        if not compose and args and args[0]:
            parts += [(t, args[1]) for t in args[0]]
        full = [t for t, _ in parts]
        if not full:
            return
        if _is_shell(full[0]):
            k = next((i for i, c in enumerate(full[:-1]) if _DASH_C.match(c)), None)
            if k is not None:
                # `sh -c "da-tools …"` however the string is split over the
                # keys; a `- |` string is judged where it is written
                if not _BLOCK_SCALAR.match(full[k + 1]):
                    out.append(ManifestArgv(parts[k + 1][1], ["sh", "-c", full[k + 1]], used))
                return
        if full[0] == "da-tools":
            if len(full) > 1:
                out.append(ManifestArgv(parts[-1][1], full[1:], used))
            return
        if not is_datools:
            return
        if compose and not overridden:
            out.append(ManifestArgv(parts[0][1], full, used))
            return
        if not compose and not (command and command[0]):
            out.append(ManifestArgv(parts[0][1], full, used))
            return
        # k8s `command:` and compose `entrypoint:` replace the image's
        # entrypoint: nothing in these lists is da-tools' argv, not even a
        # `- da-tools …` item under `args:`
        if stats is not None:
            stats["cmd_entrypoint_override"] += 1
        out.append(ManifestArgv(parts[0][1], None, used))

    for idx, raw in enumerate(block):
        m = _KEY.match(_yaml_code(raw))
        if not m:
            continue
        indent, key, value = len(m.group(1)), m.group(3), m.group(4)
        if key_indent is not None and indent < key_indent:
            # a line left of the container's keys starts another container
            # (`- name:` of the next pod entry, the next compose service, or
            # a higher-level key); `env:` items sit deeper and are not one
            _flush()
            image, keys, key_indent = None, {}, None
        if key in ("services", "containers", "initContainers"):
            compose = key == "services"
            continue
        if key not in _MANIFEST_KEYS:
            continue
        if key_indent is None:
            key_indent = m.start(3)
        if key == "image":
            image = value.strip().strip("\"'")
            continue
        items, used = _yaml_list(value, block[idx + 1:], m.start(3))
        keys[key] = (items, idx, set(range(idx, idx + used + 1)))
    _flush()
    return out


_MANIFEST_NOTE = (f" For a manifest list the `# {INLINE_IGNORE}: <why>` goes at the end "
                  f"of the `args:` / `command:` line this finding points at.")


def _fence_reason(comment: str | None, rel: str, number: int, errors: list[str]
                  ) -> tuple[str | None, bool]:
    """(reason, usable): the marker of a shell comment; a reason-less marker is an error."""
    m = _FENCE_IGNORE.match(comment) if comment is not None else None
    if not m:
        return None, True
    reason = _ignore_reason(m)
    if not reason:
        errors.append(f"{rel}:{number}: `{INLINE_IGNORE}` without a reason — "
                      f"write `# {INLINE_IGNORE}: <why this line is exempt>`")
        return None, False
    return reason, True


def scan_commands(doc: Path, rel: str, ctx: _Ctx, errors: list[str]) -> list[Finding]:
    """Fenced lines, inline spans and manifest argvs of one document."""
    findings: list[Finding] = []
    lines = doc.read_text(encoding="utf-8").splitlines()
    consumed: set[int] = set()
    for start, block in _fence_blocks(lines):
        for item in manifest_argvs(block, ctx.stats):
            consumed |= {start + o for o in item.consumed}
            if item.argv is None:
                continue
            number = start + item.at
            reason, usable = _fence_reason(split_shell_comment(block[item.at])[1],
                                           rel, number, errors)
            if not usable:
                continue
            ctx.stats["cmd_manifest_argvs"] += 1
            if item.argv[:2] == ["sh", "-c"]:
                inner = tokenize(item.argv[2]) if len(item.argv) > 2 else None
                if inner is None:
                    ctx.stats["cmd_unparseable"] += 1
                    continue
                tokens = inner
            else:
                tokens = ["da-tools"] + item.argv
            if reason is not None:
                ctx.stats["ignored"] += 1
                ctx.ignore_sites.add((rel, number))
            found = judge_tokens(tokens, rel, number, ctx, "cmd_segments")
            findings += _dedupe([f._replace(message=f.message + _MANIFEST_NOTE)
                                 for f in found], reason)
    for number, text in _logical_lines(lines):
        if number in consumed:
            continue
        code, comment = split_shell_comment(text)
        reason, usable = _fence_reason(comment, rel, number, errors)
        if not usable:
            continue
        tokens = tokenize(code)
        if tokens is None:
            ctx.stats["cmd_unparseable"] += 1
            continue
        if reason is not None:
            ctx.stats["ignored"] += 1
            ctx.ignore_sites.add((rel, number))
        findings += _dedupe(judge_tokens(tokens, rel, number, ctx, "cmd_segments"), reason)
    for number, line, fence in walk_lines(lines):
        if fence is not None:
            continue
        reason = None
        m = _ROW_IGNORE.search(line) if INLINE_IGNORE in line else None
        if m:
            reason = _ignore_reason(m)
            line = line[:m.start()] + line[m.end():]
            if not reason:
                errors.append(f"{rel}:{number}: `{INLINE_IGNORE}` without a reason — "
                              f"write `<!-- {INLINE_IGNORE}: <why> -->`")
                continue
            ctx.stats["ignored"] += 1
            ctx.ignore_sites.add((rel, number))
        if "`" not in line:
            continue
        for span in _SPAN.findall(line):
            tokens = tokenize(span)
            if tokens is None:
                ctx.stats["cmd_unparseable"] += 1
                continue
            findings += _dedupe(judge_tokens(tokens, rel, number, ctx, "inline_spans"),
                                reason)
    return findings


_TABLE_CMD = re.compile(r"^`(?:da-tools\s+)?([A-Za-z][\w-]*)`")
# A column that carries a command's flags: 常用 Flag / Key Flags / 最小參數 /
# Minimum Parameters. Matched on the header, not on the cell shape, so a
# prose column that merely mentions a flag stays prose.
_FLAG_COLUMN = re.compile(r"flag|參數|param", re.I)


def _flag_union(model: ParserModel) -> ParserModel:
    """Every option of the parser and all its sub-parsers, as one flat model.

    A flag-list cell names flags without saying which action they belong to,
    so a tool with sub-commands is judged against the union: a flag no action
    declares is still caught, a flag declared by a different action than the
    reader needs is not (disclosed as NOT scored).
    """
    options = set(model.options)
    arity = dict(model.arity)
    for sub in (model.subparsers or {}).values():
        u = _flag_union(sub)
        options |= u.options
        arity.update(u.arity)
    return ParserModel(frozenset(options), arity, (), None, None)


def scan_command_tables(doc: Path, rel: str, ctx: _Ctx,
                        errors: list[str]) -> list[Finding]:
    """Carrier D (本輪決策 D1): a command column paired with its flag column.

    A row whose first cell is a subcommand (`` `diagnose` ``) and whose header
    names a flag column is read as that command's flags. A cell of code spans
    (`` `--config-dir <dir>` ``) is an argv fragment and gets V0–V2 like a
    fenced line would, minus V5 (a fragment is not a whole command line); a
    cell of bare text (``--config-dir <PATH>, --namespace <NS>``) is a list
    and each flag is resolved on its own. A span that already starts with
    ``da-tools`` is the inline-span carrier's.
    """
    findings: list[Finding] = []
    lines = doc.read_text(encoding="utf-8").splitlines()
    header: list[str] | None = None
    for number, line, fence in walk_lines(lines):
        if fence is not None or not line.lstrip().startswith("|"):
            header = None
            continue
        cells = _cells(line)
        if header is None:
            header = cells
            continue
        if set("".join(cells)) <= set("-: |"):
            continue
        m = _TABLE_CMD.match(cells[0].strip()) if cells else None
        if not m or m.group(1) not in ctx.command_map:
            continue
        columns = [i for i, h in enumerate(header[1:], 1)
                   if _FLAG_COLUMN.search(h) and i < len(cells)]
        if not columns:
            continue
        command = m.group(1)
        model = ctx.parsers.get(command)
        injected = ctx.injected_for.get(command, frozenset())
        reason = None
        ig = _ROW_IGNORE.search(line) if INLINE_IGNORE in line else None
        if ig:
            reason = _ignore_reason(ig)
            if not reason:
                errors.append(f"{rel}:{number}: `{INLINE_IGNORE}` without a reason — "
                              f"write `<!-- {INLINE_IGNORE}: <why> -->`")
                continue
            ctx.stats["ignored"] += 1
            ctx.ignore_sites.add((rel, number))
        ctx.stats["table_cmd_rows"] += 1
        found: list[Finding] = []
        for i in columns:
            cell = cells[i]
            if ig:
                cell = _ROW_IGNORE.sub("", cell)
            spans = _SPAN.findall(cell)
            if model is None:
                ctx.stats["cmd_no_parser"] += 1
                continue
            if spans:
                for span in spans:
                    tokens = tokenize(span)
                    if tokens is None:
                        ctx.stats["cmd_unparseable"] += 1
                        continue
                    if tokens[:1] == ["da-tools"]:
                        continue
                    found += judge_argv(tokens, command, model, injected,
                                        ctx.stats, rel, number)
                continue
            union = _flag_union(model)
            if model.subparsers:
                ctx.stats["table_flags_by_union"] += 1
            for flag in _FLAG_IN_CELL.findall(cell):
                ctx.stats["scored"] += 1
                if flag in injected:
                    continue
                res = resolve_flag(flag, union)
                if res.verdict == "V1":
                    found.append(Finding(
                        "V1", rel, number, command, flag,
                        f"the `{command}` row lists `{flag}`, which `{command}` "
                        f"does not declare — a reader who copies it gets "
                        f"`unrecognized arguments`, rc=2 (本輪決策 D1)."))
                elif res.verdict == "V2":
                    found.append(Finding(
                        "V2", rel, number, command, flag,
                        f"the `{command}` row lists `{flag}`, which argparse "
                        f"only accepts as an abbreviation of `{res.option}` "
                        f"(#1514). Spell it out."))
        findings += _dedupe(found, reason)
    return findings


def _dedupe(found: list[Finding], reason: str | None) -> list[Finding]:
    if reason is not None:
        found = [f._replace(ignored=reason) for f in found]
    seen: set[tuple[str, str, str]] = set()
    out: list[Finding] = []
    for f in found:
        if (f.verdict, f.command, f.token) not in seen:
            seen.add((f.verdict, f.command, f.token))
            out.append(f)
    return out


# ---------------------------------------------------------------------------
# Carriers B and C: cli-reference option tables and exit-code tables
# ---------------------------------------------------------------------------
class ReferenceFacts(NamedTuple):
    option_rows: int
    exit_codes: int
    sections: set[str]          # commands with a `####` section in this doc
    exit_tables: set[str]       # commands with an exit-code table in this doc
    unmatched_sections: int     # `####` headings that name no command
    # V7 disclosures, as sets so two reference docs do not double-count
    no_option_table: set[str] = set()            # sections V7 reported whole
    suppressed: set[tuple[str, str]] = set()     # (command, hidden option)


def scan_reference(doc: Path, rel: str, parsers: dict[str, ParserModel],
                   injected_for: dict[str, frozenset[str]],
                   exit_codes: dict[str, ExitCodes],
                   stats: dict[str, int], errors: list[str],
                   by_header: dict[tuple[str, ...], int],
                   ignore_sites: set[tuple[str, int]] | None = None,
                   ) -> tuple[list[Finding], ReferenceFacts]:
    findings: list[Finding] = []
    command: str | None = None
    header: tuple[str, ...] | None = None      # the recognised kind, or None
    pending: tuple[str, ...] | None = None     # the last row's cells
    table_header: tuple[str, ...] | None = None  # the row before the separator
    documented: dict[str, set[int]] = {}
    exit_rows: list[tuple[str, set[int], int, str | None]] = []
    exit_table_line: dict[str, int] = {}
    sections: set[str] = set()
    section_line: dict[str, int] = {}
    tabled: dict[str, set[str]] = {}   # command -> flags in its option tables
    unmatched = 0
    option_rows = exit_count = 0
    for number, raw, fence in walk_lines(doc.read_text(encoding="utf-8").splitlines()):
        if fence is not None:
            # Fenced content is not a table and its `# comment` lines are
            # not headings: a shell comment in an example block must not
            # end the command's section.
            continue
        heading = _HEADING.match(raw)
        if heading:
            command = heading.group(1)
            sections.add(command)
            section_line.setdefault(command, number)
            header = pending = table_header = None
            continue
        if _H4.match(raw) or _SECTION_END.match(raw):
            # A `####` that names no command (`#### Rollback 程序`) or a
            # higher-level heading ends the last command's section.
            if _H4.match(raw):
                unmatched += 1
            command = None
            header = pending = table_header = None
            continue
        if not raw.startswith("|"):
            continue
        reason: str | None = None
        m = _ROW_IGNORE.search(raw)
        if m:
            reason = _ignore_reason(m)
            raw = raw[:m.start()].rstrip()
            if not reason:
                errors.append(f"{rel}:{number}: `{INLINE_IGNORE}` without a reason — "
                              f"write `<!-- {INLINE_IGNORE}: <why> -->`")
                continue
            if ignore_sites is not None:
                ignore_sites.add((rel, number))
        cells = _cells(raw)
        key = tuple(c.strip("* ") for c in cells)
        if key in _OPTION_HEADERS or key in _EXIT_HEADERS:
            header = pending = key
            if key in _EXIT_HEADERS and command is not None:
                exit_table_line[command] = number
                documented.setdefault(command, set())
            continue
        if set("".join(cells)) <= set("-: "):
            # A separator after an UNRECOGNISED header ends the previous
            # table's reading; otherwise its rows would be scored under the
            # header of the table above.
            table_header = pending
            header = pending if (pending in _OPTION_HEADERS
                                 or pending in _EXIT_HEADERS) else None
            continue
        pending = key
        if command is None:
            continue
        if header is None:
            if _FLAG_ROW.match(cells[0]) or _CODE_CELL.match(cells[0]):
                errors.append(
                    f"{rel}:{number}: flag/code row under an unrecognised table "
                    f"header {table_header!r} under #### {command} — add that header to "
                    f"check_cli_default_drift's _HEADER_DEFAULT_COL or "
                    f"_HEADER_NO_DEFAULT. Leaving it unmapped removes the table "
                    f"from this check with no red anywhere.")
            continue
        if header in _EXIT_HEADERS:
            if _CODE_CELL.match(cells[0]):
                codes = {int(c) for c in re.findall(r"\d+", cells[0])}
                documented.setdefault(command, set()).update(codes)
                exit_rows.append((command, codes, number, reason))
            continue
        # option table row
        flags = _FLAG_IN_CELL.findall(cells[0])
        tabled.setdefault(command, set()).update(flags)
        model = parsers.get(command)
        if not flags:
            stats["table_rows_positional"] += 1
            continue
        if model is None:
            stats["table_rows_no_parser"] += 1
            continue
        options = _all_options(model)
        injected = injected_for.get(command, frozenset())
        row: list[Finding] = []
        for flag in flags:
            stats["scored"] += 1
            option_rows += 1
            by_header[header] = by_header.get(header, 0) + 1
            if flag in options or flag in _PARSER_GLOBAL or flag in injected:
                continue
            hits = sorted(o for o in options if o.startswith("--") and o.startswith(flag)) \
                if flag.startswith("--") else []
            if len(hits) == 1:
                row.append(Finding(
                    "V2", rel, number, command, flag,
                    f"option table lists `{flag}`, which `{command}` accepts only as "
                    f"an abbreviation of `{hits[0]}` (#1514). Spell it out — and "
                    f"re-read the row's description against `{hits[0]}`'s real "
                    f"meaning (a directory vs a file), which is what the "
                    f"abbreviation was hiding."))
            else:
                row.append(Finding(
                    "V3", rel, number, command, flag,
                    f"option table lists `{flag}` but `{command}` declares no such "
                    f"flag (#1619) — a reader will build on a capability that does "
                    f"not exist. Remove the row or point it at the real flag."))
        if reason is not None:
            stats["ignored"] += 1
            row = [f._replace(ignored=reason) for f in row]
        findings.extend(row)
    # Carrier C: compare documented codes against reachable codes
    for cmd, codes in documented.items():
        ec = exit_codes.get(cmd)
        if ec is None:
            continue
        judged = {c for c in ec.reachable if c != 0}
        if not judged and ec.undecidable:
            continue
        if cmd in parsers:
            judged.add(EXIT_CALLER_ERROR)
        for code in sorted(judged):
            stats["scored"] += 1
            exit_count += 1
            if code in codes:
                continue
            where = ", ".join(f"line {n}" for n in ec.reachable.get(code, [])) \
                or "argparse (rc 2 on any bad argument)"
            findings.append(Finding(
                "V4", rel, exit_table_line.get(cmd, 0), cmd, str(code),
                f"`{cmd}` can exit {code} ({where}) but its exit-code table lists "
                f"only {sorted(codes)} (#1416). Add the row."))
    # Carrier C, reverse (V6): a documented code no exit of the script produces
    for cmd, codes, number, reason in exit_rows:
        ec = exit_codes.get(cmd)
        if ec is None or ec.undecidable:
            continue
        reachable = set(ec.reachable)
        if cmd in parsers:
            reachable.add(EXIT_CALLER_ERROR)
        for code in sorted(codes - {EXIT_OK}):
            stats["scored"] += 1
            if code in reachable:
                continue
            f = Finding(
                "V6", rel, number, cmd, str(code),
                f"`{cmd}`'s exit-code table lists {code} but no exit of the script "
                f"produces it (by AST; argparse's 2 counts as reachable) (#2492). "
                f"Fix the row. If only an uncaught traceback gives it, say so in "
                f"the row and mark it `<!-- {INLINE_IGNORE}: <why> -->`.")
            if reason is not None:
                stats["ignored"] += 1
                f = f._replace(ignored=reason)
            findings.append(f)
    # Carrier B, reverse (V7): a declared option no option-table row names
    no_option_table: set[str] = set()
    suppressed: set[tuple[str, str]] = set()
    for cmd in sorted(sections):
        model = parsers.get(cmd)
        if model is None:
            continue
        required, hidden = _documentable(model)
        suppressed |= {(cmd, o) for o in hidden}
        rows = tabled.get(cmd, set())
        if required and cmd not in tabled:
            no_option_table.add(cmd)
        for flag in sorted(required):
            stats["scored"] += 1
            if flag in rows:
                continue
            findings.append(Finding(
                "V7", rel, section_line[cmd], cmd, flag,
                f"`{cmd}` declares `{flag}` but no option-table row of its section "
                f"names it (#3110) — prose and examples do not count. Add the row "
                f"(a short alias goes in the same cell: `-o, --output <FILE>`)."
                + ("" if cmd in tabled else " This section has no option table.")))
    return findings, ReferenceFacts(option_rows, exit_count, sections,
                                    set(documented), unmatched,
                                    no_option_table, suppressed)


def _documentable(model: ParserModel) -> tuple[frozenset[str], frozenset[str]]:
    """(option strings V7 requires a row for, hidden ones it does not), over
    the parser and all its sub-parsers. ``-h``/``--help`` is in neither.

    Hidden is per action: a string ``help=SUPPRESS`` in one sub-parser but
    public in another is required, so the union of hidden strings is never
    subtracted from the required set — only what no action makes public is
    reported as hidden."""
    required = set(model.options) - model.hidden - _PARSER_GLOBAL
    hidden = set(model.hidden) - _PARSER_GLOBAL
    for sub in (model.subparsers or {}).values():
        r, h = _documentable(sub)
        required |= r
        hidden |= h
    return frozenset(required), frozenset(hidden - required)


def _all_options(model: ParserModel) -> frozenset[str]:
    out = set(model.options)
    for sub in (model.subparsers or {}).values():
        out |= _all_options(sub)
    return frozenset(out)


# ---------------------------------------------------------------------------
# Baseline ledger
# ---------------------------------------------------------------------------
class BaselineEntry(NamedTuple):
    file: str
    command: str
    verdict: str
    token: str
    count: int
    ticket: str

    def key(self) -> tuple[str, str, str, str]:
        return (self.file, self.command, self.verdict, self.token)


_ENTRY_KEYS = {"file", "command", "verdict", "token", "count", "ticket"}


def load_baseline(path: Path = BASELINE_PATH) -> tuple[list[BaselineEntry], list[str]]:
    """Ledger entries plus FATAL errors about the ledger's own shape."""
    import yaml
    from _lib_yaml_strict import strict_safe_load  # noqa: E402,PLC0415  (#4111: duplicate keys refused)
    errors: list[str] = []
    if not path.is_file():
        return [], [f"baseline ledger {_rel(path, REPO_ROOT)} "
                    f"is missing — this check runs against an empty ledger only "
                    f"if you create the file with `entries: []`"]
    try:
        data = strict_safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        return [], [f"baseline ledger is not valid YAML: {exc}"]
    rows = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return [], ["baseline ledger must be a mapping with an `entries` list"]
    entries: list[BaselineEntry] = []
    seen: set[tuple[str, str, str, str]] = set()
    for idx, row in enumerate(rows, 1):
        if not isinstance(row, dict) or set(row) != _ENTRY_KEYS:
            errors.append(f"baseline entry {idx}: must have exactly the keys "
                          f"{'/'.join(sorted(_ENTRY_KEYS))}, got {row!r}")
            continue
        count = row["count"]
        if not isinstance(count, int) or isinstance(count, bool) or count < 1:
            errors.append(f"baseline entry {idx}: count must be a positive integer, "
                          f"got {count!r}")
            count = 1
        entry = BaselineEntry(str(row["file"]), str(row["command"]),
                              str(row["verdict"]), str(row["token"]), count,
                              str(row["ticket"]))
        if entry.verdict not in VERDICTS:
            errors.append(f"baseline entry {idx}: verdict {entry.verdict!r} is not "
                          f"one of {VERDICTS}")
        if not _TICKET_RE.match(entry.ticket):
            errors.append(f"baseline entry {idx} ({entry.file} {entry.command} "
                          f"{entry.verdict} {entry.token}): ticket {entry.ticket!r} "
                          f"must be `#<number>` — a real content issue, not a "
                          f"placeholder")
        if entry.key() in seen:
            errors.append(f"baseline entry {idx}: duplicate of an earlier entry "
                          f"{entry.key()}")
        seen.add(entry.key())
        entries.append(entry)
    return entries, errors


def apply_baseline(findings: list[Finding], entries: list[BaselineEntry]
                   ) -> tuple[list[Finding], list[Finding], list[str]]:
    """(open findings, suppressed findings, hard errors).

    Set equality, not containment: an entry suppresses exactly ``count``
    findings with its key (the first ``count`` by line). Fewer live findings
    than ``count`` is stale (content was fixed — lower or delete the row);
    more is new debt (the surplus stays red). An entry whose key is also
    inline-ignored is a double exemption (pick one).
    """
    by_key: dict[tuple[str, str, str, str], list[Finding]] = {}
    ignored_by_key: dict[tuple[str, str, str, str], int] = {}
    for f in findings:
        if f.ignored is not None:
            ignored_by_key[f.key()] = ignored_by_key.get(f.key(), 0) + 1
        else:
            by_key.setdefault(f.key(), []).append(f)
    errors: list[str] = []
    suppressed: list[Finding] = []
    surplus: dict[int, str] = {}
    for e in entries:
        hits = sorted(by_key.get(e.key(), []), key=lambda f: f.line)
        ignored = ignored_by_key.get(e.key(), 0)
        if len(hits) < e.count and ignored:
            # per FINDING, not per key: one site in the ledger and another
            # under an inline ignore is one exemption each and is fine; the
            # ledger claiming MORE than the un-ignored findings while some
            # are ignored means one finding is exempted twice.
            errors.append(f"baseline entry {e.key()} ({e.ticket}): count {e.count} "
                          f"but only {len(hits)} un-ignored finding(s) remain and "
                          f"{ignored} carry an inline `{INLINE_IGNORE}` — one "
                          f"exemption per finding; drop one")
        elif len(hits) < e.count:
            errors.append(f"stale baseline entry {e.key()} ({e.ticket}): count is "
                          f"{e.count} but only {len(hits)} such finding(s) remain — "
                          f"lower the count (delete the row at 0) so the ledger only "
                          f"holds live debt")
        suppressed.extend(hits[:e.count])
        lines = ", ".join(str(f.line) for f in hits)
        for n, f in enumerate(hits[e.count:], e.count + 1):
            # The surplus is reported on the later sites, but the message
            # names every site with this key: the NEW one may be the earlier
            # line, and the author must pick it out, not guess.
            surplus[id(f)] = (f"{f.message} [{n} of {len(hits)} with this key in "
                              f"this file (lines {lines}); the ledger row ({e.ticket}) "
                              f"covers {e.count} of them — the rest are new]")
    done = {id(f) for f in suppressed}
    open_findings = [f._replace(message=surplus.get(id(f), f.message))
                     for f in findings if f.ignored is None and id(f) not in done]
    return open_findings, suppressed, errors


_PLAIN_SCALAR = re.compile(r"[A-Za-z_][A-Za-z0-9_./-]*")


def _scalar(s: str) -> str:
    """A path or command name as a YAML plain scalar; anything else JSON-quoted."""
    return s if _PLAIN_SCALAR.fullmatch(s) else json.dumps(s)


def write_baseline(findings: list[Finding], existing: list[BaselineEntry],
                   path: Path = BASELINE_PATH) -> int:
    """Regenerate the ledger from *findings*, keeping known tickets."""
    tickets = {e.key(): e.ticket for e in existing}
    counts: dict[tuple[str, str, str, str], int] = {}
    for f in findings:
        if f.ignored is None:
            counts[f.key()] = counts.get(f.key(), 0) + 1
    lines = [
        "# cli-contract-baseline.yaml — 既有內容票在 check_cli_contract 下的紅（#1379）。",
        "# 每列一個 (file, command, verdict, token)，count = 該鍵在該檔的 finding 數；",
        "# 比對是集合相等：少於 count 是 stale 硬錯、多出來的是新紅。",
        "# 修好一處就降 count（歸零就刪列）。ticket 必須是 #NNNN。",
        "# 產生：python3 scripts/tools/lint/check_cli_contract.py --write-baseline",
        "entries:",
    ]
    q = json.dumps      # a JSON string is a YAML double-quoted scalar, escapes included
    for key in sorted(counts):
        file, command, verdict, token = key
        lines.append(f'  - {{file: {_scalar(file)}, command: {_scalar(command)}, '
                     f'verdict: {verdict}, token: {q(token)}, count: {counts[key]}, '
                     f'ticket: {q(tickets.get(key, "#TODO"))}}}')
    if not counts:
        lines[-1] = "entries: []"
    text = "\n".join(lines) + "\n"
    # #3981 (review): an unchanged ledger is not rewritten — only a file that
    # is replaced must pass the entry's checks (it refuses this process's
    # stdin, harmless to leave alone). is_file() is False for a FIFO.
    if not (path.is_file() and path.read_bytes() == text.encode("utf-8")):  # bytes: a CRLF copy is rewritten
        write_repo_artifact(path, text)  # the artifact entry
    return len(counts)


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def doc_files(repo_root: Path = REPO_ROOT) -> tuple[list[Path], list[str]]:
    """Scanned docs and the landing pages that are missing.

    Symlinks are skipped: `docs/CHANGELOG.md` points at the root CHANGELOG,
    whose historical entries legitimately quote flags that have since been
    renamed.
    """
    docs = [f for f in sorted((repo_root / "docs").rglob("*.md"))
            if "/internal/" not in f.as_posix() and "/archive/" not in f.as_posix()
            and not f.is_symlink()]
    missing = [rel for rel in EXTRA_DOC_FILES if not (repo_root / rel).is_file()]
    present = [repo_root / rel for rel in EXTRA_DOC_FILES if (repo_root / rel).is_file()]
    return docs + present, missing


def _unscanned_carriers(repo_root: Path = REPO_ROOT,
                        scanned: frozenset[Path] = frozenset()) -> int:
    """Files outside this check's scan set that mention the da-tools binary."""
    n = 0
    for pattern in ("tools/portal/src/**/*.js", "tools/portal/src/**/*.jsx",
                    "scripts/**/*.sh", "try-local/**/*.sh"):
        for f in repo_root.glob(pattern):
            if f.resolve() in scanned:
                continue
            try:
                if "da-tools" in f.read_text(encoding="utf-8", errors="ignore"):
                    n += 1
            except OSError:
                continue
    return n


_STAT_KEYS = (
    "scored", "cmd_segments", "inline_spans", "cmd_manifest_argvs", "cmd_sh_c_strings",
    "cmd_no_parser", "cmd_script_unresolved", "cmd_script_not_run",
    "cmd_script_no_parser", "cmd_substitutions", "cmd_entrypoint_override",
    "cmd_run_without_image", "cmd_bare_not_command", "cmd_outside_command_position",
    "cmd_positionals",
    "cmd_placeholder_flags", "cmd_placeholder_subcommands", "cmd_skipped_values",
    "cmd_unparseable", "table_rows_positional", "table_rows_no_parser",
    "reference_sections_unmatched", "exit_tables_no_script",
    "exit_undecidable_scripts", "commands_without_exit_table", "ignored",
    "unscanned_carrier_files", "portal_commands",
    "cmd_synopsis", "cmd_injected_assumed", "cmd_parse_placeholder_value",
    "cmd_parse_crashed", "cmd_parse_ok", "table_cmd_rows", "table_flags_by_union",
    "v7_sections_without_option_table", "v7_suppressed_options",
    "v7_sections_without_parser")


class PortalCommand(NamedTuple):
    key: str        # the COMMANDS key (the subcommand the page offers)
    kind: str       # "bare" / "docker" (built by buildCommand) or "preview"
    line: int       # 1-based line of the key (or of the preview) in commands.js
    cmd: str        # the command line exactly as the page shows it


_PORTAL_DRIVER = """globalThis.window = {};
const { COMMANDS } = await import(%(commands)s);
const { buildCommand, initCommandState } = await import(%(engine)s);
const out = [];
for (const [key, c] of Object.entries(COMMANDS)) {
  // Every arg and flag filled, every checkbox ticked: the widest command the
  // page can produce for this key, so every flag it offers is judged.
  const s = initCommandState(key);
  for (const a of c.args) s.args[a.name] = 'ARG';
  for (const f of c.flags) s.flags[f.name] = f.type === 'checkbox' ? true : 'VALUE';
  for (const isDocker of [false, true]) {
    out.push({ key, kind: isDocker ? 'docker' : 'bare', cmd: buildCommand({
      isDocker, network: { network: '--network=host', prometheus: 'http://p:9090' },
      selectedCommand: key, command: c, args: s.args, flags: s.flags }) });
  }
  const first = (c.preview || '').split('\\n')[0];
  if (first) out.push({ key, kind: 'preview', cmd: first });
}
process.stdout.write(JSON.stringify(out));
"""


def portal_commands(src_dir: Path = PORTAL_PLAYGROUND_DIR,
                    node: str | None = None) -> tuple[list[PortalCommand], str | None]:
    """Evaluate the CLI Playground catalog; return (commands, why-unavailable).

    ``why-unavailable`` is set (and the list empty) only when node is not on
    PATH; the caller treats that as fatal (#3611: no engine is no verdict,
    with or without --ci). Anything else that stops the evaluation raises: a
    page this check could not read is not a page with nothing wrong in it.
    """
    located = (_lib_engine.Located("node", "binary", path=node) if node
               else _lib_engine.locate("node"))
    if isinstance(located, _lib_engine.NoVerdict):
        return [], located.reason
    source = (src_dir / "commands.js").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        mods = {}
        for name in PORTAL_PLAYGROUND_FILES:
            text = (src_dir / name).read_text(encoding="utf-8")
            # Blank the frontmatter out line-for-line so nothing shifts.
            text = _JS_FRONTMATTER.sub(lambda m: "\n" * m.group(0).count("\n"), text, count=1)
            text = text.replace("'./commands.js'", "'./commands.mjs'")
            mod = Path(tmp) / name.replace(".js", ".mjs")
            mod.write_text(text, encoding="utf-8", newline="\n")
            mods[name] = json.dumps(mod.as_uri())
        driver = _PORTAL_DRIVER % {"commands": mods["commands.js"],
                                   "engine": mods["engine.js"]}
        result = _lib_engine.run(located, "cli-playground",
                                 ["--input-type=module", "-e", driver], timeout=60)
    if isinstance(result, _lib_engine.NoVerdict):
        raise RuntimeError(f"node could not evaluate the CLI Playground catalog: "
                           f"{result.message()[:500]}")
    rows = result.data
    lines = source.splitlines()

    def _line(pattern: str) -> int:
        return next((i for i, ln in enumerate(lines, 1) if pattern in ln), 0)

    out: list[PortalCommand] = []
    for r in rows:
        key_line = _line(f"'{r['key']}': {{")
        line = key_line
        if r["kind"] == "preview":
            # The preview opens with a backtick on the key's `preview:` line.
            line = next((i for i, ln in enumerate(lines[key_line:], key_line + 1)
                         if ln.lstrip().startswith("preview:")), key_line)
        out.append(PortalCommand(r["key"], r["kind"], line, r["cmd"]))
    return out, None


def scan_portal(portal: list[PortalCommand], rel: str, ctx: "_Ctx") -> list[Finding]:
    """Judge each playground command line like a fenced one.

    The bare and docker forms of one key carry the same flags, so a defect in
    the catalog would be reported twice for one line; keep it once.
    """
    seen: set[tuple[int, str, str, str]] = set()
    findings: list[Finding] = []
    for pc in portal:
        tokens = tokenize(_PROMPT.sub("", pc.cmd))
        if tokens is None:
            ctx.stats["cmd_unparseable"] += 1
            continue
        for f in judge_tokens(tokens, rel, pc.line, ctx, "portal_commands"):
            k = (f.line, f.command, f.verdict, f.token)
            if k not in seen:
                seen.add(k)
                findings.append(f)
    return findings


def _new_stats() -> dict[str, int]:
    return {k: 0 for k in _STAT_KEYS}


class ScanResult(NamedTuple):
    findings: list[Finding]          # ignored ones carry their reason
    stats: dict[str, int]
    errors: list[str]                # content-side: rc 1 under --ci
    fatal: list[str]                 # the gate could not do its job: rc 2
    by_header: dict[tuple[str, ...], int]
    per_doc: dict[str, dict[str, int]]


def scan(parsers: dict[str, ParserModel] | None = None,
         command_map: dict[str, str] | None = None,
         docs: list[Path] | None = None,
         reference_docs: tuple[Path, ...] = CLI_REFERENCE_DOCS,
         injected: set[str] | None = None,
         exit_codes: dict[str, ExitCodes] | None = None,
         repo_root: Path = REPO_ROOT,
         portal: list[PortalCommand] | None = None,
         ) -> ScanResult:
    errors: list[str] = []
    fatal: list[str] = []
    stats = _new_stats()
    if command_map is None:
        command_map = parse_command_map()
    if parsers is None:
        parsers, unscoreable, blind, faults = introspect_parsers()
        fatal += [f"could not load {b} — this check saw NOTHING for that command"
                  for b in blind] + list(faults)
    elif not command_map:
        fatal.append("COMMAND_MAP parsed to zero commands — nothing to check "
                     "against, so a clean result here means nothing")
    if injected is None:
        injected = prometheus_commands(parsers)
    injected_for = {c: frozenset({"--prometheus"}) for c in injected}
    if exit_codes is None:
        exit_codes = {}
        for command, script in command_map.items():
            path = _resolve(script)
            if path is not None:
                exit_codes[command] = reachable_exit_codes(
                    path.read_text(encoding="utf-8"))
    if docs is None:
        docs, missing = doc_files(repo_root)
        fatal += [f"{rel}: listed in EXTRA_DOC_FILES but not found — point the "
                  f"tuple at the file's current path; deleting the entry stops "
                  f"the page being scanned at all" for rel in missing]
    # A copy: scripts outside COMMAND_MAP are added to it as they are met
    # (#4466), and the caller's dict is not this scan's scratch space.
    parsers = dict(parsers)
    ctx = _Ctx(command_map, parsers, injected_for, stats, set(), repo_root, {}, {})
    findings: list[Finding] = []
    for doc in docs:
        findings += scan_commands(doc, _rel(doc, repo_root), ctx, errors)
        findings += scan_command_tables(doc, _rel(doc, repo_root), ctx, errors)
    portal_dir = repo_root / PORTAL_PLAYGROUND_DIR.relative_to(REPO_ROOT)
    scanned_js: frozenset[Path] = frozenset()
    if portal is None:
        if portal_dir.is_dir():
            try:
                portal, unavailable = portal_commands(portal_dir)
            except (RuntimeError, OSError, ValueError,
                    subprocess.TimeoutExpired) as exc:
                portal, unavailable = [], None
                fatal.append(f"the CLI Playground carrier failed — this check saw "
                             f"NONE of its commands: {exc}")
            if unavailable is not None:
                fatal.append(f"the CLI Playground carrier cannot run — this "
                             f"check saw NONE of its commands: {unavailable}")
        else:
            portal = []
            fatal.append(f"{_rel(portal_dir, repo_root)} not found — the CLI "
                         f"Playground carrier has nothing to read; point "
                         f"PORTAL_PLAYGROUND_DIR at its current path")
    if portal:
        findings += scan_portal(portal, _rel(portal_dir / "commands.js", repo_root), ctx)
        scanned_js = frozenset((portal_dir / n).resolve() for n in PORTAL_PLAYGROUND_FILES)
    # After every carrier that can meet a script (docs AND the Playground):
    # a crash first met in the Playground is as fatal as one met in a doc.
    fatal += [f"could not judge {script} ({crash}) — a documented `python3 "
              f"{script}` invocation; this check did not finish checking its flags"
              for script, crash in sorted((ctx.script_crashes or {}).items())]
    by_header: dict[tuple[str, ...], int] = {}
    per_doc: dict[str, dict[str, int]] = {}
    no_table: set[str] = set()
    no_script: set[str] = set()
    v7_no_option_table: set[str] = set()
    v7_suppressed: set[tuple[str, str]] = set()
    v7_no_parser: set[str] = set()
    for doc in reference_docs:
        rel = _rel(doc, repo_root)
        found, facts = scan_reference(doc, rel, parsers, injected_for, exit_codes,
                                      stats, errors, by_header, ctx.ignore_sites)
        findings += found
        per_doc[rel] = {"option_rows": facts.option_rows, "exit_codes": facts.exit_codes}
        stats["reference_sections_unmatched"] += facts.unmatched_sections
        no_table |= {c for c in facts.sections
                     if c in parsers and c not in facts.exit_tables}
        no_script |= {c for c in facts.exit_tables if c not in exit_codes}
        v7_no_option_table |= facts.no_option_table
        v7_suppressed |= facts.suppressed
        v7_no_parser |= {c for c in facts.sections
                         if c in command_map and c not in parsers}
        for carrier, label in (("option_rows", "option-table flags"),
                               ("exit_codes", "exit codes")):
            if not per_doc[rel][carrier]:
                fatal.append(f"{rel} contributed 0 judged {label} — this check "
                             f"read the file and compared nothing in it")
    # A marker that exempts nothing is the same stale debt as a ledger row
    # whose count is too high: the site was fixed and the exemption stayed.
    exempted = {(f.file, f.line) for f in findings if f.ignored is not None}
    errors += [f"{rel}:{number}: stale `{INLINE_IGNORE}` — no finding on this line "
               f"to exempt; remove the marker"
               for rel, number in sorted(ctx.ignore_sites - exempted)]
    # Disclosure counts are SETS of commands, computed once: a script seen in
    # both reference docs is one script.
    stats["commands_without_exit_table"] = len(no_table)
    stats["exit_tables_no_script"] = len(no_script)
    stats["v7_sections_without_option_table"] = len(v7_no_option_table)
    stats["v7_suppressed_options"] = len(v7_suppressed)
    stats["v7_sections_without_parser"] = len(v7_no_parser)
    stats["exit_undecidable_scripts"] = len(
        {c for c, ec in exit_codes.items() if ec.undecidable})
    if not stats["scored"]:
        fatal.append("0 judged tokens — every command, flag and exit code was "
                     "skipped, so this check compared nothing")
    stats["unscanned_carrier_files"] = _unscanned_carriers(repo_root, scanned_js)
    return ScanResult(findings, stats, errors, fatal, by_header, per_doc)


def _rel(doc: Path, repo_root: Path) -> str:
    try:
        return doc.relative_to(repo_root).as_posix()
    except ValueError:
        return doc.as_posix()


def _not_scored_lines(stats: dict[str, int]) -> list[str]:
    s = stats
    return [
        f"scanned: {s['cmd_segments']} fenced command segments, {s['inline_spans']} "
        f"inline code spans, {s['cmd_substitutions']} `$(…)` bodies (judged "
        f"as commands of their own), {s['table_cmd_rows']} command-table rows, {s['cmd_manifest_argvs']} manifest args lists, "
        f"{s['cmd_sh_c_strings']} `sh -c` strings, {s['portal_commands']} CLI "
        f"Playground command lines, {s['v7_sections_without_option_table']} "
        f"reference sections with options but no option table (V7 reports "
        f"each of their options)",
        f"NOT scored: {s['cmd_no_parser']} commands under a subcommand with no "
        f"argparse parser (guard/parser — their subcommands are "
        f"check_doc_datools_cmds' job), {s['cmd_script_unresolved']} `python3 "
        f"scripts/…` invocations outside COMMAND_MAP whose path does not "
        f"resolve in the checkout, {s['cmd_script_not_run']} whose script "
        f"builds no ArgumentParser (not run), {s['cmd_script_no_parser']} "
        f"whose script never reached parse_args (the rest are judged against "
        f"their own parser), "
        f"{s['cmd_outside_command_position']} `da-tools <subcommand>` invocations "
        f"(or `sh -c \"da-tools …\"` strings) outside command position — after a "
        f"wrapper this check does not model (`docker exec <ctr>`, `timeout N`, "
        f"`xargs -n N`), inside a box diagram, or in a checklist item, "
        f"{s['cmd_bare_not_command']} `da-tools` words neither in command position "
        f"nor followed by a subcommand (image, release or container names), "
        f"{s['cmd_run_without_image']} `docker/kubectl run` "
        f"segments whose image could not be recognised (`$IMAGE`, `--image=`), "
        f"{s['cmd_entrypoint_override']} entrypoint overrides (`docker run "
        f"--entrypoint`, k8s `command:` / compose `entrypoint:` under a da-tools "
        f"image), "
        f"{s['cmd_positionals']} positional tokens, {s['cmd_placeholder_flags']} "
        f"placeholder flags, {s['cmd_placeholder_subcommands']} placeholder "
        f"subcommands, {s['cmd_skipped_values']} words skipped as the value of an "
        f"undeclared flag, {s['cmd_unparseable']} unparseable lines/spans, "
        f"{s['table_rows_positional']} option-table rows without a flag, "
        f"{s['table_rows_no_parser']} option-table rows under a no-parser "
        f"subcommand, {s['reference_sections_unmatched']} `####` headings naming no "
        f"command, {s['exit_tables_no_script']} exit-code tables with no script, "
        f"{s['exit_undecidable_scripts']} scripts with an opaque exit expression "
        f"(V4 judged only on what resolved; V6 not judged), {s['commands_without_exit_table']} "
        f"commands with a parser and a reference section but no exit-code table, "
        f"{s['ignored']} lines/rows under `{INLINE_IGNORE}`, "
        f"{s['v7_suppressed_options']} `help=SUPPRESS` options V7 does not require "
        f"a row for, {s['v7_sections_without_parser']} sections of a command with "
        f"no argparse parser (guard/parser — V7 cannot list their "
        f"options), "
        f"{s['unscanned_carrier_files']} non-markdown files mentioning da-tools "
        f"(portal JS/JSX, shell scripts) outside this scan set",
        f"NOT scored per action: {s['table_flags_by_union']} command-table flag "
        f"lists of a tool with sub-commands, judged against the union of every "
        f"action's flags (a flag that exists on a different action passes)",
        f"NOT parse-checked (V5): inline code spans, command-table cells and "
        f"CLI Playground lines, "
        f"{s['cmd_synopsis']} synopsis lines (`[options]`, `...`), "
        f"{s['cmd_parse_placeholder_value']} lines whose parse error is about a "
        f"value while a placeholder is on the line (or a stray word beside a "
        f"`$(…)` the tokenizer splits), {s['cmd_parse_crashed']} "
        f"lines whose parse crashed; {s['cmd_injected_assumed']} lines pass only "
        f"because entrypoint.py appends `--prometheus` — which it does only when "
        f"$PROMETHEUS_URL is set (the image default is empty: rc=2 as written)",
        "⚠️ NOT scored is a disclosure, not coverage: this check cannot see those.",
    ]


@exit_on_output_write_error
def main() -> "int | Report":
    ap = _lib_exitcodes.ToolArgumentParser(
        description="documented da-tools invocations vs the live argparse contract (#1379)")
    ap.add_argument("--ci", action="store_true", help="Exit non-zero on findings")
    ap.add_argument("--json", action="store_true", help="One JSON document on stdout")
    ap.add_argument("--write-baseline", action="store_true",
                    help="Regenerate docs/internal/cli-contract-baseline.yaml from "
                         "the current findings (new rows get ticket #TODO)")
    args = ap.parse_args()

    for doc in CLI_REFERENCE_DOCS:
        if not doc.is_file():
            print(f"ERROR: missing {doc}", file=sys.stderr)
            return EXIT_CALLER_ERROR

    result = scan()
    findings, stats = result.findings, result.stats
    # The module global, read at call time (a test points it elsewhere).
    entries, ledger_errors = load_baseline(BASELINE_PATH)
    if args.write_baseline:
        if result.fatal:
            # A ledger regenerated on a machine where a parser did not load
            # would silently drop every row of that command.
            for e in result.fatal:
                print(f"[FATAL] {e}", file=sys.stderr)
            print("refusing to write the baseline: the scan did not complete",
                  file=sys.stderr)
            return EXIT_CALLER_ERROR
        n = write_baseline(findings, entries, BASELINE_PATH)
        print(f"wrote {n} entries to {_rel(BASELINE_PATH, REPO_ROOT)} "
              f"(fill every `#TODO` ticket; the check rejects placeholders)")
        return EXIT_OK
    fatal = result.fatal + ledger_errors
    open_findings, suppressed, baseline_errors = apply_baseline(findings, entries)
    errors = result.errors + baseline_errors
    ignored = [f for f in findings if f.ignored is not None]

    if fatal:
        # The apparatus did not run to completion: a caller/setup error, never
        # to be confused with "checked and found N things".
        status = EXIT_CALLER_ERROR
    elif errors or open_findings:
        status = EXIT_VIOLATION if args.ci else EXIT_OK
    else:
        status = EXIT_OK
    if args.json:
        # #3617: under `fatal` the apparatus did not finish — the findings it
        # got to are the partial answer, `fatal` names what did not run.
        return Report({"findings": [f._asdict() for f in open_findings],
                       "suppressed": len(suppressed), "ignored": len(ignored),
                       "stats": stats, "errors": errors, "fatal": fatal},
                      status, unanswered=[str(e) for e in fatal] or None,  # #3216
                      # the parts: each fatal step, plus the scan that ran
                      of=len(fatal) + 1)
    else:
        for e in fatal:
            print(f"[FATAL] {e}", file=sys.stderr)
        for e in errors:
            print(f"[ERROR] {e}", file=sys.stderr)
        for f in open_findings:
            print(f"[{f.verdict}] {f.file}:{f.line}  {f.command} {f.token}")
            print(f"       {f.message}")
        print()
        print(f"judged {stats['scored']} tokens; {len(open_findings)} open finding(s), "
              f"{len(suppressed)} suppressed by the baseline ledger, "
              f"{len(ignored)} inline-ignored")
        for line in _not_scored_lines(stats):
            print(line)
        if not open_findings and not errors and not fatal:
            print("✅ every documented da-tools invocation matches the CLI contract")
    return status


if __name__ == "__main__":
    _lib_exitcodes.run(main)  # #3216: run() encodes the --json document
