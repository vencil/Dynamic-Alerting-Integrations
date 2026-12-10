---
title: "Rule Pack 告警參考指南 (Alert Reference Guide)"
tags: [alerts, reference, rule-packs]
audience: [tenant, sre]
version: v2.9.0
lang: zh
---
# Rule Pack 告警參考指南 (Alert Reference Guide)

> **Language / 語言：** **中文 (Current)** | [English](./ALERT-REFERENCE.en.md)

本文件為租戶提供各 Rule Pack 中所有告警的統一參考，包括告警含義、觸發條件和建議動作。

**注意**: 本指南僅涵蓋**使用者導向的閾值告警** (threshold alerts)。Operational Rule Pack 的 sentinel 告警為平台內部控制機制，不需要租戶操作。

「維護期間」一欄取自每條告警的 `maintenance` label：`靜音` 表示租戶開啟 `_state_maintenance`（含 `recurring:` 週期窗）時這條不觸發，`照常觸發` 表示維護期間仍會通知。

---

## ClickHouse Rule Pack

> 本 pack 的告警以 `clickhouse/clickhouse-server` 25.8.33.6 的實際輸出核對過。exporter（沒有獨立 exporter 時是伺服器本身）要依序帶上這些啟動參數，否則有告警沒有資料：`-- --prometheus.endpoint=/metrics --prometheus.port=9363`。

| 告警名稱 | 嚴重度 | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|
| ClickHouseHighQueryRate | warning | 靜音 | [tier] {{ $labels.tenant }}: ClickHouse query rate elevated  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:clickhouse_queries:rate5m |
| ClickHouseHighConnections | warning | 靜音 | [tier] {{ $labels.tenant }}: ClickHouse connections exceeded  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:clickhouse_active_connections:max |
| ClickHouseHighConnectionsCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: ClickHouse connections at critical level  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:clickhouse_active_connections:max |
| ClickHouseHighPartCount | warning | 靜音 | [tier] {{ $labels.tenant }}: ClickHouse partition merge pressure  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:clickhouse_max_part_count:max |
| ClickHouseReplicationLag | warning | 靜音 | [tier] {{ $labels.tenant }}: ClickHouse replication queue high  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:clickhouse_replication_queue:max |
| ClickHouseHighFailedQueryRate | warning | 靜音 | Failed query rate: {{ $value \| printf "%.1f" }} queries/sec | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:clickhouse_failed_queries:rate5m |
| ClickHouseRejectedConnections | critical | 靜音 | [tier] {{ $labels.tenant }}: ClickHouse refused connections at max_connections  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:clickhouse_rejected_connections:increase5m |
| ClickHouseRejectedInserts | critical | 靜音 | [tier] {{ $labels.tenant }}: ClickHouse rejected INSERTs with Too many parts  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:clickhouse_rejected_inserts:increase5m |
| ClickHouseThresholdNotConfigured | info | 靜音 | {{ $labels.key }}: no threshold, so its alert never fires | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## DB2 Rule Pack

| 告警名稱 | 嚴重度 | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|
| DB2DatabaseDown | critical | 照常觸發 | The DB2 liveness query has not succeeded for 90s on {{ $labels.instance }} | 立即檢查伺服器狀態、網路連線；查看系統日誌 | query_timestamp |
| DB2QueryStalled | warning | 靜音 | [tier] {{ $labels.tenant }}: query {{ $labels.query }} stopped while the database answers  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | queries_total |
| DB2HighConnections | warning | 靜音 | [tier] {{ $labels.tenant }}: DB2 connection usage high  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:db2_connections_active:max |
| DB2HighConnectionsCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: DB2 connections at critical level  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:db2_connections_active:max |
| DB2LowBufferpoolHitRatio | warning | 靜音 | [tier] {{ $labels.tenant }}: DB2 bufferpool hit ratio low  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:db2_bufferpool_hit_ratio:min |
| DB2HighLogUsage | warning | 靜音 | [tier] {{ $labels.tenant }}: DB2 transaction log usage high  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:db2_log_usage_percent:max |
| DB2HighDeadlockRate | warning | 靜音 | [tier] {{ $labels.tenant }}: DB2 deadlocks elevated  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:db2_deadlocks:increase5m |
| DB2TablespaceAlmostFull | warning | 靜音 | [tier] {{ $labels.tenant }}: DB2 tablespace nearing capacity  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:db2_tablespace_used_percent:max |
| DB2StoragePathAlmostFull | warning | 靜音 | [tier] {{ $labels.tenant }}: DB2 storage path file system nearing capacity  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:db2_storage_path_used_percent:max |
| DB2HighLockWaitTime | warning | 靜音 | [tier] {{ $labels.tenant }}: DB2 lock wait time high  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:db2_lock_wait_time:rate5m |
| DB2HighLockWaitTimeCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: DB2 lock waits at critical level  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:db2_lock_wait_time:rate5m |
| DB2HighSortOverflow | warning | 靜音 | [tier] {{ $labels.tenant }}: DB2 sort overflow ratio high  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:db2_sort_overflow_ratio:avg |
| DB2ThresholdNotConfigured | info | 靜音 | {{ $labels.key }}: no threshold, so its alert never fires | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## Elasticsearch Rule Pack

> 本 pack 的告警以 `prometheus-community/elasticsearch_exporter` v1.11.0 的實際輸出核對過。exporter（沒有獨立 exporter 時是伺服器本身）要依序帶上這些啟動參數，否則有告警沒有資料：`--es.uri=<伺服器位址>`。

| 告警名稱 | 嚴重度 | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|
| ElasticsearchClusterRed | critical | 照常觸發 | Cluster health is RED  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_cluster_health:status |
| ElasticsearchClusterYellow | warning | 靜音 | [tier] {{ $labels.tenant }}: ES cluster YELLOW  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_cluster_health:status |
| ElasticsearchHighHeapUsage | warning | 靜音 | [tier] {{ $labels.tenant }}: ES heap usage high  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_heap_usage_percent:max |
| ElasticsearchHighHeapUsageCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: ES heap at critical level  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_heap_usage_percent:max |
| ElasticsearchHighDiskUsage | warning | 靜音 | [tier] {{ $labels.tenant }}: ES disk usage high  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_disk_usage_percent:max |
| ElasticsearchHighDiskUsageCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: ES disk at critical level  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_disk_usage_percent:max |
| ElasticsearchHighSearchLatency | warning | 靜音 | [tier] {{ $labels.tenant }}: ES search latency elevated  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_search_latency_ms:avg |
| ElasticsearchHighSearchLatencyCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: ES search latency at critical level  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_search_latency_ms:avg |
| ElasticsearchUnassignedShards | warning | 靜音 | [tier] {{ $labels.tenant }}: ES unassigned shards  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_unassigned_shards:count |
| ElasticsearchPendingTasks | warning | 靜音 | [tier] {{ $labels.tenant }}: ES pending cluster tasks  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_pending_tasks:max |
| ElasticsearchPendingTasksCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: ES master task backlog at critical level  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_pending_tasks:max |
| ElasticsearchThresholdNotConfigured | info | 靜音 | {{ $labels.key }}: no threshold, so its alert never fires | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## JVM Rule Pack

> 本 pack 的告警以 `prometheus/client_java`（跑在 eclipse-temurin 25.0.5.1_2-jdk 上） 的實際輸出核對過。指標由應用程式內的函式庫輸出，核對時 classpath 上是：`io.prometheus:prometheus-metrics-instrumentation-jvm:1.10.0` `io.prometheus:prometheus-metrics-core:1.10.0` `io.prometheus:prometheus-metrics-model:1.10.0` `io.prometheus:prometheus-metrics-config:1.10.0` `io.prometheus:prometheus-metrics-exposition-textformats:1.10.0`。

> 本 pack 的告警以 `Micrometer`（跑在 eclipse-temurin 25.0.5.1_2-jdk 上） 的實際輸出核對過。指標由應用程式內的函式庫輸出，核對時 classpath 上是：`io.micrometer:micrometer-registry-prometheus:1.17.2` `io.micrometer:micrometer-core:1.17.2` `io.micrometer:micrometer-commons:1.17.2` `io.micrometer:micrometer-observation:1.17.2` `io.prometheus:prometheus-metrics-core:1.7.0` `io.prometheus:prometheus-metrics-model:1.7.0` `io.prometheus:prometheus-metrics-config:1.7.0` `io.prometheus:prometheus-metrics-exposition-textformats:1.7.0`。

| 告警名稱 | 嚴重度 | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|
| JVMHighGCPause | warning | 靜音 | [tier] {{ $labels.tenant }}: GC time elevated on the busiest JVM  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:jvm_gc_time:percent |
| JVMHighGCPauseCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: critical GC time on the busiest JVM  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:jvm_gc_time:percent |
| JVMMemoryPressure | warning | 靜音 | [tier] {{ $labels.tenant }}: heap memory pressure  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:jvm_memory_used:percent |
| JVMMemoryPressureCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: critical heap pressure  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:jvm_memory_used:percent |
| JVMThreadPoolExhaustion | warning | 靜音 | [tier] {{ $labels.tenant }}: thread pool saturation  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:jvm_threads:current |
| JVMThreadPoolExhaustionCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: critical thread exhaustion  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:jvm_threads:current |
| JVMThresholdNotConfigured | info | 靜音 | {{ $labels.key }}: no threshold, so its alert never fires | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## Kafka Rule Pack

> 本 pack 的告警以 `danielqsj/kafka-exporter` v1.11.0 的實際輸出核對過。exporter（沒有獨立 exporter 時是伺服器本身）要依序帶上這些啟動參數，否則有告警沒有資料：`--kafka.server=<伺服器位址>`。

| 告警名稱 | 嚴重度 | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|
| KafkaHighConsumerLag | warning | 靜音 | [tier] {{ $labels.tenant }}: consumer lag elevated  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:kafka_consumer_lag:max |
| KafkaHighConsumerLagCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: critical consumer lag  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:kafka_consumer_lag:max |
| KafkaUnderReplicatedPartitions | warning | 靜音 | [tier] {{ $labels.tenant }}: under-replicated partitions  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:kafka_under_replicated_partitions:sum |
| KafkaUnderReplicatedPartitionsCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: critical under-replication  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:kafka_under_replicated_partitions:sum |
| KafkaLowBrokerCount | warning | 靜音 | [tier] {{ $labels.tenant }}: broker count below minimum  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:kafka_broker_count:max |
| KafkaThresholdNotConfigured | info | 靜音 | {{ $labels.key }}: no threshold, so its alert never fires | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## Kubernetes Rule Pack

| 告警名稱 | 嚴重度 | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|
| PodContainerHighCPU | warning | 靜音 | [tier] {{ $labels.tenant }}: container CPU pressure  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:pod_container_high_cpu_warning:core |
| PodContainerHighCPUCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: container CPU CRITICAL  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:pod_container_high_cpu_critical:core |
| PodContainerHighMemory | warning | 靜音 | [tier] {{ $labels.tenant }}: container memory pressure  | 檢查資源消耗、優化配置；考慮增加記憶體或啟用壓縮 | rule_pack_kubernetes:pod_container_high_memory_warning:core |
| PodContainerHighMemoryCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: container memory CRITICAL  | 檢查資源消耗、優化配置；考慮增加記憶體或啟用壓縮 | rule_pack_kubernetes:pod_container_high_memory_critical:core |
| PodContainerCPUThrottled | warning | 靜音 | [tier] {{ $labels.tenant }}: sustained CFS throttling  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:pod_cpu_throttled_warning:core |
| PodContainerCPUThrottledCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: CFS throttling CRITICAL  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:pod_cpu_throttled_critical:core |
| ContainerOOMKilled | warning | 靜音 | [tier] {{ $labels.tenant }}: kernel OOM-killed a container in the last hour  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:container_oom_killed_warning:core |
| ContainerOOMKilledCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: >=3 OOM kills on one container within 1h  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:container_oom_killed_critical:core |
| ContainerCrashLoop | critical | 靜音 | [tier] {{ $labels.tenant }}: crash loop detected  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:container_crashloop_waiting:by_container |
| ContainerImagePullFailure | warning | 靜音 | [tier] {{ $labels.tenant }}: image pull failing  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:container_waiting_reason:count |
| VersionAwareThresholdInert | warning | 照常觸發 | kube-state-metrics exposes no pod labels, so version-specific CPU thresholds never match  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | user_threshold |
| ContainerMetricsMissing | warning | 靜音 | [tier] {{ $labels.tenant }}: {{ $value }} running container(s) with no cAdvisor sample for 5m  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:containers_without_metrics:count |
| PodStateMetricsMissing | warning | 靜音 | [tier] {{ $labels.tenant }}: kube-state-metrics shows no pod while {{ $value }} container(s) run  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:container_metrics:count |
| CustomRecipeDiskInert | warning | 靜音 | [SRE] {{ $labels.tenant }} disk recipe inert  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:kube_pods_running:count |
| NodeNotReady | warning | 靜音 | [tier] {{ $labels.tenant }}: node {{ $labels.node }} NotReady  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:node_not_ready:core |
| NodeReadinessFlapping | warning | 靜音 | [tier] {{ $labels.tenant }}: node {{ $labels.node }} readiness flapping, more than 2 changes in 15m  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:node_readiness_flapping:core |
| TenantHAReplicasDegraded | warning | 靜音 | [tier] {{ $labels.tenant }}: ready replicas < desired on an HA set (≥2)  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:ha_replicas_degraded:by_kind |

---

## liveness

| 告警名稱 | 嚴重度 | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|
| TenantExporterAbsent | critical | 照常觸發 | [tier] {{ $labels.tenant }}: no {{ $labels.pack }} exporter has answered a scrape for 3m  | 確認相關元件已啟動、配置正確；檢查元件日誌 | tenant_expected_exporter |
| TenantExporterReplicaDown | warning | 靜音 | [tier] {{ $labels.tenant }}: target {{ $labels.instance }} down 10m while another is up  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | up |
| TenantExporterUndeclared | warning | 靜音 | [tier] {{ $labels.tenant }}: a {{ $labels.pack }} exporter answers but _expected_exporters omits it  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | pg_up |
| PartitionOwnerConflict | warning | 靜音 | [tier] {{ $labels.tenant }}: one partition handed to more than one tenant in _partition_owners  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | da_partition_owner |
| PartitionOwnerUnmatched | warning | 靜音 | [tier] {{ $labels.tenant }}: a _partition_owners tablespace its instance does not serve  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | da_partition_owner |
| PartitionOwnerInstanceUnseen | warning | 靜音 | [tier] {{ $labels.tenant }}: a _partition_owners instance with no Oracle or DB2 exporter  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | da_partition_owner |

---

## MariaDB Rule Pack

> 本 pack 的告警以 `prometheus/mysqld_exporter` v0.21.0 的實際輸出核對過。

| 告警名稱 | 嚴重度 | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|
| MariaDBDown | warning | 靜音 | mysql_up=0 on {{ $labels.instance }}  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | mysql_up |
| MariaDBClusterDown | critical | 照常觸發 | No mysqld reports up=1 for tenant {{ $labels.tenant }}  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | mysql_up |
| MariaDBNoPrimary | critical | 照常觸發 | All instances are read_only for tenant {{ $labels.tenant }}  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | mysql_global_variables_read_only |
| MariaDBSemiSyncDegraded | warning | 靜音 | [tier] {{ $labels.tenant }}: semi-sync fell back to async  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | mysql_global_variables_rpl_semi_sync_master_enabled |
| MariaDBSemiSyncReplicasGone | critical | 照常觸發 | [tier] {{ $labels.tenant }}: no semi-sync replica connected  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | mysql_global_variables_rpl_semi_sync_master_enabled |
| MariaDBReplicaIOThreadDown | critical | 照常觸發 | Replica IO thread is stopped (Slave_IO_Running=No) for tenant {{ $labels.tenant }}  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | mysql_slave_status_slave_io_running |
| MariaDBReplicaSQLThreadDown | critical | 照常觸發 | Replica SQL thread is stopped (Slave_SQL_Running=No) for tenant {{ $labels.tenant }}  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | mysql_slave_status_slave_sql_running |
| MariaDBReplicationLag | warning | 靜音 | [tier] {{ $labels.tenant }}: replication lag threshold breached  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mysql_replication_lag:max |
| MariaDBReplicationLagCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: CRITICAL replication lag  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mysql_replication_lag:max |
| MariaDBHighConnections | warning | 靜音 | [tier] {{ $labels.tenant }}: connection threshold breached  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:mysql_connection_usage:percent |
| MariaDBHighConnectionsCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: critical connection saturation  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:mysql_connection_usage:percent |
| MariaDBHighThreadsRunning | warning | 靜音 | [tier] {{ $labels.tenant }}: running-thread saturation (threads_running, NOT host CPU%) breached  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mysql_threads_running:avg1m |
| MariaDBHighThreadsRunningCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: CRITICAL running-thread saturation (threads_running, NOT host CPU%)  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mysql_threads_running:avg1m |
| MariaDBSystemBottleneck | critical | 靜音 | [tier] {{ $labels.tenant }}: running-thread saturation + connections both exceeded  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mysql_connection_usage:percent |
| MariaDBRecentRestart | info | 靜音 | Uptime is only {{ $value }}s (< 5 min) | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | mysql_global_status_uptime |
| MariaDBHighSlowQueries | warning | 靜音 | [tier] {{ $labels.tenant }}: slow query rate elevated  | 檢查慢查詢日誌，找出優化候選；考慮調整相關參數 | tenant:mysql_slow_queries:rate5m |
| MariaDBHighAbortedConnections | warning | 靜音 | [tier] {{ $labels.tenant }}: aborted connection rate elevated  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mysql_aborted_connections:rate5m |
| MariaDBThresholdNotConfigured | info | 靜音 | {{ $labels.key }}: no threshold, so its alert never fires | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## MongoDB Rule Pack

> 本 pack 的告警以 `percona/mongodb_exporter` 0.54.0 的實際輸出核對過。exporter（沒有獨立 exporter 時是伺服器本身）要依序帶上這些啟動參數，否則有告警沒有資料：`--compatible-mode --collector.diagnosticdata --collector.replicasetstatus`。

| 告警名稱 | 嚴重度 | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|
| MongoDBDown | warning | 靜音 | mongodb_up=0 on {{ $labels.instance }}  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | mongodb_up |
| MongoDBClusterDown | critical | 照常觸發 | No mongod reports up=1 for tenant {{ $labels.tenant }}  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | mongodb_up |
| MongoDBNoPrimary | critical | 照常觸發 | Replica-set members are reachable but none is PRIMARY for tenant {{ $labels.tenant }}  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | mongodb_rs_members_state |
| MongoDBHighConnections | warning | 靜音 | [tier] {{ $labels.tenant }}: MongoDB connection threshold breached  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:mongodb_connections_current:max |
| MongoDBHighConnectionsCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: MongoDB connections at critical level  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:mongodb_connections_current:max |
| MongoDBReplicationLag | warning | 靜音 | [tier] {{ $labels.tenant }}: MongoDB replication lag  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mongodb_replication_lag:max |
| MongoDBReplicationLagCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: MongoDB secondary far behind primary  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mongodb_replication_lag:max |
| MongoDBHighOperations | warning | 靜音 | [tier] {{ $labels.tenant }}: MongoDB operation rate elevated  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mongodb_opcounters:rate5m |
| MongoDBHighPageFaults | warning | 靜音 | [tier] {{ $labels.tenant }}: MongoDB page fault rate high  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mongodb_page_faults:rate5m |
| MongoDBConnectionSaturation | warning | 靜音 | [tier] {{ $labels.tenant }}: MongoDB connection pool near saturation  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mongodb_connection_usage:ratio |
| MongoDBThresholdNotConfigured | info | 靜音 | {{ $labels.key }}: no threshold, so its alert never fires | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## Nginx Rule Pack

> 本 pack 的告警以 `nginx/nginx-prometheus-exporter` 1.5.3 的實際輸出核對過。

| 告警名稱 | 嚴重度 | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|
| NginxHighConnections | warning | 靜音 | [tier] {{ $labels.tenant }}: Nginx connection threshold exceeded  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:nginx_connections_active:max |
| NginxHighConnectionsCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: critical Nginx connection saturation  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:nginx_connections_active:max |
| NginxRequestRateSpike | warning | 靜音 | [tier] {{ $labels.tenant }}: request rate spike  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:nginx_requests:rate5m |
| NginxRequestRateSpikeCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: critical request rate  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:nginx_requests:rate5m |
| NginxConnectionBacklog | warning | 靜音 | [tier] {{ $labels.tenant }}: connection backlog building  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:nginx_connections_waiting:max |
| NginxConnectionBacklogCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: critical connection backlog  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:nginx_connections_waiting:max |
| NginxThresholdNotConfigured | info | 靜音 | {{ $labels.key }}: no threshold, so its alert never fires | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## Operational Rule Pack

| 告警名稱 | 嚴重度 | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|
| TenantSilentWarning | none | 照常觸發 | [tier] {{ $labels.tenant }}: silent mode on for warning  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | user_silent_mode |
| TenantSilentCritical | none | 照常觸發 | [tier] {{ $labels.tenant }}: silent mode on for critical  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | user_silent_mode |
| TenantSeverityDedupEnabled | none | 照常觸發 | [tier] {{ $labels.tenant }}: severity dedup on  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | user_severity_dedup |
| TenantConfigEvent | warning | 照常觸發 | [tier] {{ $labels.tenant }}: timed config expired and was deactivated ({{ $labels.event }})  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | da_config_event |

---

## Oracle Database Rule Pack

| 告警名稱 | 嚴重度 | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|
| OracleDatabaseDown | critical | 照常觸發 | The Oracle liveness query has not succeeded for 90s on {{ $labels.instance }} | 立即檢查伺服器狀態、網路連線；查看系統日誌 | query_timestamp |
| OracleQueryStalled | warning | 靜音 | [tier] {{ $labels.tenant }}: query {{ $labels.query }} stopped while the database answers  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | queries_total |
| OracleHighActiveSessions | warning | 靜音 | [tier] {{ $labels.tenant }}: Oracle active sessions elevated  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:oracle_sessions_active:max |
| OracleHighActiveSessionsCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: Oracle active sessions at critical level  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:oracle_sessions_active:max |
| OracleTablespaceAlmostFull | warning | 靜音 | [tier] {{ $labels.tenant }}: Oracle tablespace nearing capacity  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:oracle_tablespace_used_percent:max |
| OracleTablespaceAlmostFullCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: Oracle tablespace almost out of space  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:oracle_tablespace_used_percent:max |
| OracleHighWaitTime | warning | 靜音 | [tier] {{ $labels.tenant }}: Oracle wait time elevated  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:oracle_wait_time:rate5m |
| OracleHighProcessCount | warning | 靜音 | [tier] {{ $labels.tenant }}: Oracle processes near the PROCESSES limit  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:oracle_process_usage:percent |
| OracleHighPGAUsage | warning | 靜音 | [tier] {{ $labels.tenant }}: Oracle PGA near PGA_AGGREGATE_LIMIT  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:oracle_pga_usage:percent |
| OracleHighHardParseTime | warning | 靜音 | [tier] {{ $labels.tenant }}: Oracle hard parse share of DB time high  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:oracle_hard_parse_time:percent |
| OraclePGALimitNotSet | info | 靜音 | {{ $labels.tenant }}: PGA_AGGREGATE_LIMIT is 0, so OracleHighPGAUsage cannot fire  | 替 instance 標籤指出的資料庫設定 PGA_AGGREGATE_LIMIT，PGA 比例就會開始計算；不需要 PGA 告警就把 oracle_pga_usage_percent 寫成 "disable"，提醒隨之結束 | oracledb_pga_aggregate_limit_bytes |
| OracleHighSessionUtilization | warning | 靜音 | [tier] {{ $labels.tenant }}: Oracle session limit approaching  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:oracle_session_utilization:ratio |
| OracleThresholdNotConfigured | info | 靜音 | {{ $labels.key }}: no threshold, so its alert never fires | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## PostgreSQL Rule Pack

> 本 pack 的告警以 `prometheus-community/postgres_exporter` v0.21.1 的實際輸出核對過。exporter（沒有獨立 exporter 時是伺服器本身）要依序帶上這些啟動參數，否則有告警沒有資料：`--collector.postmaster`。

| 告警名稱 | 嚴重度 | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|
| PostgreSQLDown | critical | 照常觸發 | pg_up=0 for 15s on {{ $labels.instance }} | 立即檢查伺服器狀態、網路連線；查看系統日誌 | pg_up |
| PostgreSQLHighConnections | warning | 靜音 | [tier] {{ $labels.tenant }}: connection usage high  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:pg_connection_usage:ratio |
| PostgreSQLHighConnectionsCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: critical connection saturation  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:pg_connection_usage:ratio |
| PostgreSQLHighReplicationLag | warning | 靜音 | [tier] {{ $labels.tenant }}: replication lag elevated  | 檢查複寫狀態、網路連線；檢查複寫隊列堆積情況 | tenant:pg_replication_lag:max |
| PostgreSQLHighReplicationLagCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: critical replication lag  | 檢查複寫狀態、網路連線；檢查複寫隊列堆積情況 | tenant:pg_replication_lag:max |
| PostgreSQLHighDeadlocks | warning | 靜音 | [tier] {{ $labels.tenant }}: deadlocks detected  | 分析死鎖查詢日誌、調整應用邏輯減少衝突；考慮增加鎖定超時時間 | tenant:pg_deadlocks:increase5m |
| PostgreSQLHighRollbackRatio | warning | 靜音 | [tier] {{ $labels.tenant }}: high rollback ratio  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:pg_rollback_ratio:rate5m |
| PostgreSQLRecentRestart | info | 靜音 | PostgreSQL uptime is only {{ $value \| printf "%.0f" }}s (< 5 min) | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | pg_postmaster_start_time_seconds |

---

## RabbitMQ Rule Pack

> 本 pack 的告警以 `rabbitmq` 4.4.1 的實際輸出核對過。伺服器設定檔要有這些行，否則有告警沒有資料：`prometheus.return_per_object_metrics = true`。

| 告警名稱 | 嚴重度 | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|
| RabbitMQHighQueueDepth | warning | 靜音 | [tier] {{ $labels.tenant }}: queue depth threshold exceeded  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:rabbitmq_queue_messages:max |
| RabbitMQHighQueueDepthCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: critical queue depth  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:rabbitmq_queue_messages:max |
| RabbitMQHighMemory | warning | 靜音 | [tier] {{ $labels.tenant }}: RabbitMQ memory usage high  | 檢查資源消耗、優化配置；考慮增加記憶體或啟用壓縮 | tenant:rabbitmq_node_mem_percent:ratio |
| RabbitMQHighMemoryCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: critical RabbitMQ memory  | 檢查資源消耗、優化配置；考慮增加記憶體或啟用壓縮 | tenant:rabbitmq_node_mem_percent:ratio |
| RabbitMQHighConnections | warning | 靜音 | [tier] {{ $labels.tenant }}: RabbitMQ connection count high  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:rabbitmq_connections:max |
| RabbitMQHighConnectionsCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: critical connection count  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:rabbitmq_connections:max |
| RabbitMQLowConsumers | warning | 靜音 | [tier] {{ $labels.tenant }}: RabbitMQ consumer count low  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:rabbitmq_consumers:min |
| RabbitMQHighUnackedMessages | warning | 靜音 | [tier] {{ $labels.tenant }}: unacked messages piling up  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:rabbitmq_unacked_messages:max |
| RabbitMQHighUnackedMessagesCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: critical unacked backlog  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:rabbitmq_unacked_messages:max |
| RabbitMQMemoryAlarm | critical | 靜音 | [tier] {{ $labels.tenant }}: RabbitMQ memory alarm  | 釋放記憶體（消化佇列、增加 consumer）或調高 vm_memory_high_watermark；watermark 為 0 時本來就會擋住所有 publisher | tenant:rabbitmq_memory_alarm:max |
| RabbitMQDiskAlarm | critical | 靜音 | [tier] {{ $labels.tenant }}: RabbitMQ disk alarm  | 釋放該節點的磁碟空間（清除或搬移資料、擴充磁碟）；調低 disk_free_limit 只會縮小磁碟寫滿前的安全邊際 | tenant:rabbitmq_disk_alarm:max |
| RabbitMQThresholdNotConfigured | info | 靜音 | {{ $labels.key }}: no threshold, so its alert never fires | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## Redis Rule Pack

> 本 pack 的告警以 `oliver006/redis_exporter` v1.97.0 的實際輸出核對過。

| 告警名稱 | 嚴重度 | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|
| RedisDown | critical | 照常觸發 | [tier] {{ $labels.tenant }}: Redis {{ $labels.instance }} does not answer its exporter (redis_up=0)  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | redis_up |
| RedisHighMemory | warning | 靜音 | [tier] {{ $labels.tenant }}: Redis memory threshold breached  | 檢查資源消耗、優化配置；考慮增加記憶體或啟用壓縮 | tenant:redis_memory_used_bytes:max |
| RedisHighMemoryCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: Redis memory at critical level  | 檢查資源消耗、優化配置；考慮增加記憶體或啟用壓縮 | tenant:redis_memory_used_bytes:max |
| RedisHighConnections | warning | 靜音 | [tier] {{ $labels.tenant }}: Redis connection count high  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:redis_connected_clients:max |
| RedisHighConnectionsCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: Redis connections at critical level  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:redis_connected_clients:max |
| RedisHighKeyEvictions | warning | 靜音 | [tier] {{ $labels.tenant }}: key eviction rate elevated  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:redis_evicted_keys:rate5m |
| RedisReplicationLag | warning | 靜音 | [tier] {{ $labels.tenant }}: Redis replication lag  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:redis_replication_lag:max |
| RedisReplicationLagCritical | critical | 靜音 | [tier] {{ $labels.tenant }}: Redis replica far behind  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:redis_replication_lag:max |
| RedisConnectionSaturation | warning | 靜音 | [tier] {{ $labels.tenant }}: Redis connections near maxclients  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:redis_connection_usage:ratio |
| RedisMemoryNearMaxmemory | warning | 靜音 | [tier] {{ $labels.tenant }}: Redis memory near maxmemory under noeviction  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:redis_memory_usage_noeviction:ratio |
| RedisRejectedConnections | critical | 靜音 | [tier] {{ $labels.tenant }}: Redis refused connections at maxclients  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:redis_rejected_connections:increase5m |
| RedisOOMRejectingWrites | critical | 靜音 | [tier] {{ $labels.tenant }}: Redis answered OOM to writes  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:redis_oom_errors:increase5m |
| RedisLowHitRatio | warning | 靜音 | [tier] {{ $labels.tenant }}: low cache hit ratio  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:redis_keyspace_hit_ratio:avg |
| RedisThresholdNotConfigured | info | 靜音 | {{ $labels.key }}: no threshold, so its alert never fires | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---
