---
section: Changed
topic: docs
issues: [5182]
created: 2026-12-25T13:20:00+00:00
---
- **切片決策的 ADR 只留決定與理由，規格搬到〈conf.d 切片規格〉（docs；[#5182](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5182)）**：切分算法、路徑編碼規則、回收用的權限、告警處理與手動清理，改寫在 `docs/design/conf-d-configmap-shards.md`，節號與 [ADR-207](docs/adr/207-configuration-split-into-immutable-configmaps.md) 決策的項次相同。告警 `ConfigShardsNotOwned` 的 `runbook_url` 改指新頁。沒有改任何行為。
