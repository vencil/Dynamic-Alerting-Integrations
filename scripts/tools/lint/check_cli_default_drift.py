#!/usr/bin/env python3
"""check_cli_default_drift.py — cli-reference 的「預設值」欄 vs argparse 的實際 default。

#1556 的第二個實例：`validate --tolerance` 文件寫預設 `5`、程式是 `0.001`，而
比較式是 `abs(old-new) <= tolerance * max(...)` ⇒ 照文件填 `5` 等於 500% 容差，
每一對都判 match，再配上 `--auto-detect-convergence` 就寫出一份宣稱 ready 的
`cutover-readiness.json`。旗標存在、argparse 收得下、rc=0——旗標存在性的檢查看
不到這一類，所以需要這一支。

⛔ 為什麼是「比對」而不是「生成」（實測，不是偏好）
--------------------------------------------------------------------
生成式（把表格欄位從 argparse 產出）是這類問題的業界標準解，而**這個 repo 目前
不符合它的前提**：這兩欄承載了 argparse 裡沒有的資訊。對 f3026d5f 量過：

    第 1 欄（旗標＋metavar）  435 列：96 列生成會變好、162 列打平、
                              176 列會變差（`<SEC>`→`DURATION`、`<LIST>`→`TENANTS`、
                              `<PATH>`→`CONFIG_DIR`——單位與格式在生成後消失）
    第 3 欄（預設值）        392 列：174 列打平、157 列會變差
                              （`（自動）`／`stdout`／`（全部）` → `-`）

也就是天真的生成會為了修約 61 格而弄壞 333 格。要走生成式必須先讓 argparse 握有
那些資訊（`metavar=` 遷移約 88 處，且會改變出貨的 `--help`）——那是一個獨立決策，
不是這支工具的前提。

⚠️ 這支工具**只評分兩側都是同型字面值的列**，其餘一律不評分並計數揭露。不評分的
那些不是「檢查過沒問題」，是「這個機制看不到」。
"""
from __future__ import annotations

import argparse
import io
import os
import re
import runpy
import shlex
import sys
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, Iterator, NamedTuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # repo subdir layout
import _lib_exitcodes  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION, Report  # noqa: E402
from _lint_helpers import parse_command_map  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
DOCS = (REPO_ROOT / "docs" / "cli-reference.md",
        REPO_ROOT / "docs" / "cli-reference.en.md")
_SEARCH_DIRS = ("scripts/tools/ops", "scripts/tools/dx", "scripts/tools")

# ⛔ Defaults that read the environment. Introspecting with these set makes the
# captured default a property of the machine, not of the CLI — measured: with
# PROMETHEUS_URL exported, 14 flags across 12 subcommands change their default,
# and this check would go red with no doc change at all. The scrub is the
# difference between a gate and a coin flip.
_SCRUBBED_ENV = ("PROMETHEUS_URL", "TENANT_API_URL",
                 "DA_AUTH_TOKEN_FILE", "DA_LANG", "LC_ALL", "LANG", "LANGUAGE")

# Header shapes that carry a default column, mapped to that column's index.
# ⛔ PINNED, and an unrecognised header is an ERROR rather than a skip: the
# columns are not in a fixed order (`| Flag | 預設 | 說明 |` puts the default in
# the middle), so positional parsing silently reads the wrong cell, and a
# renamed header would silently remove the table from the scan surface.
_HEADER_DEFAULT_COL: dict[tuple[str, ...], int] = {
    ("選項", "說明", "預設值"): 2,
    ("參數", "說明", "預設值"): 2,
    ("參數", "說明", "預設"): 2,
    ("參數", "用途", "預設"): 2,
    ("Flag", "預設", "說明"): 1,
    ("Flag", "Default", "說明"): 1,
    ("Option", "Description", "Default"): 2,
    ("Parameter", "Description", "Default"): 2,
    ("Argument", "Description", "Default"): 2,
    ("Parameter", "Purpose", "Default"): 2,
    ("Flag", "Default", "Description"): 1,
}
# Header shapes that legitimately carry NO default column.
_HEADER_NO_DEFAULT: set[tuple[str, ...]] = {
    ("參數", "說明"), ("參數", "說明", "可選值"), ("參數", "說明", "範例"),
    ("Parameter", "Description"), ("Parameter", "Description", "Values"),
    ("Parameter", "Description", "Example"),
    # Two-column parameter tables; check_cli_contract reads flags through this
    # pin and treats an unpinned header as a hard error (#1379).
    ("參數", "用途"), ("Parameter", "Purpose"),
    ("代碼", "說明"), ("Code", "Description"), ("Code", "意義"),
    ("Code", "含義"), ("Code", "Meaning"),
    ("Exit Code", "含義", "CI 行為"),
}

_HEADING = re.compile(r"^####\s+(\S+)")
_FLAG_CELL = re.compile(r"^`?(--?[A-Za-z][\w-]*)")
_NUMBER = re.compile(r"^-?\d+(?:\.\d+)?$")
# ⛔ ASCII, not `\w`. Python's `\w` is Unicode-aware, so `全部` / `無` /
# `內建預設` / `文字模式` all matched and were treated as string LITERALS to
# compare against argparse. They are prose. Measured before this narrowing: a
# cell reading `全部` against `default="all"` produced a finding — a false red
# one edit away, and the parametrised prose test happened to use the
# full-width-parenthesised form `（全部）`, which never matched, so the suite
# could not see it. Real defaults in this repo are ASCII identifiers, numbers,
# paths, URLs or durations.
_PLAIN = re.compile(r"^[A-Za-z0-9_./:@=-]+$")


class Finding(NamedTuple):
    doc: str
    line: int
    command: str
    flag: str
    documented: str
    actual: str


# ---------------------------------------------------------------------------
# The capture's sandbox (#4570)
# ---------------------------------------------------------------------------
# Capturing a parser RUNS the script's module-level code, and a `type=`
# callable runs while the captured parser parses. Neither is the tool's job
# here, and either may write files, start processes or open connections. An
# audit hook (PEP 578) refuses those while a capture or a parse is under way;
# outside one it does nothing. It is installed once and never removed —
# audit hooks cannot be — so it is gated, not uninstalled.
class SandboxRefusal(PermissionError):
    """An effect the capture refuses. A ``PermissionError``: a script that
    already copes with a read-only world (``except OSError``) carries on,
    with the effect not made; one that does not, fails the capture — a crash,
    reported, never a verdict."""


# Events that change something outside the process, or start another one.
_REFUSED_EVENTS = frozenset({
    "os.remove", "os.rename", "os.mkdir", "os.rmdir", "os.chmod", "os.chown",
    "os.chflags", "os.lchflags", "os.truncate", "os.symlink", "os.link",
    "os.utime", "os.kill", "os.killpg",
    "shutil.rmtree", "shutil.chown", "shutil.copyfile", "shutil.copymode",
    "shutil.copystat", "shutil.copytree", "shutil.move", "shutil.make_archive",
    "shutil.unpack_archive",
    "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn",
    "os.fork", "os.forkpty", "os.startfile", "pty.spawn",
    "socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg",
    "socket.getaddrinfo", "urllib.Request", "http.client.connect",
    "ftplib.connect", "smtplib.connect", "webbrowser.open",
    "sqlite3.connect",
})
# Of those, the ones that name the paths they change (argument positions):
# allowed when every such path lies below the writable root, as a write is.
_PATH_EVENTS = {
    "os.remove": (0,), "os.rmdir": (0,), "os.mkdir": (0,), "os.chmod": (0,),
    "os.chown": (0,), "os.truncate": (0,), "os.utime": (0,),
    "os.rename": (0, 1), "os.symlink": (1,), "os.link": (1,),
    "shutil.rmtree": (0,), "shutil.copyfile": (1,), "shutil.copytree": (1,),
    "shutil.move": (0, 1), "shutil.copymode": (1,), "shutil.copystat": (1,),
}
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
# The one process a capture may start: `git [-C <dir>] rev-parse …`, which
# reads and never writes. `_lib_compat.require_git_project_root` runs it at
# module level to make sure git answers for THIS tree (#2852) — before any
# parser exists, so refusing it would refuse the tool.
_GIT_READ_ONLY = frozenset({"rev-parse"})
# None: no capture under way. "": under way, nothing writable. A path: under
# way, files below that directory writable (the parse's scratch cwd).
_sandbox_root: str | None = None
_hook_installed = False


def _writable(root: str, path: Any) -> bool:
    """*path* is the null device, or lies below *root* ("" = nowhere).
    Resolved through symlinks; an fd names no path, so it is not."""
    if isinstance(path, int):
        return False
    name = os.fsdecode(path)
    target = os.path.realpath(name)
    if name == os.devnull or target == os.path.realpath(os.devnull):
        return True
    return bool(root) and target.startswith(os.path.join(root, ""))


def _sandbox_audit(event: str, args: tuple[Any, ...]) -> None:
    global _sandbox_root
    root = _sandbox_root
    if root is None:
        return
    if event == "open":
        path, _mode, flags = args
        if isinstance(path, int) or not isinstance(flags, int) or not flags & _WRITE_FLAGS:
            return
        paths: tuple[Any, ...] = (path,)
    elif event in _PATH_EVENTS:
        paths = tuple(args[i] for i in _PATH_EVENTS[event])
    elif event == "subprocess.Popen":
        if _read_only_git(args[0], args[1]):
            return
        raise SandboxRefusal(f"refused while capturing a parser: {event}")
    elif event == "os.kill" and args[0] == os.getpid():
        return                        # a signal to itself changes nothing else
    elif event in _REFUSED_EVENTS:
        raise SandboxRefusal(f"refused while capturing a parser: {event}")
    else:
        return
    _sandbox_root = None              # realpath below must not re-enter
    try:
        bad = [p for p in paths if not _writable(root, p)]
    finally:
        _sandbox_root = root
    if bad:
        raise SandboxRefusal(f"refused while capturing a parser: {event} "
                             f"{os.fsdecode(bad[0]) if not isinstance(bad[0], int) else bad[0]}")


def _read_only_git(executable: Any, argv: Any) -> bool:
    """`git [-C <dir>] rev-parse …`. *argv* is a str on Windows, where
    ``Popen`` joins the list (``list2cmdline``) before auditing it; an
    *executable* given beside it is what actually runs, so it must be git
    too."""
    if isinstance(argv, (str, bytes)):
        words = [w.strip('"') for w in shlex.split(os.fsdecode(argv), posix=False)]
    elif isinstance(argv, os.PathLike) or not argv:
        return False
    else:
        words = [os.fsdecode(a) if isinstance(a, (bytes, os.PathLike)) else str(a)
                 for a in argv]
    git = ("git", "git.exe")
    if not words or os.path.basename(words[0]).lower() not in git:
        return False
    if executable is not None and os.path.basename(os.fsdecode(executable)).lower() not in git:
        return False
    rest = words[1:]
    while rest[:1] == ["-C"] and len(rest) > 1:
        rest = rest[2:]
    return rest[:1] != [] and rest[0] in _GIT_READ_ONLY


@contextmanager
def sandboxed(writable: str | None = None) -> Iterator[None]:
    """Refuse writes (except below *writable*, and to the null device),
    processes and network for the duration. Not re-entrant on purpose: the
    outer root stays in force."""
    global _sandbox_root, _hook_installed
    if not _hook_installed:
        sys.addaudithook(_sandbox_audit)
        _hook_installed = True
    saved_root, saved_bytecode = _sandbox_root, sys.dont_write_bytecode
    if saved_root is None:
        _sandbox_root = os.path.realpath(writable) if writable else ""
    # A script's imports would write __pycache__ — into the checkout.
    sys.dont_write_bytecode = True
    try:
        yield
    finally:
        _sandbox_root, sys.dont_write_bytecode = saved_root, saved_bytecode


class _Captured(BaseException):
    # BaseException, not Exception: a tool entered through
    # `_lib_exitcodes.run(main)` (#3115) turns any Exception into a crash
    # exit, so the capture must pass through it like SystemExit does.
    def __init__(self, parser: argparse.ArgumentParser) -> None:
        self.parser = parser


def capture_argparser(path: Path, lang: str | None = None
                      ) -> tuple[argparse.ArgumentParser | None,
                                 str | None, str | None]:
    """Run one script with runpy until it reaches ``parse_args``; return
    (parser, why-not, crash). Exactly one of the three is set.

    ⛔ The ONE capture behind this check and ``check_cli_contract`` (both its
    COMMAND_MAP subcommands and, in a child process, the scripts outside it).
    Two capture routines were two answers to "what does this script accept"
    and to "what does an early exit mean" — they routed a non-zero
    ``SystemExit`` before argparse differently (#4570):

    * ``SystemExit(0 | None)`` before argparse: a clean early exit, a repo
      fact (guard / parser) -> *why-not* (unscoreable).
    * a non-zero ``SystemExit`` before argparse: the script FAILING (e.g.
      ``_lib_exitcodes.run(main)`` turning an exception into rc 2), not a
      clean exit -> *crash*, with the script's own last word.
    * anything else raised: the apparatus could not load the tool -> *crash*.

    *lang* sets DA_LANG for the run (the help texts' language); without it the
    tool sees no language variable at all.
    """
    saved_cwd = os.getcwd()
    saved_environ = dict(os.environ)
    for key in _SCRUBBED_ENV:
        os.environ.pop(key, None)
    if lang is not None:
        os.environ["DA_LANG"] = lang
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
        with redirect_stdout(io.StringIO()), redirect_stderr(err), sandboxed():
            runpy.run_path(str(path), run_name="__main__")
        return None, "no argparse parser reached", None
    except _Captured as hit:
        return hit.parser, None, None
    except SystemExit as exc:
        if exc.code in (None, 0):
            return None, "SystemExit before argparse", None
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
        # A script's module level may chdir or set variables: neither may
        # outlive its capture (#4570) — the next capture would read a
        # relative path against the wrong directory.
        os.chdir(saved_cwd)
        if dict(os.environ) != saved_environ:
            os.environ.clear()
            os.environ.update(saved_environ)


class SubParserConflict(NamedTuple):
    """A flag declared on several parsers of one command with different
    defaults (#3139) — e.g. `--format` defaulting to `text` on one sub-command
    and `json` on another. A flat options table has one default cell for it,
    so there is no single value to compare: it is counted, never matched
    against whichever value happens to agree."""
    values: tuple[Any, ...]


def _parser_defaults(parser: argparse.ArgumentParser) -> dict[str, Any]:
    """{option string: default} over the parser AND every sub-parser below it.

    ⛔ #3139: reading only ``parser._actions`` missed every option declared on
    an ``add_subparsers`` child — gitops-check's options all lived on
    repo/local/sidecar then, so changing its documented ``--branch`` default from
    ``main`` to ``master`` stayed green. The walk is recursive (a sub-parser
    can have its own sub-parsers) and visits each parser once (an alias maps
    to the same parser object). The same option on several parsers with the
    same default is that default; with different defaults it is a
    ``SubParserConflict``.

    The default is the one argparse applies, not ``action.default`` alone: a
    parser's ``set_defaults(dest=...)`` overrides it, and a sub-parser's
    ``set_defaults`` for an option declared ABOVE it is that option's default
    whenever that sub-command runs — one more value for the option, which
    makes it a conflict when it differs.
    """
    seen: dict[str, list[Any]] = {}
    visited: set[int] = set()

    def add(opt: str, value: Any) -> None:
        values = seen.setdefault(opt, [])
        # type-strict: `0 == False`, but `0` and `false` are different cells
        if not any(type(v) is type(value) and v == value for v in values):
            values.append(value)

    def walk(p: argparse.ArgumentParser, above: dict[str, list[str]]) -> None:
        if id(p) in visited:
            return
        visited.add(id(p))
        overrides = getattr(p, "_defaults", {})
        own: dict[str, list[str]] = {}
        children: list[argparse.ArgumentParser] = []
        for action in p._actions:
            if isinstance(action, argparse._SubParsersAction):
                children.extend(action.choices.values())
                continue
            if action.dest == "help" or not action.option_strings:
                continue
            own.setdefault(action.dest, []).extend(action.option_strings)
            for opt in action.option_strings:
                add(opt, overrides.get(action.dest, action.default))
        for dest, opts in above.items():
            if dest in overrides and dest not in own:
                for opt in opts:
                    add(opt, overrides[dest])
        scope = {**above, **own}
        for child in children:
            walk(child, scope)

    walk(parser, {})
    return {opt: values[0] if len(values) == 1 else SubParserConflict(tuple(values))
            for opt, values in seen.items()}


def _resolve(script: str) -> Path | None:
    for base in _SEARCH_DIRS:
        candidate = REPO_ROOT / base / script
        if candidate.is_file():
            return candidate
    hits = sorted((REPO_ROOT / "scripts").rglob(script))
    return hits[0] if hits else None


def introspect_defaults() -> tuple[dict[str, dict[str, Any]], list[str],
                                   list[str], list[str]]:
    """subcommand -> {opt: default}, plus unscoreable, BLIND and scan-surface
    faults.

    ⛔ Four channels, because they read differently to an operator: `blind`
    entries are command names ("could not load X"), while `faults` are whole
    sentences about the scan surface. An earlier revision put the second into
    the first and the report read "could not load 51 commands in COMMAND_MAP
    but only 47 accounted for … — this check saw NOTHING for that command".

    The third return value is the load-bearing one: ``unscoreable`` are commands
    this check legitimately cannot score (no argparse, or the tool exits first),
    while ``blind`` are commands it FAILED TO LOAD. The two must not share a
    channel — see the except clauses below.

    Captures the real ``ArgumentParser`` rather than parsing ``--help`` text:
    argparse only prints a default when the argument also carries help text
    (CPython gh-95889), so a help-text reader would report "no default" for
    arguments that have one — the failure would look exactly like a doc that
    correctly omits it.
    """
    captured: dict[str, dict[str, Any]] = {}
    unscoreable: list[str] = []
    blind: list[str] = []
    command_map = parse_command_map()
    for command, script in sorted(command_map.items()):
        path = _resolve(script)
        if path is None:
            unscoreable.append(f"{command} (script {script} not found)")
            continue
        parser, why, crash = capture_argparser(path)
        if parser is not None:
            captured[command] = _parser_defaults(parser)
        elif crash is not None:
            # ⛔ BLIND, not merely unscoreable: the apparatus could not LOAD
            # the tool (an ImportError in a slimmer environment being the case
            # that matters, because this check's own CI leg installs a subset
            # of the tools' deps), or the tool failed before argparse. Without
            # this split every command failing to import produced `scored 0
            # rows, 0 matched, 0 drifted` and then "✅ every comparable default
            # matches" at exit 0 — measured by calling scan() with an empty
            # defaults map. A check that cannot see anything must not report
            # that it saw nothing wrong.
            blind.append(f"{command} ({crash})")
        else:
            # A repo fact, not an apparatus failure: two tools (guard /
            # parser) exit cleanly before argparse is reached. Measured; they
            # stay a soft disclosure.
            unscoreable.append(f"{command} ({why})")
    # ⛔ Two invariants, both DERIVED rather than pinned to a number. Blind
    # review reached the same green in three different ways that no floor in
    # the test suite could see:
    #   * `parse_command_map()` returning {} (it does that silently when it
    #     cannot find COMMAND_MAP) → every row lands in `no_parser`, rc=0,
    #     "✅ every comparable default matches";
    #   * one `skip` line in this loop removed 8 subcommands — 44% of the
    #     comparable rows — and a planted drift went invisible while all 24
    #     tests stayed green, because the only floor (`scored >= 100`) sits in
    #     pytest with a 47% cushion under a 188-row baseline.
    # A count cannot see either. The accounting identity can: every command in
    # the map must leave through exactly one of the three doors.
    # ⛔ The denominator is re-read, NOT the `command_map` the loop consumed.
    # Blind review moved the skip three lines up — filtering `command_map`
    # BEFORE the loop instead of `continue`-ing inside it — and the identity
    # went blind, because both sides then shrank together. A guard whose
    # denominator is derived from the thing it is checking measures nothing.
    faults = _scan_surface_faults(parse_command_map(), captured,
                                  unscoreable, blind)
    return captured, unscoreable, blind, faults


def _scan_surface_faults(command_map: dict[str, str],
                         captured: dict[str, dict[str, Any]],
                         unscoreable: list[str],
                         blind: list[str]) -> list[str]:
    """Injectable so the invariant can be tested without editing the loop.

    ⛔ It cannot be provoked from outside: the loop routes every command to one
    of the three doors, so a violation requires a SOURCE EDIT. That is exactly
    what it guards — blind review added one `skip` line and removed 8
    subcommands (44% of the comparable rows) with every test still green.
    """
    if not command_map:
        return ["COMMAND_MAP parsed to zero commands — there was nothing to "
                "introspect, so a clean result here means nothing"]
    accounted = len(captured) + len(unscoreable) + len(blind)
    if accounted != len(command_map):
        return [f"{len(command_map)} commands in COMMAND_MAP but only "
                f"{accounted} accounted for (captured {len(captured)}, "
                f"unscoreable {len(unscoreable)}, blind {len(blind)}) — "
                f"something removed commands from the scan surface"]
    return []


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _doc_literal(cell: str) -> tuple[str, Any] | None:
    """Return (kind, value) when the cell is a literal, else None.

    ⛔ Everything else is prose describing what happens when the flag is
    omitted (`（全部）`, `stdout`, `(interactive prompt)`). argparse has no slot
    for that, so it is neither comparable nor generatable — it is left alone
    and counted, not silently treated as checked.
    """
    text = cell.strip()
    if text.startswith("`") and text.endswith("`") and text.count("`") == 2:
        text = text[1:-1].strip()
    elif "`" in text:
        return None
    low = text.lower()
    if low in ("true", "false"):
        return ("bool", low == "true")
    if _NUMBER.match(text):
        return ("num", float(text))
    if _PLAIN.match(text) and text not in ("-", "stdout", "empty", "all", "none"):
        return ("str", text)
    return None


def _actual_literal(value: Any) -> tuple[str, Any] | None:
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, (int, float)):
        return ("num", float(value))
    if isinstance(value, str):
        return ("str", value)
    if isinstance(value, os.PathLike):
        return ("str", os.fspath(value))
    return None


def _same(kind: str, documented: Any, actual: Any) -> bool:
    if kind == "str":
        # `./conf.d` and `conf.d` name the same directory; a leading `./` or a
        # trailing `/` is presentation, not a different default.
        return (str(documented).rstrip("/").removeprefix("./")
                == str(actual).rstrip("/").removeprefix("./"))
    return documented == actual


def scan(docs: tuple[Path, ...] = DOCS,
         defaults: dict[str, dict[str, Any]] | None = None,
         ) -> tuple[list[Finding], dict[str, int], list[str],
                    dict[tuple[str, ...], int]]:
    """Compare each doc's default column against the real argparse defaults.

    ``docs`` and ``defaults`` are injectable so the guard's own tests can plant
    a known defect and require it to be found — a bare "the repo is clean"
    assertion is satisfied by any change that scans less, which is how this
    class of check goes quietly blind.
    """
    unscoreable: list[str] = []
    blind: list[str] = []
    faults: list[str] = []
    if defaults is None:
        defaults, unscoreable, blind, faults = introspect_defaults()
    findings: list[Finding] = []
    stats = {"scored": 0, "matched": 0, "doc_prose": 0,
             "actual_not_literal": 0, "flag_undeclared": 0, "no_parser": 0,
             "subparser_conflict": 0}
    # ⛔ blind and faults go into `errors`, NOT into the `unscoreable:`-prefixed
    # notes, because main() reads that prefix as "soft disclosure" and exits 0.
    errors: list[str] = [
        f"could not load {b} — this check saw NOTHING for that command"
        for b in blind] + list(faults)
    # ⛔ Per-header scored counts. A single global floor cannot see one
    # header shape being read from the wrong column: those rows silently
    # become "prose, not scored" and the total stays above any round number.
    by_header: dict[tuple[str, ...], int] = {}
    by_doc: dict[str, int] = {}
    for doc in docs:
        try:
            rel = doc.relative_to(REPO_ROOT).as_posix()
        except ValueError:
            rel = doc.as_posix()
        command: str | None = None
        default_col: int | None = None
        last_header: tuple[str, ...] | None = None
        pending: tuple[str, ...] | None = None
        for number, raw in enumerate(doc.read_text(encoding="utf-8").splitlines(), 1):
            heading = _HEADING.match(raw)
            if heading:
                command = heading.group(1).strip("`")
                default_col = None
                last_header = pending = None
                continue
            if not raw.startswith("|"):
                continue
            cells = _cells(raw)
            key = tuple(c.strip("* ") for c in cells)
            if key in _HEADER_DEFAULT_COL:
                default_col = _HEADER_DEFAULT_COL[key]
                last_header = pending = key
                continue
            if key in _HEADER_NO_DEFAULT:
                default_col = None
                last_header = pending = key
                continue
            if set("".join(cells)) <= set("-: "):
                # A markdown separator row: whatever came immediately before it
                # was this table's header, mapped or not. Tracked so the error
                # below can name the header rather than the offending data row.
                last_header = pending
                continue
            pending = key
            if default_col is None:
                # Not inside a table this checker understands. An unknown header
                # whose first cell looks like a flag is a scan-surface hole, so
                # it is reported rather than skipped.
                if _FLAG_CELL.match(cells[0]) and len(cells) >= 3 and command in defaults:
                    errors.append(
                        f"{rel}:{number}: flag row under an unrecognised table "
                        f"header {last_header!r} — add that header to "
                        f"_HEADER_DEFAULT_COL or _HEADER_NO_DEFAULT. Leaving it "
                        f"unmapped removes the table from this check with no "
                        f"red anywhere.")
                continue
            if command is None or command not in defaults:
                if command is not None:
                    stats["no_parser"] += 1
                continue
            flag_match = _FLAG_CELL.match(cells[0])
            if not flag_match or default_col >= len(cells):
                continue
            flag = flag_match.group(1)
            if flag not in defaults[command]:
                stats["flag_undeclared"] += 1
                continue
            documented = _doc_literal(cells[default_col])
            if documented is None:
                stats["doc_prose"] += 1
                continue
            conflict = defaults[command][flag]
            if isinstance(conflict, SubParserConflict):
                # One cell, several sub-command defaults. Equal to one of them:
                # no single answer, counted. Equal to NONE of them: no
                # sub-command has that default — drift (#3139 review F4).
                actuals = [_actual_literal(v) for v in conflict.values]
                if any(a is not None and a[0] == documented[0]
                       and _same(documented[0], documented[1], a[1])
                       for a in actuals):
                    stats["subparser_conflict"] += 1
                    continue
                if any(a is None or a[0] != documented[0] for a in actuals):
                    stats["actual_not_literal"] += 1
                    continue
                stats["scored"] += 1
                by_doc[rel] = by_doc.get(rel, 0) + 1
                if last_header is not None:
                    by_header[last_header] = by_header.get(last_header, 0) + 1
                findings.append(Finding(
                    rel, number, command, flag, cells[default_col],
                    " / ".join(repr(v) for v in conflict.values)))
                continue
            actual = _actual_literal(defaults[command][flag])
            if actual is None or actual[0] != documented[0]:
                stats["actual_not_literal"] += 1
                continue
            stats["scored"] += 1
            by_doc[rel] = by_doc.get(rel, 0) + 1
            if last_header is not None:
                by_header[last_header] = by_header.get(last_header, 0) + 1
            if _same(documented[0], documented[1], actual[1]):
                stats["matched"] += 1
            else:
                findings.append(Finding(
                    rel, number, command, flag,
                    cells[default_col], repr(defaults[command][flag])))
    # ⛔ Third invariant: a run that compared NOTHING is not a passing run.
    # Blind review deleted every table row from both cli-reference files and
    # got rc=0 with "✅ every comparable default matches" — the check has no
    # other way to notice that its own input vanished.
    if not stats["scored"]:
        errors.append(
            "0 comparable rows — every default cell was skipped, so this "
            "check compared nothing and its silence carries no information")
    # ⛔ PER DOCUMENT, not just in total. Blind review deleted every table row
    # from cli-reference.en.md alone: `scored` fell 192 → 99 and the run still
    # exited 0 — one row above the `scored >= 100` floor that lives in pytest.
    # Half the surface can vanish while the global count stays respectable.
    for doc in docs:
        try:
            rel = doc.relative_to(REPO_ROOT).as_posix()
        except ValueError:
            rel = doc.as_posix()
        if not by_doc.get(rel):
            errors.append(
                f"{rel} contributed 0 comparable rows — this check read the "
                f"file and compared nothing in it, which is indistinguishable "
                f"from that file being correct")
    return (findings, stats,
            errors + [f"unscoreable: {u}" for u in unscoreable], by_header)


def main() -> "int | Report":
    parser = _lib_exitcodes.ToolArgumentParser(
        description="cli-reference default column vs argparse defaults (#1556)")
    parser.add_argument("--ci", action="store_true",
                        help="Exit non-zero when drift is found")
    parser.add_argument("--json", action="store_true",
                        help="Machine-readable output on stdout")
    args = parser.parse_args()

    for doc in DOCS:
        if not doc.is_file():
            # #3617: rc 2, the cause on stderr, stdout empty under --json —
            # the consumer reads the exit code first (dev-rules §13).
            print(f"ERROR: missing {doc}", file=sys.stderr)
            return EXIT_CALLER_ERROR

    findings, stats, notes, _by_header = scan()
    hard_errors = [n for n in notes if not n.startswith("unscoreable:")]

    if hard_errors:
        status = EXIT_VIOLATION if args.ci else EXIT_OK
    elif findings and args.ci:
        status = EXIT_VIOLATION
    else:
        status = EXIT_OK
    if args.json:
        return Report({"findings": [f._asdict() for f in findings],
                       "stats": stats, "notes": notes},
                      status)  # #3216: run() encodes it
    else:
        for note in hard_errors:
            print(f"[ERROR] {note}", file=sys.stderr)
        for f in findings:
            print(f"[DRIFT] {f.doc}:{f.line}  {f.command} {f.flag}")
            print(f"          documented: {f.documented}")
            print(f"          argparse  : {f.actual}")
        print()
        print(f"scored {stats['scored']} rows, {stats['matched']} matched, "
              f"{len(findings)} drifted")
        print(f"NOT scored: {stats['doc_prose']} prose default cells, "
              f"{stats['actual_not_literal']} non-literal argparse defaults, "
              f"{stats['flag_undeclared']} rows whose flag the CLI does not "
              f"declare (that class belongs to #1513, not here), "
              f"{stats['no_parser']} rows under a subcommand with no argparse "
              f"parser, {stats['subparser_conflict']} rows whose flag has "
              f"different defaults on different sub-commands (the cell names "
              f"one of them)")
        print("⚠️ NOT scored is a disclosure, not coverage: this check cannot "
              "see those rows.")
        if not findings and not hard_errors:
            print("✅ every comparable default matches")
    return status


if __name__ == "__main__":
    _lib_exitcodes.run(main)  # #3216: run() encodes the --json document
