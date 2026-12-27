---
section: Removed
topic: repo-layout
issues: [5021]
breaking: false
created: 2026-12-25T17:30:00+08:00
---
- **刪除沒有人用的工具與文件片段，守衛改成「有測試不算有人用」（dx；[#5021](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5021)）**：移除 `coverage_gap_analysis.py`、`list_subprocess_only_modules.py`、`bump_playbook_versions.py`、沒有頁面嵌入的 `docs/includes/` 片段（三態說明、規則包統計）與已歸檔的 token 遷移說明。`orphan-lint-check` 不再把測試當成使用者，`orphan-doc-check` 會抓沒有頁面嵌入的片段；只給人手動跑的工具要在 `lint-exemptions.toml` 寫明理由。README 目錄表補齊所有頂層目錄，並由測試比對。
