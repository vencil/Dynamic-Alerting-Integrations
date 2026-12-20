---
section: Changed
topic: dx
issues: [5041]
created: 2026-12-20T10:00:00+08:00
---
- **平台版號正本改為 `mkdocs.yml` 的 `extra.platform_version`，AI 檔不再寫版號與計數（dx；[#5041](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5041)）**：`_lib_versions.read_platform_version()` 改讀 `mkdocs.yml` 頂層 `extra:` 區塊的 `platform_version`（只認頂層區塊、值須在同一行），`check_frontmatter_versions`、`validate_docs_versions`、`check_playbook_freshness`、`add_frontmatter`、doc-map／tool-map 與 `bump_docs` 都走同一支讀取器。`AGENTS.md` 拿掉平台版號句與 pre-commit 計數句：計數句搬到 `docs/internal/dev-rules.md`，仍由 `make sync-counts` 維護；版號掃描不再讀 `AGENTS.md`／`CLAUDE.md`。發版、加 hook 都不必再改 AI 檔；`NN-doc-as-code` 與 `dev-rules.md` §4 改為只在 agent 工作方式改變時才動 `AGENTS.md`。
