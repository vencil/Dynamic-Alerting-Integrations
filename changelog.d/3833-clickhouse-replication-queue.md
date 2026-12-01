---
section: Fixed
topic: rule-packs
issues: [3833]
created: 2026-12-01T16:00:00+00:00
---
- **ClickHouse 的複寫佇列告警從來不會觸發（rule-packs；[#3833](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3833)）**：`tenant:clickhouse_replication_queue:max` 讀的 `ClickHouseMetrics_ReplicatedSendQueueSize`／`ReplicatedFetchQueueSize`，ClickHouse 根本不輸出（以 25.8.33.6 的 `/metrics` 實測），所以 `ClickHouseReplicationLag` 不論佇列多深都不會響。改讀 `ClickHouseAsyncMetrics_ReplicasMaxQueueSize`：各 Replicated 表中最長的待處理佇列（get、merge 等操作數），與 `clickhouse_replication_queue` 閾值的意思一致；取最大而非加總（`ReplicasSumQueueSize`），是因為加總會隨表的數量變大，同一個閾值就得跟著 schema 大小調。這個閾值沒有平台值，只有自己設了的租戶會開始收到這條告警。ClickHouse pack 也改由 CI 拿釘住版本的 `clickhouse/clickhouse-server` 映像核對：映像本身就是伺服器，registry 條目不寫 `server:`，以 `-- --prometheus.endpoint=/metrics --prometheus.port=9363` 打開內建 endpoint——這也是租戶要做的設定（或在 config.d 寫同樣兩項）。
