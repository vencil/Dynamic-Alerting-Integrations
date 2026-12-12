---
section: Changed
topic: rule-packs
issues: [3979]
created: 2026-12-11T15:00:00+00:00
---
- **Kafka 的 under-replicated partitions 告警改成持續 5 分鐘才響（rule-packs；[#3979](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3979)）**：`KafkaUnderReplicatedPartitions` 與 `KafkaUnderReplicatedPartitionsCritical` 的 `for:` 由 30 秒改為 5 分鐘（與 Grafana Labs、Redpanda 出貨的值相同）。broker 重啟時，它上面的 partition 會全部暫時複製不足，30 秒在一般的滾動重啟中就會響。滾動重啟要等複製不足回到 0、被取樣到之後才換下一台，否則告警看的租戶層加總不會歸零，等待時間會跨 broker 累計。⚠️ 代價是真正的複製不足要晚約 4.5 分鐘才告警；單一 broker 停機較久的重啟仍會觸發。`kafka_under_replicated_partitions` 不再標為尚未量測：重啟不誤響所需的長度依部署而定，沒有可量出的單一值；值 0 改登記共識依據（Google Cloud、Grafana Labs、Redpanda、Confluent、Strimzi 都在 `> 0` 告警），仍是 `arming: operator` 的候選，是否預設出貨另行決定。
