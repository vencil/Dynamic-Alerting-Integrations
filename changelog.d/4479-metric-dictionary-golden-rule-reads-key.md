---
section: Fixed
topic: da-tools
issues: [4479]
created: 2026-12-03T02:40:21+00:00
---
- **metric-dictionary 的 `golden_rule` 必須讀字典鍵，`rule_pack` 必須是它所在的 pack（da-tools；[#4479](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4479)）**：`migrate-rule` 遇到只讀一個指標、且字典有該指標 `golden_rule` 的告警時不遷移，改叫使用者靠那條黃金規則。字典有 7 條的 `golden_rule` 不讀字典鍵，這類告警因此被丟掉，指向一條不看該指標的規則；`check_metric_dictionary` 只發 `stale-entry` 警告，`--ci` 放行。現在兩項都是 error，經 recording rule 間接讀也算。7 條的處置：`kafka_consumergroup_lag`、`rabbitmq_queue_messages`、`db2_bufferpool_hit_ratio` 刪除（前兩者的黃金規則讀的名稱已有條目；後者的規則讀兩個 counter 的比值，只讀其中一個的告警不是 hit ratio 告警）；`mongodb_ss_opcounters`、`elasticsearch_filesystem_data_free_bytes`、`db2_connections_active`、`db2_log_usage_percent` 改為黃金規則實際讀的 `mongodb_op_counters_total`、`elasticsearch_filesystem_data_available_bytes`、`db2_connections_current`、`db2_log_used_bytes`。讀刪除那三個名稱的告警，現在照常遷移。
