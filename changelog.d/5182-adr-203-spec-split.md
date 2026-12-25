---
section: Changed
topic: docs
issues: [5182]
created: 2026-12-25T13:00:00+00:00
---
- **ADR-203 只留決定與理由，規格搬到〈conf.d 讀寫規格〉（docs；[#5182](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5182)）**：解析結果 JSON 的欄位、讀不了的寫法、tenant-api 寫入驗證的流程、錯誤碼與上限，改寫在 `docs/design/conf-d-reading-and-writing.md`，節號與 ADR-203 相同；ADR 的節號不變，程式註解裡既有的節號引用照樣成立。告警 `GeneratorJudgementMemoryNearLimit` 的 `runbook_url` 改指新頁。沒有改任何行為。
