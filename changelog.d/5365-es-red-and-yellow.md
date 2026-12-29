---
section: Fixed
topic: rule-packs
issues: [5365]
breaking: false
created: 2026-12-29T22:16:00+00:00
---
- **同租戶一套 Elasticsearch red、一套 yellow 時會告警（規則包）**：兩套在同一個 `da_cluster` 時，叢集狀態原本用相加計算，得到的值兩條告警都不認，`ElasticsearchClusterRed`（critical）因此不響。現在取最嚴重的一套，會響 `ElasticsearchClusterRed`。
