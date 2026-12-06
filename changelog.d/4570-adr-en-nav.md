---
section: Fixed
topic: docs
issues: [4570]
created: 2026-12-06T15:00:00+00:00
---
- **英文版文件站的 ADR 導覽改顯示英文標題（[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）**：原本只有 ADR-041、042 有英文 nav 標籤，ADR-006 至 040 在英文站顯示中文。現在 `mkdocs.yml` 的 ADR nav 與英文 `nav_translations` 都由 `make adr-index` 從各 ADR 的 frontmatter `title` 產生（英文取 `.en.md`；沒有英文版的 ADR 維持中文標籤，與它的頁面一致），`adr-index-check` 在兩者過期時擋下。nav 標籤因此改成完整標題，中文站的 ADR-001 至 005 也改顯示中文標題。
