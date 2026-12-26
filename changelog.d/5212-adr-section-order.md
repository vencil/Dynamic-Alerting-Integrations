---
section: Changed
topic: docs
issues: [5212]
created: 2026-12-25T18:00:00+00:00
---
- **全部 ADR 用同一個章節順序（docs；[#5212](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5212)）**：狀態 → 決策摘要 → 背景 → 決策 → 後果與已知限制 → 考慮過的替代方案 → 相關，中英兩份的節名也統一；規則見 [ADR README](docs/adr/README.md)。`adr-index-check` 擋下順序或節名不同的 ADR，`make adr-new` 的骨架照同一份順序產生。決定的內容沒有改；連到英文版〈Context〉等舊節名錨點的外部連結會失效。
