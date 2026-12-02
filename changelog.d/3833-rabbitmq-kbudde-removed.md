---
section: Removed
topic: rule-packs
issues: [3833]
created: 2026-12-02T15:09:04+00:00
---
- **⚠️ breaking：RabbitMQ pack 不再支援 kbudde/rabbitmq_exporter（rule-packs；[#3833](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3833)）**：上游已 EOL、只支援 RabbitMQ 3。pack 只讀內建 `rabbitmq_prometheus` plugin 的名稱，並由 CI 對釘住的 `rabbitmq` 4.4.1 核對；`rabbitmq_up`、`rabbitmq_node_mem_used`／`_limit`、`rabbitmq_node_mem_alarm`、`rabbitmq_node_disk_free_alarm` 不再被讀（presence 只剩 `rabbitmq_identity_info`），metric-dictionary 的這三個 kbudde 條目也移除。遷移：在 broker 啟用 `rabbitmq_prometheus` plugin（RabbitMQ 3.8 起內建），抓 15692 port 的 `/metrics`。
