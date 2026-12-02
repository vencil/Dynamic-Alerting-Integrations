---
section: Changed
topic: rule-packs
issues: [3833]
created: 2026-12-02T15:09:04+00:00
---
- **⚠️ breaking：RabbitMQ 佇列類告警只讀逐佇列序列，租戶須開 `prometheus.return_per_object_metrics = true`（rule-packs；[#3833](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3833)）**：plugin 預設的 `/metrics` 把同名的佇列指標加總成整個節點一條；規則改選 `{queue!=""}`，沒開這行設定時 `RabbitMQHighQueueDepth`、`RabbitMQHighUnackedMessages`、`RabbitMQLowConsumers` 沒有資料，不會悄悄改成節點合計。`RabbitMQLowConsumers` 改看 consumer 最少的佇列（recording rule `tenant:rabbitmq_consumers:max` 改名 `tenant:rabbitmq_consumers:min`）：先前看最多的那個，一個健康佇列就蓋掉沒有 consumer 的佇列；寫了 `rabbitmq_consumers` 的租戶，現在任何一個 consumer 數低於門檻的佇列都會觸發，dead-letter 佇列與還沒人訂閱的佇列也算在內。threshold registry 新增 `config:`（伺服器設定檔必須有的行），rule pack 檔頭與 ALERT-REFERENCE 由它列出這行。
