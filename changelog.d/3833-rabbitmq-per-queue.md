---
section: Changed
topic: rule-packs
issues: [3833]
breaking: true
created: 2026-12-02T15:09:04+00:00
---
- **⚠️ breaking：RabbitMQ 佇列類告警只讀逐佇列序列，租戶須開 `prometheus.return_per_object_metrics = true`（rule-packs；[#3833](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3833)）**：plugin 預設的 `/metrics` 把同名的佇列指標加總成整個節點一條；規則改選 `{queue!=""}`，沒開這行設定時 `RabbitMQHighQueueDepth`、`RabbitMQHighUnackedMessages` 沒有資料，不會悄悄改成節點合計。threshold registry 新增 `config:`（伺服器設定檔必須有的行），rule pack 檔頭與 ALERT-REFERENCE 由它列出這行。
