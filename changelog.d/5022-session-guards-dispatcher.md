---
section: Changed
topic: dx
issues: [5022]
created: 2026-12-19T14:55:58+00:00
---
- **Claude Code session guard 改由單一 dispatcher 執行（[#5022](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5022)）**：`.claude/settings.json` 只接一個 PreToolUse 與一個 Stop 入口，guard 清單以 `scripts/session-guards/_registry.py` 為準，判斷邏輯與 Claude 專屬的 payload／輸出格式分開。`sed -i` 攔截改為逐段解析指令，涵蓋相對路徑、`cd`、`xargs`、`perl -pi`，不再誤擋只是引用該字樣的指令；`git_check_lock.sh --check-head` 在 linked worktree 也能抓到損壞的 HEAD，並與 `vscode_git_toggle.py` 一起移到 `scripts/ops/`。`permissions.allow` 重建為精簡唯讀清單；本機 log 加上大小上限，移除沒有讀者的 `stop-evidence.log`。
