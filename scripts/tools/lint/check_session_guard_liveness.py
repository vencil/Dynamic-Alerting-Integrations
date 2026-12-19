#!/usr/bin/env python3
"""check_session_guard_liveness.py — PreToolUse session-guard 可執行性 gate（#824 方案 B）。

Why this exists
---------------
#824：當時的兩支 PreToolUse session-guard（session-init / preflight_bash）在
Windows host 上靜默失效七週 — hook 命令用裸 `python`，解析到 MS Store
App-Execution-Alias stub（exit 49）；hook 失敗依協議不 block 也不餵模型，
telemetry 寫了七週沒有任何消費者。本 gate 把「guard 死亡」從靜默變成
commit 時的大聲失敗。掛 pre-commit（`language: python` 由 pre-commit 管
venv → 本身免疫 interpreter-stub class，且是全案唯一證明持續可靠的閘門）。

Checks
------
1. `.claude/settings.json` 可解析，且每個指向 `scripts/session-guards/` 的
   hook command 必須經由 `run-hooks.sh` launcher（裸 `python`
   = #824 的回歸路徑，FATAL）。
1b. 接線由 guard 清單推導（`scripts/session-guards/_registry.py` 的 GUARDS
   ＋ `_claude_code.ACTION_TOOLS`），不在本檔手寫：每個 event 都要有一個
   `run-hooks.sh dispatch.py <event>` 入口，且 matcher 涵蓋該 event 上每支
   guard 的每個工具；guard 不得再被直接接線（會在 dispatch 之外多跑一次）。
2. launcher、被引用的 script、清單上的每支 guard 檔案存在。
3. 直譯器功能性探測：`py -3` / `python3` / `python` 至少一個能跑
   `-c "import sys"`（exit 0）。⛔ 存在性探測（shutil.which / command -v）
   不算數 — Store stub 是 PATH 上真實存在的執行檔，會騙過存在性檢查
   （#824 外審 round 1 的 reject 教訓）。
4. （warn-only）repo-local heartbeat `.vibe/guards-heartbeat` 新鮮度 —
   缺失或 >7 天只警告不擋（CI fresh clone 本來就沒有；設 CI env 時跳過）。

Severity model
--------------
Checks 1-3 FATAL（exit 1）；check 4 warn-only。

Usage
-----
    pre-commit run session-guard-liveness-check
    python3 scripts/tools/lint/check_session_guard_liveness.py --ci
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)

_REPO_ROOT = Path(_THIS_DIR).resolve().parents[2]
_SETTINGS = _REPO_ROOT / ".claude" / "settings.json"
_LAUNCHER = _REPO_ROOT / "scripts" / "session-guards" / "run-hooks.sh"
_GUARD_DIR = _REPO_ROOT / "scripts" / "session-guards"
_HEARTBEAT = _REPO_ROOT / ".vibe" / "guards-heartbeat"
_DISPATCH = "dispatch.py"
# The registry is read from THIS checkout, never from a monkeypatched _GUARD_DIR:
# it is the specification the settings are checked against.
_REGISTRY_DIR = _REPO_ROOT / "scripts" / "session-guards"
_HEARTBEAT_MAX_AGE_DAYS = 7

# 與 run-hooks.sh 相同的候選順序：Windows host 真實直譯器是 `py`，
# python3/python 可能是 Store stub；Linux（container / CI）只有 python3。
_INTERPRETER_CANDIDATES: tuple[tuple[str, ...], ...] = (
    ("py", "-3"),
    ("python3",),
    ("python",),
)


def _launcher_calls(cmd: str) -> list[tuple[str, list[str]]]:
    """(script, its arguments) for every `run-hooks.sh <script.py> …` in *cmd*.

    用 shell 語意切詞（`shlex`：引號剝掉、`#` 註解丟掉），取每個
    `…/run-hooks.sh` token 的**下一個** token 與其後的參數。對原始字串跑 regex
    會把註解裡的 `run-hooks.sh x.py` 也算成接線——guard 沒被執行，gate 卻綠
    （#824 的形狀）。切不動（引號不成對）回空清單：該 guard 會被接線檢查報成未接線。
    """
    try:
        tokens = shlex.split(cmd, comments=True, posix=True)
    except ValueError:
        return []
    out: list[tuple[str, list[str]]] = []
    for i, tok in enumerate(tokens[:-1]):
        if tok.replace("\\", "/").rsplit("/", 1)[-1] == "run-hooks.sh":
            arg = tokens[i + 1]
            if arg.endswith(".py"):
                rest: list[str] = []
                for t in tokens[i + 2:]:
                    if t in ("&&", "||", ";", "|"):
                        break
                    rest.append(t)
                out.append((arg[2:] if arg.startswith("./") else arg, rest))
    return out


def _guard_scripts(cmd: str) -> list[str]:
    """launcher 真的會收到的 script 參數（見 `_launcher_calls`）。"""
    return [script for script, _args in _launcher_calls(cmd)]


def _load_registry() -> tuple[list[tuple[str, tuple[str, ...]]], dict[str, tuple[str, ...]]]:
    """(guards as (script, actions), Claude Code tools per action) from the
    checked-in registry and adapter. Imported, not parsed: the gate checks
    against the very objects dispatch.py runs."""
    import importlib.util
    sys.path.insert(0, str(_REGISTRY_DIR))
    try:
        mods = {}
        for name in ("_registry", "_claude_code"):
            spec = importlib.util.spec_from_file_location(
                f"_sgl_{name}", _REGISTRY_DIR / f"{name}.py")
            assert spec and spec.loader
            mod = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = mod  # a dataclass resolves its module by name
            spec.loader.exec_module(mod)
            mods[name] = mod
    finally:
        sys.path.remove(str(_REGISTRY_DIR))
    guards = [(g.script, tuple(g.actions)) for g in mods["_registry"].GUARDS]
    return guards, dict(mods["_claude_code"].ACTION_TOOLS)


def required_wiring() -> dict[str, tuple[str, tuple[str, ...]]]:
    """guard script → (Claude Code event, tools its matcher must cover).

    推導自 guard 清單，不手寫：清單加一支 guard 或改一個 action，本 gate
    要求的接線跟著變。空 tuple ＝ 該 event 不用 matcher（Stop）。
    """
    guards, action_tools = _load_registry()
    out: dict[str, tuple[str, tuple[str, ...]]] = {}
    for script, actions in guards:
        if actions == ("stop",):
            out[script] = ("Stop", ())
        else:
            tools: list[str] = []
            for a in actions:
                for t in action_tools.get(a, ()):
                    if t not in tools:
                        tools.append(t)
            out[script] = ("PreToolUse", tuple(tools))
    return out


def _iter_hook_commands(settings: dict) -> list[str]:
    """攤平 settings['hooks'] 下所有 command 字串。"""
    commands: list[str] = []
    for event_entries in (settings.get("hooks") or {}).values():
        if not isinstance(event_entries, list):
            continue
        for entry in event_entries:
            for hook in (entry or {}).get("hooks") or []:
                cmd = (hook or {}).get("command")
                if isinstance(cmd, str):
                    commands.append(cmd)
    return commands


def _probe_interpreter() -> tuple[str, ...] | None:
    """功能性探測：回傳第一個真的能執行 python code 的候選，全滅回 None。"""
    for cand in _INTERPRETER_CANDIDATES:
        try:
            result = subprocess.run(
                [*cand, "-c", "import sys"],
                capture_output=True,
                timeout=15,
                stdin=subprocess.DEVNULL,
            )
            if result.returncode == 0:
                return cand
        except (OSError, subprocess.TimeoutExpired):
            continue
    return None


def check_settings_routing(settings_path: Path) -> list[str]:
    """Checks 1+2：guard 命令必須走 launcher，且引用檔案存在。"""
    violations: list[str] = []
    if not settings_path.exists():
        # 沒有 settings.json = 沒掛 hook，不是本 gate 的錯誤情境
        return violations
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        violations.append(f"settings.json 無法解析: {exc}")
        return violations

    guard_cmds = [
        c for c in _iter_hook_commands(settings) if "session-guards" in c
    ]
    for cmd in guard_cmds:
        if "run-hooks.sh" not in cmd:
            violations.append(
                f"hook command 未經 launcher（#824 回歸：裸直譯器在 Windows "
                f"host 解析到 Store stub）: {cmd!r} — 改為 "
                f'bash "$CLAUDE_PROJECT_DIR/scripts/session-guards/run-hooks.sh" <guard.py>'
            )
    if guard_cmds and not _LAUNCHER.exists():
        violations.append(f"launcher 不存在: {_LAUNCHER}")
    # 被引用的 guard script 從命令字串推導（`run-hooks.sh <guard.py>`），不列舉：
    # 列舉表只認得寫進去的那幾支，新掛的 hook 指到不存在的檔會靜默放行。
    for cmd in guard_cmds:
        for guard in _guard_scripts(cmd):
            if not (_GUARD_DIR / guard).exists():
                violations.append(f"guard script 不存在: {_GUARD_DIR / guard}")
    if guard_cmds:
        for guard in required_wiring():
            if not (_GUARD_DIR / guard).exists():
                violations.append(f"guard 清單上的 script 不存在: {_GUARD_DIR / guard}")
    return violations


def check_required_wiring(settings_path: Path) -> list[str]:
    """Check 1b：每支 guard 都經 dispatch.py 掛在它該掛的 event／matcher 上。

    規格由 guard 清單推導（`required_wiring`）。hook 被拿掉、matcher 改成配
    不到的字串、或 dispatch 的 event 參數寫錯，guard 檔還在、routing 檢查仍綠，
    但 guard 再也不會被叫到（#824 的另一種死法）。matcher 比對照 Claude Code
    的規則——純字元的 `A|B` 是精確字串表；含 regex 字元時當 regex 對工具名 search。
    """
    violations: list[str] = []
    if not settings_path.exists():
        return violations
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return violations  # check_settings_routing 已回報
    hooks = settings.get("hooks") or {}
    required = required_wiring()
    for event, entries in hooks.items():
        for entry in entries if isinstance(entries, list) else []:
            for h in (entry or {}).get("hooks") or []:
                for script, args in _launcher_calls((h or {}).get("command") or ""):
                    if script in required:
                        violations.append(
                            f"{script} 被直接接線（{event}）：guard 一律經 {_DISPATCH} 跑，"
                            f"直接接線會讓它每次多跑一次——改成 `run-hooks.sh {_DISPATCH} {event}`")
                    elif script == _DISPATCH and (not args or args[0] != event):
                        violations.append(
                            f"{_DISPATCH} 掛在 {event} 卻帶參數 {args[:1] or '（無）'}："
                            f"event 參數要與所在的 event 一致")
    for guard, (event, tools) in required.items():
        matchers = []
        for entry in hooks.get(event) or []:
            cmds = [(h or {}).get("command") or "" for h in (entry or {}).get("hooks") or []]
            # 同一把尺：script 與參數由 `_launcher_calls` 推導，不做子字串或原始字串
            # 比對（否則註解裡提到檔名也算接線）。
            if any((_DISPATCH, [event]) == (s, a[:1]) for c in cmds for s, a in _launcher_calls(c)):
                matchers.append((entry or {}).get("matcher"))
        if not matchers:
            violations.append(f"{guard} 未接線：需要 {event} 的 "
                              f"`run-hooks.sh {_DISPATCH} {event}` 入口（.claude/settings.json）")
            continue
        missing = [t for t in tools if not any(_matcher_hits(m, t) for m in matchers)]
        if missing:
            violations.append(f"{guard} 未接線：{event} 的 {_DISPATCH} 入口 matcher "
                              f"不涵蓋 {'/'.join(missing)}（.claude/settings.json）")
    return violations


def _matcher_hits(matcher: object, tool: str) -> bool:
    """Claude Code matcher 語意：空／缺／`*`＝全配；純字元＝`|`／`,` 分隔的精確表；否則 regex。"""
    if not matcher or matcher == "*":
        return True
    if not isinstance(matcher, str):
        return False
    if re.fullmatch(r"[A-Za-z0-9_\- ,|]+", matcher):
        return tool in [m.strip() for m in re.split(r"[|,]", matcher)]
    try:
        return re.search(matcher, tool) is not None
    except re.error:
        return False


def check_paths_map() -> list[str]:
    """Check 1c：paths_map.py 讀的 `.agents/paths-map.json` 必須能通過它自己的驗證。

    hook 端對壞掉的 map 只會 fail-loud 一次；把驗證放在 commit 時才是擋得住
    「map 改壞了、每個 session 都沒有路徑指引」的地方。走 subprocess 而非
    import：guard 是 script 不是 module，且要用 gate 自己的直譯器跑一次。
    """
    script = _GUARD_DIR / "paths_map.py"
    if not script.exists():
        return []  # 缺檔由 check_settings_routing 回報
    try:
        result = subprocess.run(
            [sys.executable, "-X", "utf8", str(script), "--validate"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, stdin=subprocess.DEVNULL, cwd=str(_REPO_ROOT),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [f"paths_map.py --validate 跑不起來: {exc}"]
    if result.returncode != 0:
        return [f"paths-map 無效（paths_map.py --validate rc={result.returncode}）: "
                f"{(result.stderr or result.stdout).strip()}"]
    return []


def check_heartbeat() -> str | None:
    """Check 4（warn-only）：heartbeat 缺失或過期回警告字串。"""
    if os.environ.get("CI"):
        return None  # CI fresh clone 本來就沒有 heartbeat
    if not _HEARTBEAT.exists():
        return (
            f"heartbeat 不存在（{_HEARTBEAT}）— session-guard 可能從未在本機"
            f"跑過；若 hook 確認可執行（本 gate 其他項全綠）可忽略首次警告"
        )
    try:
        age = _dt.datetime.now(_dt.timezone.utc) - _dt.datetime.fromtimestamp(
            _HEARTBEAT.stat().st_mtime, tz=_dt.timezone.utc
        )
    except OSError:
        return None
    if age.days >= _HEARTBEAT_MAX_AGE_DAYS:
        return (
            f"heartbeat 已 {age.days} 天未更新 — session-guard 可能又死了"
            f"（#824 的失效模式）；每個 agent session 第一次 tool call 會寫一次"
        )
    return None


def main() -> int:
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description="Session-guard liveness gate (#824)."
    )
    parser.add_argument("--ci", action="store_true", help="CI mode (same checks)")
    parser.parse_args()

    violations = check_settings_routing(_SETTINGS)
    violations += check_required_wiring(_SETTINGS)
    violations += check_paths_map()

    # Check 3 只在 settings 真的掛了 guard 時才有意義
    if not violations and _SETTINGS.exists():
        interp = _probe_interpreter()
        if interp is None:
            violations.append(
                "找不到可用的 python 直譯器（py -3 / python3 / python 功能性"
                "探測全滅）— PreToolUse session-guards 將靜默失效（#824）。"
                "Windows host：確認 python.org 安裝的 `py` launcher 存在，"
                "或停用 Settings > Apps > App execution aliases 的 python 項。"
            )
        else:
            print(f"session-guard-liveness: ✓ interpreter = {' '.join(interp)}")

    warn = check_heartbeat()
    if warn:
        print(f"session-guard-liveness: ⚠ {warn}")

    if violations:
        print("session-guard-liveness: ✗ FATAL —")
        for v in violations:
            print(f"  - {v}")
        print("  參考: https://github.com/vencil/Dynamic-Alerting-Integrations/issues/824")
        return EXIT_VIOLATION

    print("session-guard-liveness: ✓ all checks passed")
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
