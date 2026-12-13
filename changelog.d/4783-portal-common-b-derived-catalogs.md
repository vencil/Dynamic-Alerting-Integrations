---
section: Fixed
topic: portal
issues: [4783]
created: 2026-12-13T10:39:11+00:00
---
- **portal 的 Rule Pack 清單與閾值鍵改由平台資料推導，範例不再教不存在的鍵（da-portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：CI/CD 與部署設定精靈的 Rule Pack 清單、Schema Explorer 的閾值鍵與 pack 篩選，改由 platform-data 推導（離線時用同一份生成的 fallback），新增的 pack 或鍵會自動出現。Schema Explorer 原本列的 `mariadb_connections_warning`、`node_disk_usage_warning` 等十多個鍵、Config Diff 與 YAML Playground 範例裡的 `pg_cache_hit_ratio`、`redis_memory`、`kafka_lag` 等都沒有讀取端，已換成平台實際讀的鍵；範例的 `_routing` 也改成 exporter 讀的 receiver 物件。
