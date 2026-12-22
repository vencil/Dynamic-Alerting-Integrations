---
title: "Alert Scope and Coverage Baseline"
tags: [design, rule-packs, coverage]
audience: [platform-engineer, sre, devops]
version: v2.9.0
lang: en
parent: architecture-and-design.en.md
---
# Alert Scope and Coverage Baseline

> **Language / 語言：** [中文](./alert-coverage.md) | **English (Current)**

> ← [Back to main document](../architecture-and-design.en.md)

This page answers two questions: what the shipped Rule Packs **do and do not watch**, and, within that scope, **which alerts are still missing**. Rule counts and deployment are in [Rule Packs architecture](rule-packs.en.md); each alert is described in the [alert reference](../rule-packs/ALERT-REFERENCE.en.md).

## 1. Scope

The Rule Packs watch **what a tenant runs**: databases, message queues, application runtimes, and the Kubernetes workloads in the tenant's namespaces. These alerts carry `tenant` and are routed by that tenant's configuration. The platform's own monitoring (exporter, Prometheus, the configuration pipeline) has its own packs, platform and operational, and is not part of the coverage on this page.

The health of hosts and of the cluster's own components is **out of scope** and delegated to [kube-prometheus](https://github.com/prometheus-operator/kube-prometheus) (or its Helm chart, kube-prometheus-stack). Those alerts are for the platform team, and one per node or component is enough; upstream maintains good rules for them, and a second copy here would only notify twice. A cluster without kube-prometheus has to cover this part itself.

The shipped rules do not read metrics with the prefixes below; `scrape-reachability-check` blocks them at commit time and in CI:

<!-- ALERT_COVERAGE_SCOPE_START -->
| Scope | Metric prefixes |
|---|---|
| Hosts: CPU, memory, disk, network (node-exporter's alerts) | `node_*` |
| Cluster components: API server, etcd, scheduler, controller-manager, kubelet, CoreDNS, kube-proxy (kubernetes-mixin's alerts) | `apiserver_*`, `etcd_*`, `scheduler_*`, `workqueue_*`, `rest_client_*`, `coredns_*`, `kubeproxy_*`, `kubelet_*` (except `kubelet_volume_stats_*`) |
| Objects that belong to no namespace: Node, PersistentVolume, StorageClass and the like (kubernetes-mixin's alerts) | `kube_node_*`, `kube_persistentvolume_*`, `kube_storageclass_*`, `kube_clusterrole_*`, `kube_clusterrolebinding_*`, `kube_certificatesigningrequest_*`, `kube_mutatingwebhookconfiguration_*`, `kube_validatingwebhookconfiguration_*`, `kube_ingressclass_*`, `kube_volumeattachment_*` |

| Metric still read | What for |
|---|---|
| `kube_node_status_condition` | tells the tenants with a running pod on a node that it is down or flapping |
| `kube_node_status_allocatable` | the denominator of a container's CPU percentage when it sets no CPU limit |
<!-- ALERT_COVERAGE_SCOPE_END -->

The check compares metric names, not labels. Alerts a tenant writes in `_custom_alerts` are not held to it, but the metrics they read must carry the `tenant` label, which the likes of `node_*` usually lack.

## 2. How coverage is computed

1. The common **failure modes** of each technology are collected from the community rule sets below.
2. Each failure mode belongs to one failure class. Availability, capacity exhaustion and data safety weigh 3; the others weigh 1.
3. A failure mode is covered when an alert fires on it. A missing one stays in the denominator, whether it is to be added or deferred.

<!-- ALERT_COVERAGE_SOURCES_START -->
- [awesome-prometheus-alerts](https://samber.github.io/awesome-prometheus-alerts/rules)
- [kubernetes-mixin](https://github.com/kubernetes-monitoring/kubernetes-mixin)
- [postgres_exporter mixin](https://github.com/prometheus-community/postgres_exporter/tree/master/postgres_mixin)
- [mysqld_exporter mixin](https://github.com/prometheus/mysqld_exporter/tree/main/mysqld-mixin)
<!-- ALERT_COVERAGE_SOURCES_END -->

Rules that only look at traffic volume, and variants of one failure (such as "flapping"), are not counted. DB2 has no common community rule set; its failure modes follow the other databases'.

The target is a weighted total of 80%, and 95% for each of the first three classes:

<!-- ALERT_COVERAGE_SCORE_START -->
| Failure class | Meaning | Weight | Covered | Coverage | Target |
|---|---|---|---|---|---|
| Availability | service unreachable, no primary, workload cannot start | 3 | 17 / 42 | 40% | 95% |
| Capacity exhaustion | a limit runs out: disk, memory, connections, file descriptors | 3 | 24 / 35 | 68% | 95% |
| Data safety | replication stopped or behind, backup failed, data lost | 3 | 8 / 17 | 47% | 95% |
| Performance | still serving but slow | 1 | 11 / 28 | 39% | — |
| Errors | failed requests, unexpected restarts, unsafe settings | 1 | 8 / 15 | 53% | — |
| **Weighted total** | | | | **51%** | **80%** |
<!-- ALERT_COVERAGE_SCORE_END -->

The score sets priorities; it is not a CI gate. It says whether a failure has an alert, not whether the threshold is right: an alert that needs a threshold from the tenant does not fire until one is set, and "unreachable" for ClickHouse, RabbitMQ and JVM fires only for a tenant that declares `_expected_exporters`.

## 3. Failure modes by technology

"To add" marks an alert that is planned, followed by the metrics it would use; "Deferred" is followed by the reason. `XCritical` is the higher severity of `X` and is not listed separately.

<!-- ALERT_COVERAGE_MODES_START -->
### MariaDB / MySQL

8 of 14 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Server down | `MariaDBDown`, `MariaDBClusterDown` |
| Availability | No writable primary | `MariaDBNoPrimary` |
| Availability | Galera node not ready or out of sync | **To add**: `mysql_global_status_wsrep_ready, mysql_global_status_wsrep_local_state` |
| Capacity exhaustion | Connections near the limit | `MariaDBHighConnections` |
| Capacity exhaustion | Open files near the limit | **To add**: `mysql_global_status_innodb_num_open_files` |
| Capacity exhaustion | Prepared statements near the limit | **To add**: `mysql_global_status_prepared_stmt_count` |
| Data safety | Replica IO or SQL thread stopped | `MariaDBReplicaIOThreadDown`, `MariaDBReplicaSQLThreadDown` |
| Data safety | Replication lag | `MariaDBReplicationLag` |
| Performance | Too many running threads | `MariaDBHighThreadsRunning`, `MariaDBSystemBottleneck` |
| Performance | Slow queries | `MariaDBHighSlowQueries` |
| Performance | InnoDB log waits | **To add**: `mysql_global_status_innodb_log_waits` |
| Performance | InnoDB history list too long | **To add**: `mysql_global_status_innodb_history_list_length` |
| Errors | Recently restarted | `MariaDBRecentRestart` |
| Errors | innodb_force_recovery is on | **Deferred**: only set by hand during a rescue by someone who already knows |

Also shipped, not counted: `MariaDBSemiSyncDegraded`, `MariaDBSemiSyncReplicasGone`, `MariaDBHighAbortedConnections`

### PostgreSQL

6 of 17 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Server down | `PostgreSQLDown` |
| Availability | Replication role changed | **To add**: `pg_replication_is_replica` |
| Availability | Transaction IDs running out (writes stop at the end) | **To add**: `pg_database_wraparound_age_datfrozenxid` |
| Capacity exhaustion | Connections near the limit | `PostgreSQLHighConnections` |
| Capacity exhaustion | An unused replication slot keeps WAL piling up | **To add**: `pg_replication_slots_active` |
| Capacity exhaustion | Locks near the limit | **To add**: `pg_locks_count, pg_settings_max_locks_per_transaction` |
| Data safety | Replication lag | `PostgreSQLHighReplicationLag` |
| Data safety | Standby lost its primary (its lag then reads 0) | **To add**: `pg_stat_replication_pg_wal_lsn_diff` |
| Performance | Long-running transaction | **To add**: `pg_stat_activity_max_tx_duration` |
| Performance | Slow queries | **Deferred**: needs pg_stat_statements and a custom query |
| Performance | Low cache hit ratio | **Deferred**: the normal value depends on the workload; no portable threshold |
| Performance | Dead tuples pile up, autovacuum falls behind | **Deferred**: one series per table; too many for a tenant with many tables |
| Performance | Bloated tables or indexes, invalid indexes | **Deferred**: needs custom queries, which are heavy themselves |
| Performance | Too many requested checkpoints | **Deferred**: PostgreSQL 17 moved the counters to another view; two sets of metric names |
| Errors | Deadlocks | `PostgreSQLHighDeadlocks` |
| Errors | High rollback ratio | `PostgreSQLHighRollbackRatio` |
| Errors | Recently restarted | `PostgreSQLRecentRestart` |

### Redis

5 of 9 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Server down | `RedisDown` |
| Availability | No master or several masters | **To add**: `redis_instance_info{role="master"}` |
| Availability | Redis Cluster state not ok | **To add**: `redis_cluster_state, redis_cluster_slots_fail` |
| Capacity exhaustion | Memory near or at maxmemory | `RedisMemoryNearMaxmemory`, `RedisHighMemory`, `RedisOOMRejectingWrites` |
| Capacity exhaustion | Connections near the limit | `RedisConnectionSaturation`, `RedisHighConnections` |
| Data safety | Replica lost its master | **To add**: `redis_master_link_up` |
| Data safety | Replication lag | `RedisReplicationLag` |
| Data safety | No successful RDB or AOF write for too long | **To add**: `redis_rdb_last_save_timestamp_seconds, redis_aof_last_write_status` |
| Errors | Rejected connections | `RedisRejectedConnections` |

Also shipped, not counted: `RedisHighKeyEvictions`, `RedisLowHitRatio`

### MongoDB

4 of 9 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Server down | `MongoDBDown`, `MongoDBClusterDown` |
| Availability | Replica set has no primary | `MongoDBNoPrimary` |
| Availability | Replica set member unhealthy | **To add**: `mongodb_members_health` |
| Availability | Primary changed | **To add**: `mongodb_members_electionTime` |
| Capacity exhaustion | Connections near the limit | `MongoDBConnectionSaturation`, `MongoDBHighConnections` |
| Data safety | Replication lag | `MongoDBReplicationLag` |
| Data safety | Oplog window too short for a lagging member to catch up | **To add**: `mongodb_mongod_replset_oplog_head_timestamp, mongodb_mongod_replset_oplog_tail_timestamp` |
| Performance | Too many open or timed-out cursors | **Deferred**: the normal value depends on the application; no portable threshold |
| Performance | WiredTiger read or write tickets exhausted | **Deferred**: MongoDB 7.0 and later size the tickets dynamically; a fixed threshold misfires |

Also shipped, not counted: `MongoDBHighOperations`, `MongoDBHighPageFaults`

### Elasticsearch

6 of 11 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Cluster unreachable | **To add**: `elasticsearch_scrape_success{collector="cluster-info"}` |
| Availability | Cluster status red | `ElasticsearchClusterRed` |
| Availability | Fewer data nodes than expected | **To add**: `elasticsearch_cluster_health_number_of_data_nodes` |
| Capacity exhaustion | High heap usage | `ElasticsearchHighHeapUsage` |
| Capacity exhaustion | Low disk space | `ElasticsearchHighDiskUsage` |
| Data safety | Replica shards unassigned (cluster status yellow) | `ElasticsearchClusterYellow`, `ElasticsearchUnassignedShards` |
| Performance | High search latency | `ElasticsearchHighSearchLatency` |
| Performance | High indexing latency | **Deferred**: the normal value depends on document size; no portable threshold |
| Performance | Cluster tasks pile up | `ElasticsearchPendingTasks` |
| Errors | Thread pool rejections | **To add**: `elasticsearch_thread_pool_rejected_count` |
| Errors | Circuit breaker tripped | **To add**: `elasticsearch_breakers_tripped` |

### Oracle Database

6 of 9 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Database down | `OracleDatabaseDown` |
| Capacity exhaustion | Tablespace nearly full | `OracleTablespaceAlmostFull` |
| Capacity exhaustion | Sessions near the limit | `OracleHighSessionUtilization` |
| Capacity exhaustion | Processes near the limit | `OracleHighProcessCount` |
| Data safety | No successful backup for too long | **Deferred**: needs a query of its own, and the setup differs per deployment |
| Data safety | Data Guard behind or stopped | **Deferred**: needs a query of its own, and the setup differs per deployment |
| Performance | Too many active sessions | `OracleHighActiveSessions` |
| Performance | High wait time | `OracleHighWaitTime` |
| Errors | High rollback ratio | **Deferred**: some applications roll back as a matter of course; no portable threshold |

Also shipped, not counted: `OracleQueryStalled`, `OracleHighPGAUsage`, `OracleHighHardParseTime`

### IBM DB2

7 of 9 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Database down | `DB2DatabaseDown` |
| Capacity exhaustion | Too many connections | `DB2HighConnections` |
| Capacity exhaustion | Transaction log nearly full | `DB2HighLogUsage` |
| Capacity exhaustion | Tablespace or storage path nearly full | `DB2TablespaceAlmostFull`, `DB2StoragePathAlmostFull` |
| Data safety | No successful backup for too long | **Deferred**: needs a query of its own, and the setup differs per deployment |
| Data safety | HADR behind or stopped | **Deferred**: needs a query of its own, and the setup differs per deployment |
| Performance | Low bufferpool hit ratio | `DB2LowBufferpoolHitRatio` |
| Performance | High lock wait time | `DB2HighLockWaitTime` |
| Errors | Deadlocks | `DB2HighDeadlockRate` |

Also shipped, not counted: `DB2QueryStalled`, `DB2HighSortOverflow`

### ClickHouse

5 of 10 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Server down | `TenantExporterAbsent`, `TenantExporterReplicaDown` |
| Availability | Replica is read-only | **To add**: `ClickHouseMetrics_ReadonlyReplica` |
| Availability | Keeper or ZooKeeper session lost | **To add**: `ClickHouseMetrics_ZooKeeperSession` |
| Capacity exhaustion | Low disk space | **To add**: `ClickHouseAsyncMetrics_DiskAvailable_default` |
| Capacity exhaustion | Too many connections | `ClickHouseHighConnections`, `ClickHouseRejectedConnections` |
| Capacity exhaustion | Too many parts in a partition | `ClickHouseHighPartCount` |
| Data safety | Replication queue backlog | `ClickHouseReplicationLag` |
| Data safety | Replicated data loss | **To add**: `ClickHouseProfileEvents_ReplicatedDataLoss` |
| Performance | Inserts delayed | **To add**: `ClickHouseProfileEvents_DelayedInserts` |
| Errors | Inserts rejected | `ClickHouseRejectedInserts` |

Also shipped, not counted: `ClickHouseHighQueryRate`, `ClickHouseHighFailedQueryRate`

### Apache Kafka

3 of 6 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Fewer brokers than expected | `KafkaLowBrokerCount` |
| Availability | Partitions without a leader | **To add**: `kafka_topic_partitions, kafka_topic_partition_leader` |
| Availability | No active controller | **Deferred**: the metrics come from the broker's JMX; this pack's exporter has none |
| Data safety | Too few in-sync replicas | `KafkaUnderReplicatedPartitions` |
| Performance | Consumer lag | `KafkaHighConsumerLag` |
| Performance | Consumer lag keeps growing | **To add**: `kafka_consumergroup_lag_sum` |

### RabbitMQ

7 of 10 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Node down | `TenantExporterAbsent`, `TenantExporterReplicaDown` |
| Availability | Cluster network partition | **To add**: `erlang_vm_dist_node_state` |
| Capacity exhaustion | Memory near the limit | `RabbitMQHighMemory`, `RabbitMQMemoryAlarm` |
| Capacity exhaustion | Low disk space | `RabbitMQDiskAlarm` |
| Capacity exhaustion | File descriptors near the limit | **To add**: `rabbitmq_process_open_fds` |
| Capacity exhaustion | Too many connections | `RabbitMQHighConnections` |
| Capacity exhaustion | Queue backlog | `RabbitMQHighQueueDepth` |
| Performance | Too many unacknowledged messages | `RabbitMQHighUnackedMessages` |
| Errors | Queue without consumers | `RabbitMQLowConsumers` |
| Errors | Unroutable messages | **Deferred**: some publishers send unrouted messages on purpose; no portable threshold |

### JVM

4 of 8 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Application down | `TenantExporterAbsent`, `TenantExporterReplicaDown` |
| Availability | Threads deadlocked | **To add**: `jvm_threads_deadlocked` |
| Capacity exhaustion | High heap usage | `JVMMemoryPressure` |
| Capacity exhaustion | High non-heap or metaspace usage | **To add**: `jvm_memory_used_bytes{area="nonheap"}` |
| Capacity exhaustion | File descriptors near the limit | **To add**: `process_open_fds, process_files_open_files` |
| Capacity exhaustion | Too many threads | `JVMThreadPoolExhaustion` |
| Performance | Too much time in GC | `JVMHighGCPause` |
| Performance | Many blocked threads | **Deferred**: the normal value depends on the application; no portable threshold |

### Nginx

1 of 4 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Server down | **To add**: `nginx_up` |
| Capacity exhaustion | Too many connections | `NginxHighConnections`, `NginxConnectionBacklog` |
| Errors | High 4xx or 5xx ratio | **Deferred**: this pack's exporter reads stub_status, which has neither status codes nor latency; it takes another module |
| Performance | High latency | **Deferred**: this pack's exporter reads stub_status, which has neither status codes nor latency; it takes another module |

Also shipped, not counted: `NginxRequestRateSpike`

### Kubernetes

6 of 17 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Container crash loop | `ContainerCrashLoop` |
| Availability | Image pull failure | `ContainerImagePullFailure` |
| Availability | Container stuck waiting for another reason | **To add**: `kube_pod_container_status_waiting_reason` |
| Availability | Pod not ready for long | **To add**: `kube_pod_status_ready` |
| Availability | Multi-replica workload short of ready replicas | `TenantHAReplicasDegraded` |
| Availability | Single-replica workload not ready or pods never created | **To add**: `kube_deployment_status_replicas_unavailable, kube_statefulset_replicas` |
| Availability | Rollout stuck | **To add**: `kube_deployment_status_condition` |
| Availability | The node running the tenant's pods is down | `NodeNotReady`, `NodeReadinessFlapping` |
| Availability | PVC stays pending | **To add**: `kube_persistentvolumeclaim_status_phase` |
| Capacity exhaustion | CPU near the limit or throttled | `PodContainerHighCPU`, `PodContainerCPUThrottled` |
| Capacity exhaustion | Memory near the limit or OOM-killed | `PodContainerHighMemory`, `ContainerOOMKilled` |
| Capacity exhaustion | Volume space or inodes nearly full | **To add**: `kubelet_volume_stats_available_bytes, kubelet_volume_stats_inodes_free` |
| Capacity exhaustion | ResourceQuota used up | **To add**: `kube_resourcequota` |
| Capacity exhaustion | HPA at its maximum | **To add**: `kube_horizontalpodautoscaler_status_current_replicas` |
| Errors | Job failed | **To add**: `kube_job_failed` |
| Performance | Job runs too long | **Deferred**: the normal duration depends on the job; no portable threshold |
| Availability | Fewer healthy pods than the PodDisruptionBudget asks for | **Deferred**: happens together with fewer ready replicas; a second alert would only repeat it |

Also shipped, not counted: `KubernetesTenantScopeMissing`, `VersionAwareThresholdInert`, `ContainerMetricsMissing`, `PodStateMetricsMissing`, `CustomRecipeDiskInert`

### Endpoint probes (no rule pack yet)

0 of 4 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Probe failed | **To add**: `probe_success` |
| Availability | Bad HTTP status | **To add**: `probe_http_status_code` |
| Availability | TLS certificate about to expire | **To add**: `probe_ssl_earliest_cert_expiry` |
| Performance | Slow probe | **To add**: `probe_duration_seconds` |
<!-- ALERT_COVERAGE_MODES_END -->

The tables are generated from [`docs/assets/alert-coverage.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/docs/assets/alert-coverage.yaml). When you add, rename or remove an alert, change that file too and run `make alert-coverage`.
