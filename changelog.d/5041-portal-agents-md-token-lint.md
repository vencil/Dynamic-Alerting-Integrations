---
section: Changed
topic: dx
issues: [5041]
created: 2026-12-20T11:00:00+08:00
---
- **portal 的 agent 指引改為各家共用的 `tools/portal/AGENTS.md`；未定義 token 的檢查涵蓋 portal 原始碼（dx；[#5041](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5041)）**：內容從 `tools/portal/CLAUDE.md` 搬到同目錄 `AGENTS.md`，`CLAUDE.md` 只剩一行 `@AGENTS.md` 匯入（與根目錄同一個做法，測試改為逐一檢查 repo 內每個 `CLAUDE.md`）；新增「設計 token」一節指向 `design-tokens.css` 與擋它的 lint，路徑對照表的 portal 列加讀 `design-system-guide.md` 的 TL;DR。`check_undefined_tokens`（pre-commit `undefined-tokens-check`）原本只掃 `docs/`，portal JSX 自 TRK-230 搬到 `tools/portal/src` 後就沒被檢查過；現在預設掃描與 hook 觸發範圍都包含 `tools/portal/src`（目前 0 筆違規）。
