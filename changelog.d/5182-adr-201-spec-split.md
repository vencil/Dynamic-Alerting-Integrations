---
section: Changed
topic: docs
issues: [5182]
created: 2026-12-25T16:30:00+00:00
---
- **conf.d 繼承的 ADR 只留決定與理由，規格搬到〈conf.d 繼承與合併規格〉（docs；[#5182](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5182)）**：`null` 與 `"disable"` 的對照表、頂層鍵的讀取端、雙雜湊算法、路由限制、內建層的寫法與版本落差，改寫在 `docs/design/conf-d-inheritance.md`，節號與 [ADR-201](docs/adr/201-conf-d-defaults-are-inherited-level-by-level.md) 相同；五條告警的 `runbook_url` 改指該頁。同時更正〈Config-Driven 架構設計〉兩處過時敘述：`merged_hash` 每個閾值只算勝出的那一層，`describe_tenant` 的 `effective_config` 與 `da-guard effective` 給該租戶的設定相同。沒有改任何行為。
