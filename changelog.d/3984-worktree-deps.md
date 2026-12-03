---
section: Added
topic: dx
issues: [3984]
created: 2026-12-03T17:43:44+00:00
---
- **`make worktree-deps`：worktree 的 npm 依賴一步到位（[#3984](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3984)）**：`git worktree add` 出來的樹沒有 `tools/portal` 與 `tests/e2e` 的 `node_modules`，第一次 `make pr-preflight` 必在 `jsx-syntax-check` 與 `playwright-lint` 紅。新目標逐一檢查：已是最新就跳過；主 checkout 的 `package-lock.json` 逐位元組相同且已安裝時以硬連結（`cp -al`）取用，不重新下載；否則跑 `npm ci`，失敗時點名目錄並以非零結束。兩支 hook 的錯誤訊息改為指向這個目標。
