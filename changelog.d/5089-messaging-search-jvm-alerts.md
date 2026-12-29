---
section: Added
topic: rule-packs
issues: [5089]
breaking: true
created: 2026-12-22T00:00:01+00:00
---
- **⚠️ breaking：Elasticsearch、ClickHouse、Kafka、RabbitMQ、JVM、Nginx 新增 20 條告警，Kafka 消費落後改成每個 consumer group 一條（[#5089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5089)）**：清單見 `rule-packs/ALERT-REFERENCE.md`。**升級後會新收到告警**，critical 有 `ElasticsearchAllDown`、`ClickHouseReadonlyReplica`、`ClickHouseReplicatedDataLoss`、`KafkaOfflinePartitions`、`RabbitMQPeerUnreachable`、`NginxAllDown`。`KafkaHighConsumerLag` 與 `…Critical` 多了 `consumergroup` 標籤：依舊標籤集合寫的 silence 或路由要核對。`clickhouse_disk_usage_percent`、`es_data_nodes`（每套叢集最少的 data node 數）要租戶寫門檻值才會響。Micrometer 要註冊 `JvmThreadDeadlockMetrics`、`FileDescriptorMetrics` 才有死結與檔案描述元告警。內建預設值表換新（摘要 `c02693024b7e`）：threshold-exporter、tenant-api 與 platform 規則包要一起升級，否則 `BuiltinDefaultsDigestMismatch` 會響。
