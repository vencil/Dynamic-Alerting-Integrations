---
section: Fixed
topic: da-tools
issues: [4479]
created: 2026-12-03T02:40:21+00:00
---
- **metric-dictionary 的 `golden_rule` 必須讀字典鍵，`rule_pack` 必須是它所在的 pack（da-tools；[#4479](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4479)）**：`migrate-rule` 遇到只讀一個指標、且字典有該指標 `golden_rule` 的告警時不遷移，改叫使用者靠那條黃金規則。字典有 7 條的 `golden_rule` 不讀字典鍵，這類告警因此被丟掉，指向一條不看該指標的規則；`check_metric_dictionary` 只發 `stale-entry` 警告，`--ci` 放行。現在兩項都是 error：鍵必須是黃金規則在自己 pack 檔裡（直接或經同檔的 recording rule）讀的、落在該 pack `metric_prefixes` 下的 exporter 指標——也就是 Exporter Capture 對真實輸出核對的那些讀取，所以 #4451 在 capture 端另核字典鍵的那段已刪除。7 條的處置：`mongodb_ss_opcounters`、`db2_connections_active` 改為黃金規則實際讀的 `mongodb_op_counters_total`、`db2_connections_current`；其餘 5 條刪除——`kafka_consumergroup_lag`、`rabbitmq_queue_messages` 的黃金規則讀的名稱已有條目，`elasticsearch_filesystem_data_free_bytes`、`db2_log_usage_percent`、`db2_bufferpool_hit_ratio` 的黃金規則讀的是比值，只讀其中一個分量的告警（例如絕對位元組門檻）不由它涵蓋。讀被刪名稱的告警，現在照常遷移。
