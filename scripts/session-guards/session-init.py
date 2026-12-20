#!/usr/bin/env python3
"""Session guard: run the session-start chores once per agent session.

設計：
  - 由 dispatch.py 在每個 command／write／edit 呼叫時叫用（matcher 見
    `.claude/settings.json`；接線由 check_session_guard_liveness.py 驗）
  - 第一次呼叫：跑 `scripts/ops/vscode_git_toggle.py off`、裝 git hooks
    （commit-msg 與 pre-push 守衛；雲端 session 由 `.claude/hooks/session-start.sh`
    負責，這裡跳過）→ 寫 marker、heartbeat、一筆 telemetry → 放行
  - 後續呼叫：marker 存在 → 一次 stat，什麼都不寫
  - Session 識別：call 的 session_id（#824 — hook env 實測並無
    CLAUDE_SESSION_ID）> env var > 同日 fallback
  - Marker 在 /tmp/ 而非 .git/ → 不影響 repo、避開 FUSE 寫入風險
  - repo-local heartbeat（.vibe/guards-heartbeat，gitignored）每個 session
    寫一次，供 pre-commit liveness gate 驗「guard 還活著」（#824 方案 B）

失敗策略：
  絕對不 block tool call。vscode_git_toggle 失敗也寫 marker 並放行，
  只把警告印到 stderr。pre-push 守衛沒裝上是例外：以 context 告訴模型。

Telemetry：
  每個 session 的初始化 append 一筆 JSON Lines（後續呼叫不寫），供 `--stats`：
    - Log path：`$VIBE_SESSION_LOG` / `$XDG_CACHE_HOME/vibe/session-init.log`
      / `%LOCALAPPDATA%\\vibe\\session-init.log` / `~/.cache/vibe/session-init.log`
      （`_guardlib.resolve_log_path`；過 `_guardlib.LOG_MAX_BYTES` 輪替成 `.1`）
    - Event 種類：`init` / `force`（`--status` / `--stats` 不寫 log）
    - 欄位：ts / session_id / marker_digest / event / duration_ms /
      vscode_toggle / vscode_msg / marker_path / repo_root / pid / argv / hook_status
    - Log 寫入失敗永不 block；僅 stderr 警告
    - Log 可透過 `VIBE_SESSION_LOG=/dev/null` 停用

手動觸發（偵錯）— 經 launcher 走直譯器探測（Windows 裸 `python` 是
Store stub，#824 的根因，別照打）：
  bash scripts/session-guards/run-hooks.sh session-init.py            # 正常跑
  bash scripts/session-guards/run-hooks.sh session-init.py --force    # 忽略 marker 重跑
  bash scripts/session-guards/run-hooks.sh session-init.py --status   # 只查 marker 狀態
  bash scripts/session-guards/run-hooks.sh session-init.py --stats    # 印 telemetry 摘要
  bash scripts/session-guards/run-hooks.sh session-init.py --stats --json --limit 50
  bash scripts/session-guards/run-hooks.sh session-init.py --stats --session <SID>
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _guardlib as gl  # noqa: E402  (#3598: the one reader of the payload)
import _lib_exitcodes  # noqa: E402  (#3579: the run() exit, under the hook protocol)
_lib_exitcodes.use_hook_protocol()  # a crash or a failed write never blocks (exit 1)

MARKER_DIR = Path("/tmp")  # nosec B108  # a fixed marker path other sessions and docs look for
MARKER_PREFIX = "vibe-session-init"

TAG = "session-init"
LOG_ENV = "VIBE_SESSION_LOG"
LOG_NAME = "session-init.log"

# Telemetry 事件種類
EVENT_INIT = "init"
EVENT_FORCE = "force"


def _find_repo_root() -> Path:
    """從 script 位置向上找 repo root（有 .git 的目錄）。"""
    start = Path(__file__).resolve().parent
    for parent in [start, *start.parents]:
        if (parent / ".git").exists():
            return parent
    return Path.cwd()


def _payload_session_id() -> str | None:
    """從 PreToolUse stdin payload 取 session_id（#824 根因 4）。

    Hook 環境並不注入 CLAUDE_SESSION_ID — 沒有這層，同一天的所有 session
    會 fallback 到同一個 nosession-<date> marker：第二個 session 起被
    no-op、不重新 toggle VS Code Git。payload 的 session_id 是 harness
    每次都帶的真實 session 識別。讀取失敗一律回 None，絕不 block。
    """
    payload = gl.read_payload()  # UTF-8 whatever the locale (#3598)
    sid = payload.get("session_id") if payload is not None else None
    return str(sid) if sid else None


def _session_id(payload_sid: str | None = None) -> str:
    """取得 session 識別碼：payload > CLAUDE_SESSION_ID env > 日期 fallback。"""
    if payload_sid:
        return payload_sid
    sid = os.environ.get("CLAUDE_SESSION_ID") or os.environ.get("CLAUDE_SESSION")
    if sid:
        return sid
    # Fallback：同一天內的手動呼叫視為同 session
    return "nosession-" + _dt.date.today().isoformat()


def _touch_heartbeat(repo_root: Path) -> None:
    """Repo-local liveness heartbeat（#824 方案 B），每個 session 寫一次。

    寫在 repo 內（gitignored `.vibe/`）而非 /tmp：host session-init 寫入、
    dev container 透過共享 mount 也看得到，pre-commit 的 liveness gate
    才能跨環境驗新鮮度（它要的是「七天內有 session 跑過」，不是每次呼叫）。
    trade-off：repo mount 寫入有 FUSE 風險，但這是 host 端 python 寫 NTFS
    （FUSE 風險在 container 側），且失敗永不 block。
    """
    target = os.environ.get("VIBE_GUARDS_HEARTBEAT") or str(
        repo_root / ".vibe" / "guards-heartbeat"
    )
    try:
        p = Path(target)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(gl.utc_now_iso() + "\n", encoding="utf-8", newline="\n")
    except OSError as exc:
        print(
            f"[session-init] warning: could not touch heartbeat {target}: {exc}",
            file=sys.stderr,
        )


def _marker_path(sid: str) -> Path:
    """將 session ID hash 成短而安全的檔名。"""
    return MARKER_DIR / f"{MARKER_PREFIX}.{gl.sid_digest(sid)}"


def _log_path() -> Path:
    """Cross-platform telemetry log path (reads current process env)."""
    return gl.log_path(LOG_ENV, LOG_NAME)


def _run_vscode_git_toggle(repo_root: Path) -> tuple[bool, str]:
    """呼叫 scripts/ops/vscode_git_toggle.py off（它不是 hook，只是 session 起手的一步）。"""
    script = repo_root / "scripts" / "ops" / "vscode_git_toggle.py"
    if not script.exists():
        return False, f"vscode_git_toggle.py not found at {script}"
    try:
        # encoding= 必須顯式指定：child 經 try_utf8_stdout 後輸出 UTF-8，
        # Windows parent 預設 cp950 解碼會在 reader thread 內崩潰、
        # stdout 變 None（#824 煙測抓到的第三層 — 修了 child 才暴露 parent）。
        result = subprocess.run(
            [sys.executable, str(script), "off"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            cwd=str(repo_root),
        )
        ok = result.returncode == 0
        return ok, (result.stdout + result.stderr).strip()
    except subprocess.TimeoutExpired:
        return False, "vscode_git_toggle timed out after 10s"
    except OSError as exc:
        return False, f"OSError: {exc}"


# ---------------------------------------------------------------------------
# Git hooks
# ---------------------------------------------------------------------------
# One owner per kind of session, never both:
#   * a cloud session (CLAUDE_CODE_REMOTE=true) — .claude/hooks/session-start.sh
#     installs pre-push, commit-msg and pre-commit before the first tool call,
#     and a session that has to run it by hand (#1719) gets all three from it;
#   * any other session — session-start.sh exits early there, so this file
#     installs commit-msg and the pre-push guards on the first tool call.
# Both delegate pre-push to scripts/ops/install_prepush_hook.sh.


def _install_commit_msg_hook(repo_root: Path) -> str:
    """Copy scripts/hooks/commit-msg → .git/hooks/commit-msg if missing/stale.

    Returns a human-readable status string.
    """
    src = repo_root / "scripts" / "hooks" / "commit-msg"
    if not src.exists():
        return "source commit-msg hook not present"
    dst = repo_root / ".git" / "hooks" / "commit-msg"
    try:
        src_bytes = src.read_bytes()
        if dst.exists() and dst.read_bytes() == src_bytes:
            return "already up-to-date"
        # Capture existence BEFORE write_bytes — after write, dst always exists
        # so a post-write check would always report "updated" (S1 bug fix).
        existed_before = dst.exists()
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src_bytes)
        os.chmod(dst, 0o755)  # nosec B103  # an installed hook must be executable
        return "updated" if existed_before else "installed"
    except OSError as exc:
        return f"install failed: {exc}"


def _install_prepush_hook(repo_root: Path) -> str:
    """Put the pre-push guards on the push path (#1689).

    ⛔ Shells out to scripts/ops/install_prepush_hook.sh instead of writing
    .git/hooks/pre-push here. That script owns the whole decision — what to
    replace, what to refuse and what to remove. A second opinion living in this file
    is how the two drift into disagreeing about whether the guards are wired.

    ⛔ `shutil.which("bash")`, never a bare "bash" in the argv. On Windows,
    CreateProcess searches System32 before PATH, and System32 holds WSL's
    bash.exe — measured on this host: `subprocess.run(["bash", ...])` lands in
    WSL (`uname=Linux`, `pwd=/mnt/c/...`), which cannot see this repo and
    reports "No such file or directory" for every path form. The failure looks
    like a broken script, not a wrong interpreter.

    Returns a human-readable status string; never raises. This runs on the
    first tool call of a session, so a hostile environment must not take the
    session down with it.
    """
    script = repo_root / "scripts" / "ops" / "install_prepush_hook.sh"
    if not script.exists():
        return "installer not present"
    bash = shutil.which("bash")
    if not bash:
        return "skipped: no bash on PATH"
    try:
        proc = subprocess.run(
            [bash, str(script)],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        # ⛔ SubprocessError, not just OSError: TimeoutExpired is a
        # SubprocessError and is NOT under the OSError tree, so catching only
        # OSError lets a hung installer kill the session.
        return f"install failed: {type(exc).__name__}"
    if proc.returncode != 0:
        first = (proc.stderr or proc.stdout or "").strip().splitlines()
        return f"not wired (rc={proc.returncode}): {first[0][:120] if first else ''}"
    return (proc.stdout or "").strip().splitlines()[-1][:160] if proc.stdout.strip() else "ok"


def _install_git_hooks(repo_root: Path, env: dict | None = None) -> dict:
    """Install commit-msg + pre-push unless session-start.sh owns them.
    Returns status dict for telemetry."""
    env = os.environ if env is None else env
    if env.get("CLAUDE_CODE_REMOTE") == "true":
        return {"skipped": "cloud session: .claude/hooks/session-start.sh installs git hooks"}
    return {
        "commit_msg": _install_commit_msg_hook(repo_root),
        "prepush": _install_prepush_hook(repo_root),
    }


def _do_init(
    repo_root: Path, marker: Path, *, sid: str, event: str, argv: list[str]
) -> str:
    """執行起手式並寫 marker + heartbeat + telemetry log。

    回傳要給模型的 context（沒事時是空字串）。
    """
    t0 = time.monotonic()
    success, msg = _run_vscode_git_toggle(repo_root)
    hook_status = _install_git_hooks(repo_root)
    duration_ms = (time.monotonic() - t0) * 1000.0
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        status_line = "ok" if success else f"partial: {msg}"
        marker.write_text(
            f"{status_line}\n"
            f"session={sid}\n"
            f"written_at={gl.utc_now_iso()}\n",
            encoding="utf-8",
            newline="\n",
        )
    except OSError as exc:
        # Marker 寫不了也要繼續，但警告
        print(
            f"[session-init] warning: could not write marker {marker}: {exc}",
            file=sys.stderr,
        )
    if not success:
        print(
            f"[session-init] vscode_git_toggle failed: {msg}",
            file=sys.stderr,
        )
    # ⛔ Say it out loud when the pre-push guards did not get installed.
    # Everything else here is telemetry-only on purpose, but this one is
    # different: its failure means the session can push straight to main with
    # nothing watching, and the only other signal is a `make pr-preflight` the
    # session may never run. Measured on a fresh clone where git-lfs owns
    # .git/hooks/pre-push: the installer refused, and not one character reached
    # the session.
    #
    # ⛔ stderr ALONE does not reach the model: a guard that does not block
    # only reaches it through context (the adapter's additionalContext). So
    # return it as context, and print it to stderr for the transcript too.
    warning = ""
    prepush = hook_status.get("prepush", "")
    if prepush and not prepush.startswith("[install_prepush_hook] installed"):
        warning = (
            f"[session-init] ⛔ pre-push guards not installed: {prepush}\n"
            "[session-init]    dev-rule #12 (no direct push to main) has no local "
            "enforcement in this session. Fix: bash scripts/ops/install_prepush_hook.sh"
        )
        print(warning, file=sys.stderr)
    _touch_heartbeat(repo_root)
    gl.append_jsonl(_log_path(), {
        "ts": gl.utc_now_iso(),
        "session_id": sid,
        "marker_digest": marker.name.split(".", 1)[-1],
        "event": event,
        "duration_ms": round(duration_ms, 2),
        "vscode_toggle": "ok" if success else "partial",
        "vscode_msg": msg,
        "marker_path": str(marker),
        "repo_root": str(repo_root),
        "pid": os.getpid(),
        "argv": argv,
        "hook_status": hook_status,
    }, tag=TAG)
    return warning


def handle(call: gl.Call, *, force: bool = False, argv: list[str] | None = None) -> gl.Outcome:
    """Once per session: the chores above. Every later call: one stat."""
    sid = _session_id(call.session_id or None)
    marker = _marker_path(sid)
    if marker.exists() and not force:
        return gl.ALLOW
    warning = _do_init(_find_repo_root(), marker, sid=sid,
                       event=EVENT_FORCE if force else EVENT_INIT, argv=argv or [])
    return gl.Outcome(context=warning)


def _read_log_entries(path: Path) -> list[dict]:
    """Read JSON Lines log (rotated half first), skipping malformed lines."""
    return gl.read_jsonl(path)


def _print_stats(
    *, limit: int, as_json: bool, session_filter: str | None
) -> int:
    """印 telemetry 摘要。"""
    path = _log_path()
    if gl.is_disabled_path(path):
        print("telemetry disabled (VIBE_SESSION_LOG resolves to null sink)")
        return 0
    entries = _read_log_entries(path)
    if session_filter:
        entries = [e for e in entries if e.get("session_id") == session_filter]

    if as_json:
        # 只印 last `limit` 筆 JSON lines
        for entry in entries[-limit:]:
            print(json.dumps(entry, ensure_ascii=False))
        return 0

    print(f"log: {path}")
    try:
        size_bytes = path.stat().st_size if path.exists() else 0
    except OSError:
        size_bytes = 0
    print(f"size: {size_bytes} bytes")

    if not entries:
        print("no events" + (f" for session={session_filter}" if session_filter else ""))
        return 0

    # 統計
    counts: dict[str, int] = {}
    sessions: set[str] = set()
    toggle_counts: dict[str, int] = {}
    total_init_ms = 0.0
    init_count = 0
    for entry in entries:
        ev = entry.get("event", "?")
        counts[ev] = counts.get(ev, 0) + 1
        sid = entry.get("session_id")
        if sid:
            sessions.add(sid)
        tog = entry.get("vscode_toggle", "?")
        toggle_counts[tog] = toggle_counts.get(tog, 0) + 1
        if ev in (EVENT_INIT, EVENT_FORCE):
            init_count += 1
            total_init_ms += float(entry.get("duration_ms") or 0.0)

    count_str = "  ".join(f"{k}={v}" for k, v in sorted(counts.items()))
    toggle_str = "  ".join(f"{k}={v}" for k, v in sorted(toggle_counts.items()))
    print(f"total events: {len(entries)}  ({count_str})")
    print(f"sessions tracked: {len(sessions)}")
    print(f"vscode_toggle: {toggle_str}")
    if init_count:
        avg = total_init_ms / init_count
        print(f"avg init duration: {avg:.1f} ms  (over {init_count} init/force events)")

    n = min(limit, len(entries))
    if n > 0:
        print(f"last {n} events:")
        for entry in entries[-n:]:
            ts = (entry.get("ts") or "")[:19]  # trim sub-second + tz
            ev = entry.get("event", "?")
            sid = (entry.get("session_id") or "")[:12]
            tog = entry.get("vscode_toggle", "?")
            dur = entry.get("duration_ms", 0)
            print(f"  {ts}  {ev:6}  session={sid:12}  toggle={tog:7}  {dur} ms")
    return 0


def main(argv: list[str] | None = None) -> int:
    gl.try_utf8_stdout()
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--force",
        action="store_true",
        help="忽略 marker，重跑起手式",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="印出目前 session 與 marker 狀態後退出",
    )
    parser.add_argument(
        "--stats",
        action="store_true",
        help="印 telemetry log 摘要（counts / sessions / last N events）",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="--stats 顯示的最近事件筆數（預設 10）",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="--stats 改輸出原始 JSON Lines（供 jq pipe）",
    )
    parser.add_argument(
        "--session",
        default=None,
        help="--stats 僅顯示指定 session_id 的事件",
    )
    args = parser.parse_args(argv)

    # --status / --stats 是查詢，不消費 stdin payload（手動偵錯時 stdin
    # 可能是 terminal）；hook 正常路徑才讀 payload 取真實 session_id。
    payload_sid = None if (args.status or args.stats) else _payload_session_id()
    sid = _session_id(payload_sid)
    marker = _marker_path(sid)

    if args.stats:
        return _print_stats(
            limit=args.limit, as_json=args.json, session_filter=args.session
        )

    if args.status:
        state = "present" if marker.exists() else "absent"
        print(f"session_id={sid}")
        print(f"marker={marker} ({state})")
        print(f"log={_log_path()}")
        if marker.exists():
            print("--- marker content ---")
            try:
                # The marker is written as utf-8 (inline in _do_init); reading it
                # with the locale default would raise UnicodeDecodeError on a
                # cp950 host whenever the status line carries CJK or an emoji —
                # and UnicodeDecodeError is a ValueError, so an `except OSError`
                # would NOT catch it. Match the encoding, and widen the guard.
                print(marker.read_text(encoding="utf-8").rstrip())
            except (OSError, UnicodeDecodeError) as exc:
                print(f"(read failed: {exc})")
        return 0

    # argv string for log (filter out None, keep compact)
    logged_argv = list(argv) if argv is not None else list(sys.argv[1:])
    import _claude_code
    outcome = handle(gl.Call(action="", session_id=sid), force=args.force, argv=logged_argv)
    return _claude_code.emit(_claude_code.render(_claude_code.EVENT_PRE_TOOL_USE, [outcome]))


if __name__ == "__main__":
    _lib_exitcodes.run(main)
