---
section: Removed
topic: rule-packs
issues: [5089]
breaking: true
created: 2026-12-23T00:00:02+00:00
---
- **⚠️ breaking：移除 `RabbitMQLowConsumers` 與門檻鍵 `rabbitmq_consumers`（[#5089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5089)）**：這條告警比的是整個租戶一個數字，分不出「該有消費者的佇列沒有消費者」與本來就沒有消費者的佇列（例如 dead-letter）。改用自訂告警指名佇列：`recipe: threshold`、`metric: rabbitmq_queue_consumers`、`selectors: {vhost: <vhost>, queue: <佇列名>}`、`op: "<"`，完整範例在 `docs/getting-started/for-tenants.md`。租戶檔裡的 `rabbitmq_consumers` 請刪除，留著會被檢查判為已退役的鍵。內建預設值表換成 2be51b7de5d9：threshold-exporter、tenant-api 與 platform 規則包要一起升級，否則 `BuiltinDefaultsDigestMismatch` 會響。Alertmanager 裡指名 `RabbitMQLowConsumers` 的路由、silence 與 inhibit 規則要移除或改接：自訂告警的名稱是 `Custom_` 開頭，以標籤 `name`（宣告裡的名稱）比對最穩。recording rule `tenant:rabbitmq_consumers:max`、`tenant:alert_threshold:rabbitmq_consumers` 一併移除。
