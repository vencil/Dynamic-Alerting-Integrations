---
section: Changed
topic: docs
issues: [5182]
created: 2026-12-25T14:00:00+00:00
---
- **共用資料庫分區的 ADR 只留決定與理由，規格搬到〈共用資料庫分區移轉規格〉（docs；[#5182](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5182)）**：`_partition_owners` 的欄位與錯誤條件、`db_name` 的取值、join 的運算式、四條告警的條件與豁免，改寫在 `docs/design/shared-database-partitions.md`，節號與 [ADR-110](docs/adr/110-the-owner-of-a-shared-database-hands-its-partitions-to-other-tenants.md) 決策的項次相同；〈Config-Driven 架構設計〉裡重複的長條列縮成摘要。沒有改任何行為。
