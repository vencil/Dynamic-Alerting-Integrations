---
name: vibe-workflow
description: Vibe session 起手式、7 個常踩坑與從改動到 PR 的標準流程。Use at session start (first Bash/Edit/Write) or on FUSE phantom lock / stale index.lock / docker exec 無輸出 / port-forward residue / ad-hoc script rejection / commit 亂碼 / win-commit。SKIP for 與 Vibe dev loop 無關的純程式問題。
---
<!-- 此檔為產生物，來源 .agents/skills/vibe-workflow/SKILL.md —— 請改那份 SSOT，再跑 `make agent-adapters`；不要直接編輯這份複本。 -->

# vibe-workflow

## 起手式

起手式、主路徑與 hook 檢查一律照 [AGENTS.md](../../../AGENTS.md) 與 [CLAUDE.md §起手式](../../../CLAUDE.md)，本檔不重述。本機 session 的 PreToolUse hook 第一次 `Bash`/`Write`/`Edit` 時跑 `session-init.py`（關 VS Code Git 背景操作、寫 session marker `/tmp/vibe-session-init.<hash>`；session 以 hook payload 的 `session_id` 區分，hook 環境不注入 `CLAUDE_SESSION_ID`）。原理見 [windows-mcp-playbook §FUSE Phantom Lock 防治](../../../docs/internal/windows-mcp-playbook.md#fuse-phantom-lock-防治)。

- 手動觸發／偵錯：`bash scripts/session-guards/run-hooks.sh session-init.py --status`（另有 `--force`、`--stats`）
- Telemetry：`~/.cache/vibe/session-init.log`（Windows：`%LOCALAPPDATA%\vibe\session-init.log`）；`VIBE_SESSION_LOG=/dev/null` 停用
- Session 結束：`make session-cleanup`

## 七個坑與救援指令

1. ⛔ **`sed -i`**（規則見 AGENTS.md `NN-no-sed-i`）— 批次替換走 pipe：`sed '...' < file > file.tmp && mv file.tmp file`。機械擋的涵蓋範圍見 [`hook-vs-skill-coverage.md`](../../../docs/internal/hook-vs-skill-coverage.md)。
2. **FUSE phantom lock** → `make git-preflight` 列出鎖（只列不刪；確認沒有 git 在用再手動刪）；頑強殘影 `make fuse-reset`（Level 1+3 自動；Level 2/4/5 見 [windows-mcp-playbook §修復層 B](../../../docs/internal/windows-mcp-playbook.md#修復層-bfuse-cache-重建level-1--5)）；反覆卡住走 Windows 逃生門（[§修復層 C](../../../docs/internal/windows-mcp-playbook.md#修復層-cwindows-原生-git-fallbackfuse-側卡死時的備援路徑)）。
   ⛔ 不要用 FUSE temp index（`GIT_INDEX_FILE=/tmp/xxx`）commit：FUSE 側 `.git/index` 永遠 stale，`commit-tree` 產出的 tree 不含修改。git add/commit/push 從 Windows 側執行：`make win-commit MSG=_msg.txt FILES="a b"`。
3. **docker exec stdout 為空** → 重導向 `> /workspaces/.../_out.txt 2>&1` 再 `cat`，或 `make dc-run CMD="..."`（[§核心原則](../../../docs/internal/windows-mcp-playbook.md)）。
4. **pre-commit 中斷留下 .git lock** → `make git-lock` 列出鎖，確認沒有 git 在用後手動 `rm -f`，不要 `--no-verify`。
5. **port-forward 殘留佔用端口** → `pkill -f "port-forward.*prometheus"` 或 `make session-cleanup`。
6. ⛔ **不寫 `_foo.bat` / `_p*_commit.ps1` throw-away script** — `check_ad_hoc_git_scripts` 會擋。GitHub CLI 用 `scripts/ops/win_gh.bat`（`pr-checks`/`pr-view`/`pr-create`/`run-view`/`run-log`/`raw`），git 用 `scripts/ops/win_git_escape.bat`（`status`/`add`/`commit-file`/`push`/`preflight`）；缺子命令就擴充 wrapper（[LL #54](../../../docs/internal/windows-mcp-playbook.md#已知陷阱速查)）。
7. **UTF-8 commit message 亂碼**（cmd.exe codepage）→ `make win-commit` 或 `python scripts/ops/commit_helper.py commit-file <msg>`（[LL #46](../../../docs/internal/windows-mcp-playbook.md#已知陷阱速查)）。

## 從改動到 PR

1. 依任務類型讀對應 Playbook（`vibe-playbook-nav`）。
2. 改碼 → Go test / Python test → 場景驗證（`make dc-*`）。
3. 效能相關變更跑完整 benchmark（idle + routing + Go micro-bench），記到 changelog（`changelog.d/` 片段）與 architecture docs。
4. 文件同步：`make version-check` 只檢查；要更新計數跑 `make sync-counts`（`make bump-docs` 是版號 bump，不做計數）。沒有 pre-commit hook 跑 bump_docs：Doc-as-Code #4 靠自覺＋`make pre-tag`。
5. `git commit`（FUSE 卡住時 `make win-commit`）。
6. `make pr-preflight` → `gh pr create`（marker 規則見 AGENTS.md）。
7. 新陷阱回寫對應 Playbook；跨 session 高頻才升到 CLAUDE.md 或本 skill。
