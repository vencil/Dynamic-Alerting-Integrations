---
section: Changed
topic: rule-packs
issues: [3979]
created: 2026-12-11T15:00:00+00:00
---
- **Kafka 的 under-replicated partitions 告警改成持續 5 分鐘才響（rule-packs；[#3979](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3979)）**：`KafkaUnderReplicatedPartitions` 與 `KafkaUnderReplicatedPartitionsCritical` 的 `for:` 由 30 秒改為 5 分鐘。broker 重啟時，它上面的 partition 會全部複製不足，持續的時間約為停機時間再加 25 秒（以 registry 釘住的 Kafka 與 kafka-exporter 映像實測），所以 30 秒在一般的滾動重啟中就會響。5 分鐘與 Grafana Labs、Redpanda 出貨的值相同，每個 broker 停機約 4.5 分鐘以內的重啟不會觸發。⚠️ 代價是真正的複製不足要晚約 4.5 分鐘才告警。單一 broker 停機超過約 4.5 分鐘的重啟仍會觸發，所以 `kafka_under_replicated_partitions` 仍標為尚未量測（實際部署一次停機多久還沒量）。
