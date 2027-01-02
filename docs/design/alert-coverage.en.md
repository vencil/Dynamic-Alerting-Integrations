---
title: "Alert Scope and Coverage Baseline"
tags: [design, rule-packs, coverage]
audience: [platform-engineer, sre, devops]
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
| Availability | service unreachable, no primary, workload cannot start | 3 | 46 / 49 | 93% | 95% |
| Capacity exhaustion | a limit runs out: disk, memory, connections, file descriptors | 3 | 35 / 35 | 100% | 95% |
| Data safety | replication stopped or behind, backup failed, data lost | 3 | 13 / 17 | 76% | 95% |
| Performance | still serving but slow | 1 | 17 / 28 | 60% | — |
| Errors | failed requests, unexpected restarts, unsafe settings | 1 | 10 / 15 | 66% | — |
| **Weighted total** | | | | **89%** | **80%** |
<!-- ALERT_COVERAGE_SCORE_END -->

The score sets priorities; it is not a CI gate. It says whether a failure has an alert, not whether the threshold is right: an alert that needs a threshold from the tenant does not fire until one is set, and "unreachable" for ClickHouse, RabbitMQ and JVM fires only for a tenant that declares `_expected_exporters`.

## 3. Failure modes by technology

"To add" marks an alert that is planned, followed by the metrics it would use; "Deferred" is followed by the reason. `XCritical` is the higher severity of `X` and is not listed separately.

<!-- ALERT_COVERAGE_MODES_START -->
### MariaDB / MySQL

14 of 15 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Server down | `MariaDBDown`, `MariaDBClusterDown` |
| Availability | No writable primary | `MariaDBNoPrimary` |
| Availability | Galera node not ready | `MariaDBGaleraNodeNotReady`, `MariaDBGaleraClusterNotReady` |
| Capacity exhaustion | Connections near the limit | `MariaDBHighConnections` |
| Capacity exhaustion | Open files near the limit | `MariaDBOpenFilesNearLimit` |
| Capacity exhaustion | Prepared statements near the limit | `MariaDBPreparedStatementsNearLimit` |
| Data safety | Replica IO or SQL thread stopped | `MariaDBReplicaIOThreadDown`, `MariaDBReplicaSQLThreadDown` |
| Data safety | Replication lag | `MariaDBReplicationLag` |
| Performance | Too many running threads | `MariaDBHighThreadsRunning`, `MariaDBSystemBottleneck` |
| Performance | Slow queries | `MariaDBHighSlowQueries` |
| Performance | InnoDB log waits | `MariaDBHighInnoDBLogWaits` |
| Performance | InnoDB history list too long | `MariaDBHighHistoryListLength` |
| Errors | Recently restarted | `MariaDBRecentRestart` |
| Errors | innodb_force_recovery is on | **Deferred**: only set by hand during a rescue by someone who already knows |
| Availability | Galera nodes without monitoring data | `MariaDBGaleraNodesNotMonitored` |

Also shipped, not counted: `MariaDBSemiSyncDegraded`, `MariaDBSemiSyncReplicasGone`, `MariaDBHighAbortedConnections`

### PostgreSQL

13 of 18 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Server down | `PostgreSQLDown`, `PostgreSQLClusterDown` |
| Availability | No primary | `PostgreSQLNoPrimary` |
| Availability | Replication role changed | `PostgreSQLRoleChanged` |
| Availability | Transaction IDs running out (writes stop at the end) | `PostgreSQLXIDWraparound`, `PostgreSQLXIDWraparoundCritical` |
| Capacity exhaustion | Connections near the limit | `PostgreSQLHighConnections` |
| Capacity exhaustion | An unused replication slot keeps WAL piling up | `PostgreSQLUnusedReplicationSlot` |
| Capacity exhaustion | Locks near the limit | `PostgreSQLHighLockUsage` |
| Data safety | Replication lag | `PostgreSQLHighReplicationLag` |
| Data safety | Fewer connected standbys than declared (needs `pg_connected_standbys`; a disconnected standby's lag reads 0) | `PostgreSQLStandbyDisconnected` |
| Performance | Long-running transaction | `PostgreSQLLongRunningTransaction` |
| Performance | Slow queries | **Deferred**: needs pg_stat_statements and a custom query |
| Performance | Low cache hit ratio | **Deferred**: the normal value depends on the workload; no portable threshold |
| Performance | Dead tuples pile up, autovacuum falls behind | **Deferred**: one series per table; too many for a tenant with many tables |
| Performance | Bloated tables or indexes, invalid indexes | **Deferred**: needs custom queries, which are heavy themselves |
| Performance | Too many requested checkpoints | **Deferred**: PostgreSQL 17 moved the counters to another view; two sets of metric names |
| Errors | Deadlocks | `PostgreSQLHighDeadlocks` |
| Errors | High rollback ratio | `PostgreSQLHighRollbackRatio` |
| Errors | Recently restarted | `PostgreSQLRecentRestart` |

### Redis

9 of 10 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Server down | `RedisDown`, `RedisClusterDown` |
| Availability | Several masters at once | **Deferred**: a tenant may run several independent Redis servers, and the metrics cannot tell that from a split brain |
| Availability | Redis Cluster state not ok | `RedisClusterNotOk`, `RedisClusterNodeNotOk` |
| Capacity exhaustion | Memory near or at maxmemory | `RedisMemoryNearMaxmemory`, `RedisHighMemory`, `RedisOOMRejectingWrites` |
| Capacity exhaustion | Connections near the limit | `RedisConnectionSaturation`, `RedisHighConnections` |
| Data safety | Replica lost its master (also when nobody replaced it) | `RedisMasterLinkDown` |
| Data safety | Replication lag | `RedisReplicationLag` |
| Data safety | RDB or AOF writes fail | `RedisPersistenceFailing`, `RedisAOFRewriteFailing` |
| Errors | Rejected connections | `RedisRejectedConnections` |
| Availability | Redis Cluster nodes without monitoring data | `RedisClusterNodesNotMonitored` |

Also shipped, not counted: `RedisHighKeyEvictions`, `RedisLowHitRatio`

### MongoDB

9 of 11 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Server down | `MongoDBDown`, `MongoDBClusterDown` |
| Availability | Replica set has no primary | `MongoDBNoPrimary` |
| Availability | A whole shard or the config servers down | `MongoDBReplicaSetDown` |
| Availability | Replica set member unhealthy | `MongoDBMemberUnhealthy` |
| Availability | Primary changed | `MongoDBElection` |
| Capacity exhaustion | Connections near the limit | `MongoDBConnectionSaturation`, `MongoDBHighConnections` |
| Data safety | Replication lag | `MongoDBReplicationLag` |
| Data safety | Oplog window too short for a lagging member to catch up | `MongoDBOplogWindowShort` |
| Performance | Too many open or timed-out cursors | **Deferred**: the normal value depends on the application; no portable threshold |
| Performance | WiredTiger read or write tickets exhausted | **Deferred**: MongoDB 7.0 and later size the tickets dynamically; a fixed threshold misfires |
| Availability | Replica set members without monitoring data | `MongoDBNodesNotMonitored` |

Also shipped, not counted: `MongoDBHighOperations`

### Elasticsearch

11 of 12 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Cluster unreachable | `ElasticsearchDown`, `ElasticsearchAllDown` |
| Availability | Cluster status red | `ElasticsearchClusterRed` |
| Availability | Fewer data nodes than declared (needs `es_data_nodes`) | `ElasticsearchDataNodeLost` |
| Capacity exhaustion | High heap usage | `ElasticsearchHighHeapUsage` |
| Capacity exhaustion | Low disk space | `ElasticsearchHighDiskUsage` |
| Data safety | Replica shards unassigned (cluster status yellow) | `ElasticsearchClusterYellow`, `ElasticsearchUnassignedShards` |
| Performance | High search latency | `ElasticsearchHighSearchLatency` |
| Performance | High indexing latency | **Deferred**: the normal value depends on document size; no portable threshold |
| Performance | Cluster tasks pile up | `ElasticsearchPendingTasks` |
| Errors | Thread pool rejections | `ElasticsearchThreadPoolRejections` |
| Errors | Circuit breaker tripped | `ElasticsearchCircuitBreakerTripped` |
| Availability | Nodes of the cluster without monitoring data | `ElasticsearchNodesNotMonitored` |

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

10 of 10 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Server down | `TenantExporterAbsent`, `TenantExporterReplicaDown` |
| Availability | Replica is read-only | `ClickHouseReadonlyReplica` |
| Availability | Keeper or ZooKeeper session lost | `ClickHouseKeeperErrors` |
| Capacity exhaustion | Low disk space (only the disk named default) | `ClickHouseHighDiskUsage` |
| Capacity exhaustion | Too many connections | `ClickHouseHighConnections`, `ClickHouseRejectedConnections` |
| Capacity exhaustion | Too many parts in a partition | `ClickHouseHighPartCount` |
| Data safety | Replication queue backlog | `ClickHouseReplicationLag` |
| Data safety | Replicated data loss | `ClickHouseReplicatedDataLoss` |
| Performance | Inserts delayed | `ClickHouseDelayedInserts` |
| Errors | Inserts rejected | `ClickHouseRejectedInserts` |

Also shipped, not counted: `ClickHouseHighQueryRate`, `ClickHouseHighFailedQueryRate`

### Apache Kafka

5 of 6 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Fewer brokers than expected | `KafkaLowBrokerCount` |
| Availability | Partitions without a leader | `KafkaOfflinePartitions` |
| Availability | No active controller | **Deferred**: the metrics come from the broker's JMX; this pack's exporter has none |
| Data safety | Too few in-sync replicas | `KafkaUnderReplicatedPartitions` |
| Performance | Consumer lag | `KafkaHighConsumerLag` |
| Performance | Consumer lag keeps growing | `KafkaConsumerLagGrowing` |

### RabbitMQ

9 of 11 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Node down | `TenantExporterAbsent`, `TenantExporterReplicaDown` |
| Availability | Cluster network partition | `RabbitMQPeerUnreachable` |
| Capacity exhaustion | Memory near the limit | `RabbitMQHighMemory`, `RabbitMQMemoryAlarm` |
| Capacity exhaustion | Low disk space | `RabbitMQDiskAlarm` |
| Capacity exhaustion | File descriptors near the limit | `RabbitMQFileDescriptorsNearLimit` |
| Capacity exhaustion | Too many connections | `RabbitMQHighConnections` |
| Capacity exhaustion | Queue backlog | `RabbitMQHighQueueDepth` |
| Performance | Too many unacknowledged messages | `RabbitMQHighUnackedMessages` |
| Errors | Queue without consumers | **Deferred**: some queues have no consumer on purpose (dead letters, for example); a tenant names the queue in a custom alert |
| Errors | Unroutable messages | **Deferred**: some publishers send unrouted messages on purpose; no portable threshold |
| Availability | Nodes of the cluster without monitoring data | `RabbitMQNodesNotMonitored` |

### JVM

7 of 8 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Application down | `TenantExporterAbsent`, `TenantExporterReplicaDown` |
| Availability | Threads deadlocked (Micrometer needs JvmThreadDeadlockMetrics registered) | `JVMThreadsDeadlocked` |
| Capacity exhaustion | High heap usage | `JVMMemoryPressure` |
| Capacity exhaustion | High non-heap or metaspace usage | `JVMNonHeapNearLimit` |
| Capacity exhaustion | File descriptors near the limit (Micrometer needs FileDescriptorMetrics registered) | `JVMFileDescriptorsNearLimit` |
| Capacity exhaustion | Too many threads | `JVMThreadPoolExhaustion` |
| Performance | Too much time in GC | `JVMHighGCPause` |
| Performance | Many blocked threads | **Deferred**: the normal value depends on the application; no portable threshold |

### Nginx

2 of 4 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Server down | `NginxDown`, `NginxAllDown` |
| Capacity exhaustion | Too many connections | `NginxHighConnections`, `NginxConnectionBacklog` |
| Errors | High 4xx or 5xx ratio | **Deferred**: this pack's exporter reads stub_status, which has neither status codes nor latency; it takes another module |
| Performance | High latency | **Deferred**: this pack's exporter reads stub_status, which has neither status codes nor latency; it takes another module |

Also shipped, not counted: `NginxRequestRateSpike`

### Kubernetes

15 of 17 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Container crash loop | `ContainerCrashLoop` |
| Availability | Image pull failure | `ContainerImagePullFailure` |
| Availability | Container stuck waiting for another reason | `ContainerStuckWaiting` |
| Availability | Pod not ready for long | `PodNotReady` |
| Availability | Multi-replica workload short of ready replicas | `TenantHAReplicasDegraded` |
| Availability | Single-replica workload not ready or pods never created | `PodNotReady`, `WorkloadRolloutStuck` |
| Availability | Rollout stuck | `WorkloadRolloutStuck` |
| Availability | The node running the tenant's pods is down | `NodeNotReady`, `NodeReadinessFlapping` |
| Availability | PVC stays pending | `PersistentVolumeClaimPending` |
| Capacity exhaustion | CPU near the limit or throttled | `PodContainerHighCPU`, `PodContainerCPUThrottled` |
| Capacity exhaustion | Memory near the limit (the container must have one) or OOM-killed | `PodContainerHighMemory`, `ContainerOOMKilled` |
| Capacity exhaustion | Volume space or inodes nearly full | `PersistentVolumeFilling`, `PersistentVolumeFillingCritical` |
| Capacity exhaustion | ResourceQuota used up | `ResourceQuotaNearLimit` |
| Capacity exhaustion | HPA at its maximum | `HorizontalAutoscalerAtMax` |
| Errors | Job failed | `TenantJobFailed` |
| Performance | Job runs too long | **Deferred**: the normal duration depends on the job; no portable threshold |
| Availability | Fewer healthy pods than the PodDisruptionBudget asks for | **Deferred**: happens together with fewer ready replicas; a second alert would only repeat it |

Also shipped, not counted: `KubernetesTenantScopeMissing`, `KubernetesTenantScopeStale`, `NamespaceTenantConflict`, `NamespaceTenantScrapeMismatch`, `VersionAwareThresholdInert`, `ContainerMetricsMissing`, `PodStateMetricsMissing`, `CustomRecipeDiskInert`, `ContainerMemoryLimitMissing`

### Blackbox

4 of 4 covered.

| Failure class | Failure mode | Alert or gap |
|---|---|---|
| Availability | Probe failed (no connection, timeout, certificate not verified) | `BlackboxProbeFailed` |
| Availability | Bad HTTP status | `BlackboxProbeFailed` |
| Availability | TLS certificate about to expire | `BlackboxCertExpirySoon`, `BlackboxCertExpiryCritical` |
| Performance | Slow probe | `BlackboxSlowProbe`, `BlackboxSlowProbeCritical` |
<!-- ALERT_COVERAGE_MODES_END -->

The tables are generated from [`docs/assets/alert-coverage.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/docs/assets/alert-coverage.yaml). When you add, rename or remove an alert, change that file too and run `make alert-coverage`.
