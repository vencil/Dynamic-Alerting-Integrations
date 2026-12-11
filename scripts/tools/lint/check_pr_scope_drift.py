#!/usr/bin/env python3
"""PR scope drift 偵測（pr-preflight 級）。

設計動機——PR #39/#40 踩坑：merge 後才發現 CLAUDE.md 計數沒 bump、
有未 commit 的 playbook LL 更新散在工作目錄，被迫另開 mini-PR 處理
瑣碎 drift。單次 gh pr create + CI rerun + review round-trip 的成本
遠高於「把相關 drift 塞進同一 commit」的邊界風險。

本 hook 在 `make pr-preflight` 時強制執行，硬性 fail 以下任一：

1. **Tool map drift** — `generate_tool_map.py --check` 不通過。典型肇因：
   新增 / 移除 `scripts/tools/**/*.py` 但 `docs/internal/tool-map.md`
   未重新產生（並連帶 CLAUDE.md「N 個 Python 工具」計數漂移）。
2. **Working-tree dirty** — 準備 merge 的 branch 工作目錄含 unstaged
   或 uncommitted staged 修改。典型肇因：session 中邊做邊改 playbook /
   CLAUDE.md 但忘記 git add 進本次 commit。

Exit:
  0 = 通過
  1 = 偵測到 drift

說明：本 hook **刻意保守**，只報告高信號項，避免 false-positive 被繞過。
新增 drift 項目時先把訊號量測明確再加入。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)


def find_repo_root() -> Path:
    current = Path.cwd()
    for parent in [current, *current.parents]:
        if (parent / ".git").exists():
            return parent
    return Path(__file__).resolve().parent.parent.parent.parent


def run(cmd: list[str], cwd: Path) -> tuple[int, str, str]:
    """Run a subprocess, return (exit, stdout, stderr).

    Decodes with errors="replace" — git's localized stderr may contain
    Windows codepage bytes (e.g. 0x93 from cp1252) that would otherwise
    crash this orchestrator with a UnicodeDecodeError.
    """
    proc = subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=60,
    )
    return proc.returncode, proc.stdout, proc.stderr


def check_tool_map(repo: Path) -> tuple[bool, str]:
    """Return (ok, message).

    generate_tool_map.py --check prints a clear "outdated" line and is tightly
    scoped to scripts/tools/**/*.py vs docs/internal/tool-map.md consistency.
    The child exits 1 on drift; we ALSO parse stdout for the "outdated"
    sentinel so a drift is distinguished from a crash (a Traceback also
    yields a non-zero exit) and attributed to the right lang file.

    We pass `-X utf8` to the child so it inherits PEP 540 UTF-8 mode — the
    script prints emoji (✅ / ❌) and would otherwise crash on Windows
    cp950/cp932 consoles. generate_tool_map.py also self-defends via
    `sys.stdout.reconfigure()`, but `-X utf8` here is belt-and-suspenders
    and matches the pattern used by `.pre-commit-config.yaml` for its
    Python hooks.

    Crash-vs-drift disambiguation: a UnicodeEncodeError / Traceback / bare
    SystemExit in stderr means the generator itself crashed rather than
    finding a drift — we surface that distinction so the caller does not
    waste time investigating a phantom `tool-map.md` diff.
    """
    # Use sys.executable rather than bare "python3" — on Windows hosts the
    # MS Store Python stub at %LOCALAPPDATA%\Microsoft\WindowsApps\python3.exe
    # passes CreateProcess lookup but exits 49 with "Python was not found".
    # See windows-mcp-playbook trap #63.
    rc, stdout, stderr = run(
        [sys.executable, "-X", "utf8", "scripts/tools/dx/generate_tool_map.py", "--check", "--lang", "all"],
        repo,
    )
    combined = (stdout + stderr).strip()

    # Crash signatures take precedence — if the generator exploded, mark as
    # a distinct failure mode rather than reporting "drift". This avoids the
    # diagnostic-misdirection we hit in the PR #46 smoke test.
    #
    # ⛔ The signature is a Traceback (or an exit code outside the tool's
    # 0/1 contract), NOT an exception NAME in stderr. Since #1542 the
    # generator prints `WARNING: <file> unreadable (UnicodeDecodeError: …)`
    # and keeps going — a handled condition, and its verdict is on stdout.
    # Matching the name here turned that handled warning back into the
    # phantom "crashed" verdict this branch exists to prevent (blind review).
    if "Traceback" in stderr or rc not in (0, 1):
        last_err = stderr.strip().splitlines()[-1] if stderr.strip() else "(no stderr)"
        # rc 2 with no Traceback is the tool REFUSING (EXIT_CALLER_ERROR:
        # argparse, an unreadable CLAUDE.md version anchor) — not a crash;
        # either way it is not drift, and the stderr line is the reason.
        if "Traceback" in stderr:
            return False, f"tool-map generator crashed: {last_err}"
        return False, f"tool-map generator refused (rc {rc}): {last_err}"

    if rc == 0 and "outdated" not in combined.lower():
        return True, "tool-map --check: PASS"
    # The verdict (and its `Run with --generate --lang …` hint) is the last
    # STDOUT line; stderr may carry warnings that would otherwise bury it.
    verdict_src = stdout.strip() or stderr.strip()
    last = verdict_src.splitlines()[-1] if verdict_src else "(no output)"
    return False, f"tool-map drift: {last}"


def check_working_tree_clean(repo: Path) -> tuple[bool, str]:
    """Both `git diff --quiet` (unstaged) and `git diff --cached --quiet` (staged)
    must return 0. Untracked files are NOT checked here — they're handled by the
    author's own discretion (adopt or delete).
    """
    rc_unstaged, _, _ = run(["git", "diff", "--quiet"], repo)
    rc_staged, _, _ = run(["git", "diff", "--cached", "--quiet"], repo)
    if rc_unstaged == 0 and rc_staged == 0:
        return True, "working-tree clean (no unstaged / uncommitted staged)"

    rc, stdout, _ = run(["git", "status", "--short"], repo)
    lines = [ln for ln in stdout.splitlines() if ln and not ln.startswith("??")]
    preview = "\n".join("    " + ln for ln in lines[:15])
    return False, (
        "working-tree has uncommitted changes (should be in this PR or reverted):\n"
        + preview
    )


def main() -> int:
    parser = ToolArgumentParser(
        description="Fail on PR-level drift (tool-map outdated or working-tree dirty)."
    )
    parser.parse_args()  # no flags — just enforce unknown-arg rejection
    repo = find_repo_root()
    print("[check_pr_scope_drift] scanning for PR-level drift signals...\n")

    checks = [
        ("tool-map", check_tool_map(repo)),
        ("working-tree", check_working_tree_clean(repo)),
    ]

    failed = [name for name, (ok, _) in checks if not ok]
    for name, (ok, msg) in checks:
        prefix = "  PASS" if ok else "  FAIL"
        print(f"{prefix}  [{name}] {msg}")

    print()
    if failed:
        print(
            "[check_pr_scope_drift] FAIL: "
            + ", ".join(failed)
            + "\n\n  Either fold the drift into this PR's commit, or revert it.\n"
              "  Do NOT open a follow-up mini-PR unless the drift is genuinely\n"
              "  out of scope (use your judgement, then justify in PR body).",
            file=sys.stderr,
        )
        return EXIT_VIOLATION
    print("[check_pr_scope_drift] PASS")
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
