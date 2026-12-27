---
section: Changed
topic: rule-packs
issues: [4719]
breaking: true
created: 2026-12-12T14:00:00+00:00
---
- **⚠️ breaking：Kafka 的 under-replicated partitions 與 MongoDB 複寫延遲改為預設啟用（[#4719](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4719)）**：讀取端的內建層現在給 `kafka_under_replicated_partitions` 平台值 0、`mongodb_replication_lag` 平台值 10（秒），部署了對應 rule pack、有 exporter 指標的租戶不必設定就會收到 `KafkaUnderReplicatedPartitions`（> 0 持續 5 分鐘）與 `MongoDBReplicationLag`（> 10 秒持續 2 分鐘）的 warning；它們的 `_critical` 照舊不給平台值。**誰會新收到告警**：kafka_exporter 以「ISR 少於 replicas」計算，partition reassignment 期間正在加入的 replica 也算進去（broker 自己的 JMX 不算），所以超過 5 分鐘的 reassignment 會響，滾動重啟沒等複製不足歸零就換下一台也會響——這兩種情況請開維護模式。只設了 `_critical` 且值不高於平台值（Kafka 0、MongoDB 10）的租戶，warning 會高於或等於 critical，`validate-config` 會指出。要少收 warning 可把該 key 調高，但須低於自己的 `_critical`（否則 `validate-config` 報 tier inversion）；設為 `"disable"` 會連 `_critical` 一起停掉，只想停 warning 通知請在路由篩掉。升級前可對自己的 Prometheus 重播，看多少樣本點超過這個值：`da-tools backtest --tenant <id> --metric <key> --new-value <值> --prometheus <url>`（近似值：不模擬 `for:` 與維護期）。`jvm_gc_time_percent` 維持不出貨預設值。本版內建表摘要 `14cb7cef7df9`。
