---
section: Changed
topic: dx
issues: [5041]
created: 2026-12-20T10:00:00+08:00
---
- **AI 檔不再寫版號與計數（dx；[#5041](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5041)）**：`AGENTS.md` 拿掉平台版號句與 pre-commit 計數句：計數句搬到 `docs/internal/dev-rules.md`，仍由 `make sync-counts` 維護；版號掃描不再讀 `AGENTS.md`／`CLAUDE.md`。發版、加 hook 都不必再改 AI 檔；`NN-doc-as-code` 與 `dev-rules.md` §4 改為只在 agent 工作方式改變時才動 `AGENTS.md`。
