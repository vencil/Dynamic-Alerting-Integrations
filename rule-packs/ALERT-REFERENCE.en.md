---
title: "Rule Pack Alert Reference Guide"
tags: [alerts, reference, rule-packs]
audience: [tenant, sre]
lang: en
---
# Rule Pack Alert Reference Guide

> **Language / 語言：** **English (Current)** | [中文](./ALERT-REFERENCE.md)

This document provides tenants with a unified reference for all alerts across Rule Packs, including alert meanings, trigger conditions, and recommended actions.

**Note**: This guide covers only **user-facing threshold alerts**. Sentinel alerts in the Operational Rule Pack are platform-internal control mechanisms and do not require tenant action.

The *In maintenance* column is each alert's `maintenance` label: `muted` means the rule does not fire while the tenant has `_state_maintenance` on (a `recurring:` window included); `fires` means it still notifies during maintenance. The `for` column is how long the condition must hold before the alert fires, read from the rule file; `0s` fires at once.

---

## MariaDB / MySQL Rule Pack

> This pack's alerts were checked against what `prometheus/mysqld_exporter` v0.21.0 serves for mariadb 11.4.14, percona/percona-server 8.4.13-13.

| Alert Name | Severity | `for` | In maintenance | Trigger Condition | Recommended Action | Related Metric |
|---|---|---|---|---|---|---|
| MariaDBDown | warning | 1m | muted | mysql_up=0 on {{ $labels.instance }}  | Immediately check server status and network connectivity; review system logs | mysql_up |
| MariaDBClusterDown | critical | 1m | fires | No mysqld reports up=1 for tenant {{ $labels.tenant }}  | Immediately check server status and network connectivity; review system logs | mysql_up |
| MariaDBNoPrimary | critical | 2m | fires | All instances are read_only for tenant {{ $labels.tenant }}  | Check alert metrics and review related logs; contact platform team for assistance if needed | mysql_global_variables_read_only |
| MariaDBSemiSyncDegraded | warning | 2m | muted | [tier] {{ $labels.tenant }}: semi-sync fell back to async  | Check alert metrics and review related logs; contact platform team for assistance if needed | mysql_global_variables_rpl_semi_sync_master_enabled |
| MariaDBSemiSyncReplicasGone | critical | 1m | fires | [tier] {{ $labels.tenant }}: no semi-sync replica connected  | Check alert metrics and review related logs; contact platform team for assistance if needed | mysql_global_variables_rpl_semi_sync_master_enabled |
| MariaDBReplicaIOThreadDown | critical | 1m | fires | Replica IO thread is stopped (Slave_IO_Running=No) for tenant {{ $labels.tenant }}  | Immediately check server status and network connectivity; review system logs | mysql_slave_status_slave_io_running |
| MariaDBReplicaSQLThreadDown | critical | 1m | fires | Replica SQL thread is stopped (Slave_SQL_Running=No) for tenant {{ $labels.tenant }}  | Immediately check server status and network connectivity; review system logs | mysql_slave_status_slave_sql_running |
| MariaDBReplicationLag | warning | 2m | muted | [tier] {{ $labels.tenant }}: replication lag threshold breached  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:mysql_replication_lag:max |
| MariaDBReplicationLagCritical | critical | 2m | muted | [tier] {{ $labels.tenant }}: CRITICAL replication lag  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:mysql_replication_lag:max |
| MariaDBHighConnections | warning | 2m | muted | [tier] {{ $labels.tenant }}: connection threshold breached  | Check connection pool configuration and potential leaks; consider increasing max connections | tenant:mysql_connection_usage:percent |
| MariaDBHighConnectionsCritical | critical | 2m | muted | [tier] {{ $labels.tenant }}: critical connection saturation  | Immediate intervention required; check active connections, kill idle sessions; consider app-level throttling | tenant:mysql_connection_usage:percent |
| MariaDBHighThreadsRunning | warning | 2m | muted | [tier] {{ $labels.tenant }}: running-thread saturation (threads_running, NOT host CPU%) breached  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:mysql_threads_running:avg1m |
| MariaDBHighThreadsRunningCritical | critical | 2m | muted | [tier] {{ $labels.tenant }}: CRITICAL running-thread saturation (threads_running, NOT host CPU%)  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:mysql_threads_running:avg1m |
| MariaDBSystemBottleneck | critical | 2m | muted | [tier] {{ $labels.tenant }}: running-thread saturation + connections both exceeded  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:mysql_connection_usage:percent |
| MariaDBRecentRestart | info | 0s | muted | Uptime is only {{ $value }}s (< 5 min) | Check alert metrics and review related logs; contact platform team for assistance if needed | mysql_global_status_uptime |
| MariaDBHighSlowQueries | warning | 5m | muted | [tier] {{ $labels.tenant }}: slow query rate elevated  | Check slow query logs, identify optimization candidates; consider parameter tuning | tenant:mysql_slow_queries:rate5m |
| MariaDBHighAbortedConnections | warning | 5m | muted | [tier] {{ $labels.tenant }}: aborted connection rate elevated  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:mysql_aborted_connections:rate5m |
| MariaDBGaleraNodeNotReady | warning | 2m | muted | [tier] {{ $labels.tenant }}: a Galera node refuses queries  | Check alert metrics and review related logs; contact platform team for assistance if needed | mysql_global_status_wsrep_ready |
| MariaDBGaleraClusterNotReady | critical | 1m | fires | [tier] {{ $labels.tenant }}: every Galera node refuses queries  | Check alert metrics and review related logs; contact platform team for assistance if needed | mysql_global_status_wsrep_ready |
| MariaDBOpenFilesNearLimit | warning | 5m | muted | [tier] {{ $labels.tenant }}: open files near open_files_limit  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:mysql_open_files_usage:ratio |
| MariaDBPreparedStatementsNearLimit | warning | 5m | muted | [tier] {{ $labels.tenant }}: prepared statements near max_prepared_stmt_count  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:mysql_prepared_statement_usage:ratio |
| MariaDBHighInnoDBLogWaits | warning | 5m | muted | [tier] {{ $labels.tenant }}: transactions wait for the InnoDB log buffer  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:mysql_innodb_log_waits:rate5m |
| MariaDBHighHistoryListLength | warning | 15m | muted | [tier] {{ $labels.tenant }}: InnoDB purge is falling behind  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:mysql_innodb_history_list_length:max |
| MariaDBGaleraNodesNotMonitored | warning | 15m | muted | [tier] {{ $labels.tenant }}: some Galera nodes have no exporter  | Check alert metrics and review related logs; contact platform team for assistance if needed | mysql_galera_status_info |
| MariaDBThresholdNotConfigured | info | 30m | muted | {{ $labels.key }}: no threshold, so its alert never fires | Write a threshold for the key in the tenant config to arm it; the root need not declare it first (#4163). Write "disable" if the alert is not wanted, which also ends the notice | user_threshold_unset |

---

## PostgreSQL Rule Pack

> This pack's alerts were checked against what `prometheus-community/postgres_exporter` v0.21.1 serves for postgres 16.15. Start the exporter (the server itself, where there is no separate exporter) with these arguments, in this order, or some alerts have no data: `--collector.postmaster --collector.database_wraparound`.

| Alert Name | Severity | `for` | In maintenance | Trigger Condition | Recommended Action | Related Metric |
|---|---|---|---|---|---|---|
| PostgreSQLDown | warning | 1m | muted | pg_up=0 on {{ $labels.instance }}  | Immediately check server status and network connectivity; review system logs | pg_up |
| PostgreSQLClusterDown | critical | 1m | fires | No PostgreSQL server of tenant {{ $labels.tenant }} in this cluster reports pg_up=1  | Immediately check server status and network connectivity; review system logs | pg_up |
| PostgreSQLNoPrimary | critical | 2m | fires | Every PostgreSQL server that answers for tenant {{ $labels.tenant }} in this cluster is a standby  | Check alert metrics and review related logs; contact platform team for assistance if needed | pg_replication_is_replica |
| PostgreSQLHighConnections | warning | 2m | muted | [tier] {{ $labels.tenant }}: connection usage high  | Check connection pool configuration and potential leaks; consider increasing max connections | tenant:pg_connection_usage:ratio |
| PostgreSQLHighConnectionsCritical | critical | 2m | muted | [tier] {{ $labels.tenant }}: critical connection saturation  | Immediate intervention required; check active connections, kill idle sessions; consider app-level throttling | tenant:pg_connection_usage:ratio |
| PostgreSQLHighReplicationLag | warning | 2m | muted | [tier] {{ $labels.tenant }}: replication lag elevated  | Check replication status and network connectivity; inspect queue buildup | tenant:pg_replication_lag:max |
| PostgreSQLHighReplicationLagCritical | critical | 2m | muted | [tier] {{ $labels.tenant }}: critical replication lag  | Immediately check replica health; consider manual catch-up or resync | tenant:pg_replication_lag:max |
| PostgreSQLHighDeadlocks | warning | 2m | muted | [tier] {{ $labels.tenant }}: deadlocks detected  | Analyze deadlock query logs, adjust application logic to reduce contention; consider increasing lock timeout | tenant:pg_deadlocks:increase5m |
| PostgreSQLHighRollbackRatio | warning | 5m | muted | [tier] {{ $labels.tenant }}: high rollback ratio  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:pg_rollback_ratio:rate5m |
| PostgreSQLRecentRestart | info | 0s | muted | PostgreSQL uptime is only {{ $value \| printf "%.0f" }}s (< 5 min) | Check alert metrics and review related logs; contact platform team for assistance if needed | pg_postmaster_start_time_seconds |
| PostgreSQLRoleChanged | warning | 0s | muted | [tier] {{ $labels.tenant }}: a PostgreSQL server changed role  | Check alert metrics and review related logs; contact platform team for assistance if needed | pg_replication_is_replica |
| PostgreSQLStandbyDisconnected | critical | 5m | muted | [tier] {{ $labels.tenant }}: a standby lost its primary  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:pg_connected_standbys:count |
| PostgreSQLUnusedReplicationSlot | warning | 1h | muted | [tier] {{ $labels.tenant }}: an unused replication slot keeps WAL until the disk is full  | Check alert metrics and review related logs; contact platform team for assistance if needed | pg_replication_slots_active |
| PostgreSQLHighLockUsage | warning | 5m | muted | [tier] {{ $labels.tenant }}: many locks held  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:pg_lock_usage:ratio |
| PostgreSQLLongRunningTransaction | warning | 2m | muted | [tier] {{ $labels.tenant }}: a transaction stays open  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:pg_long_transaction_seconds:max |
| PostgreSQLXIDWraparound | warning | 10m | muted | [tier] {{ $labels.tenant }}: transaction IDs are running out  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:pg_xid_age:ratio |
| PostgreSQLXIDWraparoundCritical | critical | 10m | fires | [tier] {{ $labels.tenant }}: transaction IDs are running out  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:pg_xid_age:ratio |
| PostgreSQLThresholdNotConfigured | info | 30m | muted | {{ $labels.key }}: no threshold, so its alert never fires | Write a threshold for the key in the tenant config to arm it; the root need not declare it first (#4163). Write "disable" if the alert is not wanted, which also ends the notice | user_threshold_unset |

---

## Redis Rule Pack

> This pack's alerts were checked against what `oliver006/redis_exporter` v1.97.0 serves for redis 7.4.11.

| Alert Name | Severity | `for` | In maintenance | Trigger Condition | Recommended Action | Related Metric |
|---|---|---|---|---|---|---|
| RedisDown | warning | 1m | muted | [tier] {{ $labels.tenant }}: Redis {{ $labels.instance }} does not answer its exporter (redis_up=0)  | Immediately check server status and network connectivity; review system logs | redis_up |
| RedisClusterDown | critical | 1m | fires | [tier] {{ $labels.tenant }}: no Redis server answers (redis_up=0 on all of them)  | Immediately check server status and network connectivity; review system logs | redis_up |
| RedisHighMemory | warning | 5m | muted | [tier] {{ $labels.tenant }}: Redis memory threshold breached  | Check resource consumption and optimize configuration; consider increasing memory or enabling compression | tenant:redis_memory_used_bytes:max |
| RedisHighMemoryCritical | critical | 5m | muted | [tier] {{ $labels.tenant }}: Redis memory at critical level  | Check resource consumption and optimize configuration; consider increasing memory or enabling compression | tenant:redis_memory_used_bytes:max |
| RedisHighConnections | warning | 5m | muted | [tier] {{ $labels.tenant }}: Redis connection count high  | Check connection pool configuration and potential leaks; consider increasing max connections | tenant:redis_connected_clients:max |
| RedisHighConnectionsCritical | critical | 5m | muted | [tier] {{ $labels.tenant }}: Redis connections at critical level  | Immediate intervention required; check active connections, kill idle sessions; consider app-level throttling | tenant:redis_connected_clients:max |
| RedisHighKeyEvictions | warning | 5m | muted | [tier] {{ $labels.tenant }}: key eviction rate elevated  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:redis_evicted_keys:rate5m |
| RedisReplicationLag | warning | 2m | muted | [tier] {{ $labels.tenant }}: Redis replication lag  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:redis_replication_lag:max |
| RedisReplicationLagCritical | critical | 2m | muted | [tier] {{ $labels.tenant }}: Redis replica far behind  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:redis_replication_lag:max |
| RedisConnectionSaturation | warning | 5m | muted | [tier] {{ $labels.tenant }}: Redis connections near maxclients  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:redis_connection_usage:ratio |
| RedisMemoryNearMaxmemory | warning | 5m | muted | [tier] {{ $labels.tenant }}: Redis memory near maxmemory under noeviction  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:redis_memory_usage_noeviction:ratio |
| RedisRejectedConnections | critical | 0s | muted | [tier] {{ $labels.tenant }}: Redis refused connections at maxclients  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:redis_rejected_connections:increase5m |
| RedisOOMRejectingWrites | critical | 0s | muted | [tier] {{ $labels.tenant }}: Redis answered OOM to writes  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:redis_oom_errors:increase5m |
| RedisLowHitRatio | warning | 10m | muted | [tier] {{ $labels.tenant }}: low cache hit ratio  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:redis_keyspace_hit_ratio:avg |
| RedisMasterLinkDown | critical | 2m | fires | [tier] {{ $labels.tenant }}: a Redis replica cannot reach its master  | Immediately check server status and network connectivity; review system logs | redis_master_link_up |
| RedisClusterNotOk | critical | 2m | fires | [tier] {{ $labels.tenant }}: part of the hash slots has no serving node  | Check alert metrics and review related logs; contact platform team for assistance if needed | redis_cluster_state |
| RedisClusterNodeNotOk | warning | 15m | muted | [tier] {{ $labels.tenant }}: a Redis node sees no working cluster  | Check alert metrics and review related logs; contact platform team for assistance if needed | redis_cluster_state |
| RedisPersistenceFailing | critical | 5m | fires | [tier] {{ $labels.tenant }}: RDB or AOF writes fail  | Check alert metrics and review related logs; contact platform team for assistance if needed | redis_rdb_last_bgsave_status |
| RedisAOFRewriteFailing | warning | 5m | muted | [tier] {{ $labels.tenant }}: AOF rewrite fails  | Check alert metrics and review related logs; contact platform team for assistance if needed | redis_aof_last_bgrewrite_status |
| RedisClusterNodesNotMonitored | warning | 15m | muted | [tier] {{ $labels.tenant }}: some Redis Cluster nodes have no exporter  | Check alert metrics and review related logs; contact platform team for assistance if needed | redis_cluster_known_nodes |
| RedisThresholdNotConfigured | info | 30m | muted | {{ $labels.key }}: no threshold, so its alert never fires | Write a threshold for the key in the tenant config to arm it; the root need not declare it first (#4163). Write "disable" if the alert is not wanted, which also ends the notice | user_threshold_unset |

---

## MongoDB Rule Pack

> This pack's alerts were checked against what `percona/mongodb_exporter` 0.54.0 serves for mongo 9.0.8. Start the exporter (the server itself, where there is no separate exporter) with these arguments, in this order, or some alerts have no data: `--compatible-mode --collector.diagnosticdata --collector.replicasetstatus`.

| Alert Name | Severity | `for` | In maintenance | Trigger Condition | Recommended Action | Related Metric |
|---|---|---|---|---|---|---|
| MongoDBDown | warning | 1m | muted | mongodb_up=0 on {{ $labels.instance }}  | Immediately check server status and network connectivity; review system logs | mongodb_up |
| MongoDBClusterDown | critical | 1m | fires | No mongod reports up=1 for tenant {{ $labels.tenant }}  | Immediately check server status and network connectivity; review system logs | mongodb_up |
| MongoDBNoPrimary | critical | 2m | fires | Replica-set members are reachable but none is PRIMARY for tenant {{ $labels.tenant }}  | Check alert metrics and review related logs; contact platform team for assistance if needed | mongodb_rs_members_state |
| MongoDBReplicaSetDown | critical | 1m | fires | {{ $value }} members that are down belong to no replica set that is still running: a whole shard, or | Immediately check server status and network connectivity; review system logs | mongodb_up |
| MongoDBHighConnections | warning | 5m | muted | [tier] {{ $labels.tenant }}: MongoDB connection threshold breached  | Check connection pool configuration and potential leaks; consider increasing max connections | tenant:mongodb_connections_current:max |
| MongoDBHighConnectionsCritical | critical | 5m | muted | [tier] {{ $labels.tenant }}: MongoDB connections at critical level  | Immediate intervention required; check active connections, kill idle sessions; consider app-level throttling | tenant:mongodb_connections_current:max |
| MongoDBReplicationLag | warning | 2m | muted | [tier] {{ $labels.tenant }}: MongoDB replication lag  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:mongodb_replication_lag:max |
| MongoDBReplicationLagCritical | critical | 2m | muted | [tier] {{ $labels.tenant }}: MongoDB secondary far behind primary  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:mongodb_replication_lag:max |
| MongoDBHighOperations | warning | 5m | muted | [tier] {{ $labels.tenant }}: MongoDB operation rate elevated  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:mongodb_opcounters:rate5m |
| MongoDBConnectionSaturation | warning | 5m | muted | [tier] {{ $labels.tenant }}: MongoDB connection pool near saturation  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:mongodb_connection_usage:ratio |
| MongoDBMemberUnhealthy | warning | 2m | muted | [tier] {{ $labels.tenant }}: a replica-set member is unreachable  | Check alert metrics and review related logs; contact platform team for assistance if needed | mongodb_rs_members_health |
| MongoDBElection | warning | 0s | muted | [tier] {{ $labels.tenant }}: the replica set elected a primary  | Check alert metrics and review related logs; contact platform team for assistance if needed | mongodb_rs_term |
| MongoDBOplogWindowShort | critical | 5m | muted | [tier] {{ $labels.tenant }}: a member lags by over half the oplog window  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:mongodb_oplog_lag:by_replicaset |
| MongoDBNodesNotMonitored | warning | 15m | muted | [tier] {{ $labels.tenant }}: some MongoDB replica set members have no exporter  | Check alert metrics and review related logs; contact platform team for assistance if needed | mongodb_rs_members_state |
| MongoDBThresholdNotConfigured | info | 30m | muted | {{ $labels.key }}: no threshold, so its alert never fires | Write a threshold for the key in the tenant config to arm it; the root need not declare it first (#4163). Write "disable" if the alert is not wanted, which also ends the notice | user_threshold_unset |

---

## Elasticsearch Rule Pack

> This pack's alerts were checked against what `prometheus-community/elasticsearch_exporter` v1.11.0 serves for elasticsearch 8.19.23. Start the exporter (the server itself, where there is no separate exporter) with these arguments, in this order, or some alerts have no data: `--es.all --es.uri=<server address>`.

| Alert Name | Severity | `for` | In maintenance | Trigger Condition | Recommended Action | Related Metric |
|---|---|---|---|---|---|---|
| ElasticsearchClusterRed | critical | 1m | fires | Cluster health is RED  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:es_cluster_health:status |
| ElasticsearchClusterYellow | warning | 5m | muted | [tier] {{ $labels.tenant }}: ES cluster YELLOW  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:es_cluster_health:status |
| ElasticsearchHighHeapUsage | warning | 5m | muted | [tier] {{ $labels.tenant }}: ES heap usage high  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:es_heap_usage_percent:max |
| ElasticsearchHighHeapUsageCritical | critical | 5m | muted | [tier] {{ $labels.tenant }}: ES heap at critical level  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:es_heap_usage_percent:max |
| ElasticsearchHighDiskUsage | warning | 5m | muted | [tier] {{ $labels.tenant }}: ES disk usage high  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:es_disk_usage_percent:max |
| ElasticsearchHighDiskUsageCritical | critical | 5m | muted | [tier] {{ $labels.tenant }}: ES disk at critical level  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:es_disk_usage_percent:max |
| ElasticsearchHighSearchLatency | warning | 5m | muted | [tier] {{ $labels.tenant }}: ES search latency elevated  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:es_search_latency_ms:avg |
| ElasticsearchHighSearchLatencyCritical | critical | 5m | muted | [tier] {{ $labels.tenant }}: ES search latency at critical level  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:es_search_latency_ms:avg |
| ElasticsearchUnassignedShards | warning | 10m | muted | [tier] {{ $labels.tenant }}: ES unassigned shards  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:es_unassigned_shards:count |
| ElasticsearchPendingTasks | warning | 5m | muted | [tier] {{ $labels.tenant }}: ES pending cluster tasks  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:es_pending_tasks:max |
| ElasticsearchPendingTasksCritical | critical | 5m | muted | [tier] {{ $labels.tenant }}: ES master task backlog at critical level  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:es_pending_tasks:max |
| ElasticsearchDown | warning | 2m | muted | [tier] {{ $labels.tenant }}: Elasticsearch does not answer, or has no elected master  | Immediately check server status and network connectivity; review system logs | elasticsearch_scrape_success |
| ElasticsearchAllDown | critical | 2m | fires | [tier] {{ $labels.tenant }}: Elasticsearch does not answer, or answers without an elected master  | Immediately check server status and network connectivity; review system logs | elasticsearch_scrape_success |
| ElasticsearchDataNodeLost | warning | 5m | muted | [tier] {{ $labels.tenant }}: fewer Elasticsearch data nodes than declared  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:es_data_nodes:min |
| ElasticsearchThreadPoolRejections | warning | 5m | muted | [tier] {{ $labels.tenant }}: Elasticsearch rejects searches or writes  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:es_thread_pool_rejections:increase5m |
| ElasticsearchCircuitBreakerTripped | warning | 5m | muted | [tier] {{ $labels.tenant }}: requests are refused to protect the heap  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:es_breakers_tripped:increase5m |
| ElasticsearchNodesNotMonitored | warning | 15m | muted | [tier] {{ $labels.tenant }}: no disk, heap, thread pool or circuit breaker data of some nodes  | Check alert metrics and review related logs; contact platform team for assistance if needed | elasticsearch_cluster_health_number_of_nodes |
| ElasticsearchThresholdNotConfigured | info | 30m | muted | {{ $labels.key }}: no threshold, so its alert never fires | Write a threshold for the key in the tenant config to arm it; the root need not declare it first (#4163). Write "disable" if the alert is not wanted, which also ends the notice | user_threshold_unset |

---

## Oracle Database Rule Pack

| Alert Name | Severity | `for` | In maintenance | Trigger Condition | Recommended Action | Related Metric |
|---|---|---|---|---|---|---|
| OracleDatabaseDown | critical | 15s | fires | The Oracle liveness query has not succeeded for 90s on {{ $labels.instance }} | Immediately check server status and network connectivity; review system logs | query_timestamp |
| OracleQueryStalled | warning | 5m | muted | [tier] {{ $labels.tenant }}: query {{ $labels.query }} stopped while the database answers  | Check alert metrics and review related logs; contact platform team for assistance if needed | queries_total |
| OracleHighActiveSessions | warning | 5m | muted | [tier] {{ $labels.tenant }}: Oracle active sessions elevated  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:oracle_sessions_active:max |
| OracleHighActiveSessionsCritical | critical | 5m | muted | [tier] {{ $labels.tenant }}: Oracle active sessions at critical level  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:oracle_sessions_active:max |
| OracleTablespaceAlmostFull | warning | 5m | muted | [tier] {{ $labels.tenant }}: Oracle tablespace nearing capacity  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:oracle_tablespace_used_percent:max |
| OracleTablespaceAlmostFullCritical | critical | 5m | muted | [tier] {{ $labels.tenant }}: Oracle tablespace almost out of space  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:oracle_tablespace_used_percent:max |
| OracleHighWaitTime | warning | 5m | muted | [tier] {{ $labels.tenant }}: Oracle wait time elevated  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:oracle_wait_time:rate5m |
| OracleHighProcessCount | warning | 5m | muted | [tier] {{ $labels.tenant }}: Oracle processes near the PROCESSES limit  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:oracle_process_usage:percent |
| OracleHighPGAUsage | warning | 10m | muted | [tier] {{ $labels.tenant }}: Oracle PGA near PGA_AGGREGATE_LIMIT  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:oracle_pga_usage:percent |
| OracleHighHardParseTime | warning | 10m | muted | [tier] {{ $labels.tenant }}: Oracle hard parse share of DB time high  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:oracle_hard_parse_time:percent |
| OraclePGALimitNotSet | info | 30m | muted | {{ $labels.tenant }}: PGA_AGGREGATE_LIMIT is 0, so OracleHighPGAUsage cannot fire  | Set PGA_AGGREGATE_LIMIT on the database the instance label names, and its PGA share is computed again; write "disable" for oracle_pga_usage_percent if the PGA alert is not wanted, which also ends the notice | oracledb_pga_aggregate_limit_bytes |
| OracleHighSessionUtilization | warning | 5m | muted | [tier] {{ $labels.tenant }}: Oracle session limit approaching  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:oracle_session_utilization:ratio |
| OracleThresholdNotConfigured | info | 30m | muted | {{ $labels.key }}: no threshold, so its alert never fires | Write a threshold for the key in the tenant config to arm it; the root need not declare it first (#4163). Write "disable" if the alert is not wanted, which also ends the notice | user_threshold_unset |

---

## IBM DB2 Rule Pack

| Alert Name | Severity | `for` | In maintenance | Trigger Condition | Recommended Action | Related Metric |
|---|---|---|---|---|---|---|
| DB2DatabaseDown | critical | 15s | fires | The DB2 liveness query has not succeeded for 90s on {{ $labels.instance }} | Immediately check server status and network connectivity; review system logs | query_timestamp |
| DB2QueryStalled | warning | 5m | muted | [tier] {{ $labels.tenant }}: query {{ $labels.query }} stopped while the database answers  | Check alert metrics and review related logs; contact platform team for assistance if needed | queries_total |
| DB2HighConnections | warning | 5m | muted | [tier] {{ $labels.tenant }}: DB2 connection usage high  | Check connection pool configuration and potential leaks; consider increasing max connections | tenant:db2_connections_active:max |
| DB2HighConnectionsCritical | critical | 5m | muted | [tier] {{ $labels.tenant }}: DB2 connections at critical level  | Immediate intervention required; check active connections, kill idle sessions; consider app-level throttling | tenant:db2_connections_active:max |
| DB2LowBufferpoolHitRatio | warning | 10m | muted | [tier] {{ $labels.tenant }}: DB2 bufferpool hit ratio low  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:db2_bufferpool_hit_ratio:min |
| DB2HighLogUsage | warning | 5m | muted | [tier] {{ $labels.tenant }}: DB2 transaction log usage high  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:db2_log_usage_percent:max |
| DB2HighDeadlockRate | warning | 2m | muted | [tier] {{ $labels.tenant }}: DB2 deadlocks elevated  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:db2_deadlocks:increase5m |
| DB2TablespaceAlmostFull | warning | 5m | muted | [tier] {{ $labels.tenant }}: DB2 tablespace nearing capacity  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:db2_tablespace_used_percent:max |
| DB2StoragePathAlmostFull | warning | 5m | muted | [tier] {{ $labels.tenant }}: DB2 storage path file system nearing capacity  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:db2_storage_path_used_percent:max |
| DB2HighLockWaitTime | warning | 5m | muted | [tier] {{ $labels.tenant }}: DB2 lock wait time high  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:db2_lock_wait_time:rate5m |
| DB2HighLockWaitTimeCritical | critical | 5m | muted | [tier] {{ $labels.tenant }}: DB2 lock waits at critical level  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:db2_lock_wait_time:rate5m |
| DB2HighSortOverflow | warning | 10m | muted | [tier] {{ $labels.tenant }}: DB2 sort overflow ratio high  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:db2_sort_overflow_ratio:avg |
| DB2ThresholdNotConfigured | info | 30m | muted | {{ $labels.key }}: no threshold, so its alert never fires | Write a threshold for the key in the tenant config to arm it; the root need not declare it first (#4163). Write "disable" if the alert is not wanted, which also ends the notice | user_threshold_unset |

---

## ClickHouse Rule Pack

> This pack's alerts were checked against what `clickhouse/clickhouse-server` 25.8.33.6 serves. Start the exporter (the server itself, where there is no separate exporter) with these arguments, in this order, or some alerts have no data: `-- --prometheus.endpoint=/metrics --prometheus.port=9363`.

| Alert Name | Severity | `for` | In maintenance | Trigger Condition | Recommended Action | Related Metric |
|---|---|---|---|---|---|---|
| ClickHouseHighQueryRate | warning | 5m | muted | [tier] {{ $labels.tenant }}: ClickHouse query rate elevated  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:clickhouse_queries:rate5m |
| ClickHouseHighConnections | warning | 5m | muted | [tier] {{ $labels.tenant }}: ClickHouse connections exceeded  | Check connection pool configuration and potential leaks; consider increasing max connections | tenant:clickhouse_active_connections:max |
| ClickHouseHighConnectionsCritical | critical | 5m | muted | [tier] {{ $labels.tenant }}: ClickHouse connections at critical level  | Immediate intervention required; check active connections, kill idle sessions; consider app-level throttling | tenant:clickhouse_active_connections:max |
| ClickHouseHighPartCount | warning | 10m | muted | [tier] {{ $labels.tenant }}: ClickHouse partition merge pressure  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:clickhouse_max_part_count:max |
| ClickHouseReplicationLag | warning | 5m | muted | [tier] {{ $labels.tenant }}: ClickHouse replication queue high  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:clickhouse_replication_queue:max |
| ClickHouseHighFailedQueryRate | warning | 5m | muted | Failed query rate: {{ $value \| printf "%.1f" }} queries/sec | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:clickhouse_failed_queries:rate5m |
| ClickHouseRejectedConnections | critical | 0s | muted | [tier] {{ $labels.tenant }}: ClickHouse refused connections  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:clickhouse_rejected_connections:increase5m |
| ClickHouseRejectedInserts | critical | 0s | muted | [tier] {{ $labels.tenant }}: ClickHouse rejected INSERTs with Too many parts  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:clickhouse_rejected_inserts:increase5m |
| ClickHouseHighDiskUsage | warning | 5m | muted | [tier] {{ $labels.tenant }}: ClickHouse disk filling  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:clickhouse_disk_usage_percent:max |
| ClickHouseHighDiskUsageCritical | critical | 5m | muted | [tier] {{ $labels.tenant }}: ClickHouse disk almost full  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:clickhouse_disk_usage_percent:max |
| ClickHouseReadonlyReplica | critical | 5m | muted | [tier] {{ $labels.tenant }}: replicated tables refuse INSERTs  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:clickhouse_readonly_replica:max |
| ClickHouseKeeperErrors | warning | 10m | muted | [tier] {{ $labels.tenant }}: ClickHouse keeps failing to talk to Keeper or ZooKeeper  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:clickhouse_keeper_errors:increase5m |
| ClickHouseDelayedInserts | warning | 10m | muted | [tier] {{ $labels.tenant }}: INSERTs are delayed for too many parts  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:clickhouse_delayed_inserts:increase5m |
| ClickHouseReplicatedDataLoss | critical | 0s | fires | [tier] {{ $labels.tenant }}: a data part is on no replica any more  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:clickhouse_replicated_data_loss:increase5m |
| ClickHouseThresholdNotConfigured | info | 30m | muted | {{ $labels.key }}: no threshold, so its alert never fires | Write a threshold for the key in the tenant config to arm it; the root need not declare it first (#4163). Write "disable" if the alert is not wanted, which also ends the notice | user_threshold_unset |

---

## Apache Kafka Rule Pack

> This pack's alerts were checked against what `danielqsj/kafka-exporter` v1.11.0 serves for apache/kafka 4.4.0. Start the exporter (the server itself, where there is no separate exporter) with these arguments, in this order, or some alerts have no data: `--kafka.server=<server address>`.

| Alert Name | Severity | `for` | In maintenance | Trigger Condition | Recommended Action | Related Metric |
|---|---|---|---|---|---|---|
| KafkaHighConsumerLag | warning | 2m | muted | [tier] {{ $labels.tenant }}: consumer lag elevated  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant_consumergroup:kafka_consumer_lag:max |
| KafkaHighConsumerLagCritical | critical | 2m | muted | [tier] {{ $labels.tenant }}: critical consumer lag  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant_consumergroup:kafka_consumer_lag:max |
| KafkaUnderReplicatedPartitions | warning | 5m | muted | [tier] {{ $labels.tenant }}: under-replicated partitions  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:kafka_under_replicated_partitions:sum |
| KafkaUnderReplicatedPartitionsCritical | critical | 5m | muted | [tier] {{ $labels.tenant }}: critical under-replication  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:kafka_under_replicated_partitions:sum |
| KafkaLowBrokerCount | warning | 2m | muted | [tier] {{ $labels.tenant }}: broker count below minimum  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:kafka_broker_count:max |
| KafkaOfflinePartitions | critical | 3m | muted | [tier] {{ $labels.tenant }}: partitions without a leader accept no reads or writes  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:kafka_offline_partitions:sum |
| KafkaConsumerLagGrowing | warning | 15m | muted | [tier] {{ $labels.tenant }}: consumer group {{ $labels.consumergroup }} does not keep up  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant_consumergroup_topic:kafka_consumer_behind_seconds:max |
| KafkaThresholdNotConfigured | info | 30m | muted | {{ $labels.key }}: no threshold, so its alert never fires | Write a threshold for the key in the tenant config to arm it; the root need not declare it first (#4163). Write "disable" if the alert is not wanted, which also ends the notice | user_threshold_unset |

---

## RabbitMQ Rule Pack

> This pack's alerts were checked against what `rabbitmq` 4.4.1 serves. The server's configuration file must hold these lines, or some alerts have no data: `prometheus.return_per_object_metrics = true`.

| Alert Name | Severity | `for` | In maintenance | Trigger Condition | Recommended Action | Related Metric |
|---|---|---|---|---|---|---|
| RabbitMQHighQueueDepth | warning | 2m | muted | [tier] {{ $labels.tenant }}: queue depth threshold exceeded  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:rabbitmq_queue_messages:max |
| RabbitMQHighQueueDepthCritical | critical | 2m | muted | [tier] {{ $labels.tenant }}: critical queue depth  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:rabbitmq_queue_messages:max |
| RabbitMQHighMemory | warning | 2m | muted | [tier] {{ $labels.tenant }}: RabbitMQ memory usage high  | Check resource consumption and optimize configuration; consider increasing memory or enabling compression | tenant:rabbitmq_node_mem_percent:ratio |
| RabbitMQHighMemoryCritical | critical | 2m | muted | [tier] {{ $labels.tenant }}: critical RabbitMQ memory  | Check resource consumption and optimize configuration; consider increasing memory or enabling compression | tenant:rabbitmq_node_mem_percent:ratio |
| RabbitMQHighConnections | warning | 2m | muted | [tier] {{ $labels.tenant }}: RabbitMQ connection count high  | Check connection pool configuration and potential leaks; consider increasing max connections | tenant:rabbitmq_connections:max |
| RabbitMQHighConnectionsCritical | critical | 2m | muted | [tier] {{ $labels.tenant }}: critical connection count  | Immediate intervention required; check active connections, kill idle sessions; consider app-level throttling | tenant:rabbitmq_connections:max |
| RabbitMQHighUnackedMessages | warning | 5m | muted | [tier] {{ $labels.tenant }}: unacked messages piling up  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:rabbitmq_unacked_messages:max |
| RabbitMQHighUnackedMessagesCritical | critical | 5m | muted | [tier] {{ $labels.tenant }}: critical unacked backlog  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:rabbitmq_unacked_messages:max |
| RabbitMQMemoryAlarm | critical | 1m | muted | [tier] {{ $labels.tenant }}: RabbitMQ memory alarm  | Free memory (drain queues, add consumers) or raise vm_memory_high_watermark; a watermark of 0 blocks publishers by design | tenant:rabbitmq_memory_alarm:max |
| RabbitMQDiskAlarm | critical | 1m | muted | [tier] {{ $labels.tenant }}: RabbitMQ disk alarm  | Free disk space on the node (purge or move data, grow the volume); lowering disk_free_limit only narrows the margin before the disk fills | tenant:rabbitmq_disk_alarm:max |
| RabbitMQPeerUnreachable | critical | 5m | muted | [tier] {{ $labels.tenant }}: a RabbitMQ cluster member is down or cut off by a network partition  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:rabbitmq_unreachable_peers:max |
| RabbitMQFileDescriptorsNearLimit | warning | 5m | muted | [tier] {{ $labels.tenant }}: at the limit RabbitMQ accepts no new connection  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:rabbitmq_fd_usage:ratio |
| RabbitMQNodesNotMonitored | warning | 15m | muted | [tier] {{ $labels.tenant }}: some RabbitMQ nodes are not scraped  | Check alert metrics and review related logs; contact platform team for assistance if needed | erlang_vm_dist_node_state |
| RabbitMQThresholdNotConfigured | info | 30m | muted | {{ $labels.key }}: no threshold, so its alert never fires | Write a threshold for the key in the tenant config to arm it; the root need not declare it first (#4163). Write "disable" if the alert is not wanted, which also ends the notice | user_threshold_unset |

---

## JVM Rule Pack

> This pack's alerts were checked against what `prometheus/client_java` (on eclipse-temurin 25.0.5.1_2-jdk) serves. The metrics come from libraries inside the application; the check ran with: `io.prometheus:prometheus-metrics-instrumentation-jvm:1.10.0` `io.prometheus:prometheus-metrics-core:1.10.0` `io.prometheus:prometheus-metrics-model:1.10.0` `io.prometheus:prometheus-metrics-config:1.10.0` `io.prometheus:prometheus-metrics-exposition-textformats:1.10.0`.

> This pack's alerts were checked against what `Micrometer` (on eclipse-temurin 25.0.5.1_2-jdk) serves. The metrics come from libraries inside the application; the check ran with: `io.micrometer:micrometer-registry-prometheus:1.17.2` `io.micrometer:micrometer-core:1.17.2` `io.micrometer:micrometer-commons:1.17.2` `io.micrometer:micrometer-observation:1.17.2` `io.prometheus:prometheus-metrics-core:1.7.0` `io.prometheus:prometheus-metrics-model:1.7.0` `io.prometheus:prometheus-metrics-config:1.7.0` `io.prometheus:prometheus-metrics-exposition-textformats:1.7.0`.

| Alert Name | Severity | `for` | In maintenance | Trigger Condition | Recommended Action | Related Metric |
|---|---|---|---|---|---|---|
| JVMHighGCPause | warning | 5m | muted | [tier] {{ $labels.tenant }}: GC time elevated on the busiest JVM  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:jvm_gc_time:percent |
| JVMHighGCPauseCritical | critical | 3m | muted | [tier] {{ $labels.tenant }}: critical GC time on the busiest JVM  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:jvm_gc_time:percent |
| JVMMemoryPressure | warning | 5m | muted | [tier] {{ $labels.tenant }}: heap memory pressure  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:jvm_memory_used:percent |
| JVMMemoryPressureCritical | critical | 3m | muted | [tier] {{ $labels.tenant }}: critical heap pressure  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:jvm_memory_used:percent |
| JVMThreadPoolExhaustion | warning | 5m | muted | [tier] {{ $labels.tenant }}: thread pool saturation  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:jvm_threads:current |
| JVMThreadPoolExhaustionCritical | critical | 3m | muted | [tier] {{ $labels.tenant }}: critical thread exhaustion  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:jvm_threads:current |
| JVMThreadsDeadlocked | warning | 5m | muted | [tier] {{ $labels.tenant }}: deadlocked threads never recover on their own  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:jvm_threads_deadlocked:max |
| JVMNonHeapNearLimit | warning | 10m | muted | [tier] {{ $labels.tenant }}: metaspace, class space or code cache almost full  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:jvm_nonheap_used:percent |
| JVMFileDescriptorsNearLimit | warning | 5m | muted | [tier] {{ $labels.tenant }}: at the limit the application can open no file or connection  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:jvm_fd_usage:ratio |
| JVMThresholdNotConfigured | info | 30m | muted | {{ $labels.key }}: no threshold, so its alert never fires | Write a threshold for the key in the tenant config to arm it; the root need not declare it first (#4163). Write "disable" if the alert is not wanted, which also ends the notice | user_threshold_unset |

---

## Nginx Rule Pack

> This pack's alerts were checked against what `nginx/nginx-prometheus-exporter` 1.5.3 serves for nginx 1.30.6.

| Alert Name | Severity | `for` | In maintenance | Trigger Condition | Recommended Action | Related Metric |
|---|---|---|---|---|---|---|
| NginxHighConnections | warning | 5m | muted | [tier] {{ $labels.tenant }}: Nginx connection threshold exceeded  | Check connection pool configuration and potential leaks; consider increasing max connections | tenant:nginx_connections_active:max |
| NginxHighConnectionsCritical | critical | 3m | muted | [tier] {{ $labels.tenant }}: critical Nginx connection saturation  | Immediate intervention required; check active connections, kill idle sessions; consider app-level throttling | tenant:nginx_connections_active:max |
| NginxRequestRateSpike | warning | 5m | muted | [tier] {{ $labels.tenant }}: request rate spike  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:nginx_requests:rate5m |
| NginxRequestRateSpikeCritical | critical | 3m | muted | [tier] {{ $labels.tenant }}: critical request rate  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:nginx_requests:rate5m |
| NginxConnectionBacklog | warning | 5m | muted | [tier] {{ $labels.tenant }}: connection backlog building  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:nginx_connections_waiting:max |
| NginxConnectionBacklogCritical | critical | 3m | muted | [tier] {{ $labels.tenant }}: critical connection backlog  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:nginx_connections_waiting:max |
| NginxDown | warning | 1m | muted | [tier] {{ $labels.tenant }}: an Nginx instance does not answer its status page  | Immediately check server status and network connectivity; review system logs | nginx_up |
| NginxAllDown | critical | 1m | fires | [tier] {{ $labels.tenant }}: every Nginx instance is down  | Immediately check server status and network connectivity; review system logs | nginx_up |
| NginxThresholdNotConfigured | info | 30m | muted | {{ $labels.key }}: no threshold, so its alert never fires | Write a threshold for the key in the tenant config to arm it; the root need not declare it first (#4163). Write "disable" if the alert is not wanted, which also ends the notice | user_threshold_unset |

---

## Blackbox Rule Pack

> This pack's alerts were checked against what `prometheus/blackbox_exporter` v0.30.0 serves for nginx 1.30.6.

| Alert Name | Severity | `for` | In maintenance | Trigger Condition | Recommended Action | Related Metric |
|---|---|---|---|---|---|---|
| BlackboxProbeFailed | critical | 2m | fires | [tier] {{ $labels.tenant }}: endpoint {{ $labels.instance }} fails its probes  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant_instance:probe_success:avg5m |
| BlackboxCertExpirySoon | warning | 15m | muted | [tier] {{ $labels.tenant }}: the certificate of {{ $labels.instance }} expires soon  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant_instance:probe_cert_remaining_days:min |
| BlackboxCertExpiryCritical | critical | 15m | fires | [tier] {{ $labels.tenant }}: the certificate of {{ $labels.instance }} expires within 3 days  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant_instance:probe_cert_remaining_days:min |
| BlackboxSlowProbe | warning | 5m | muted | [tier] {{ $labels.tenant }}: endpoint {{ $labels.instance }} answers slowly  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant_instance:probe_duration_seconds:avg5m |
| BlackboxSlowProbeCritical | critical | 5m | muted | [tier] {{ $labels.tenant }}: endpoint {{ $labels.instance }} answers slowly  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant_instance:probe_duration_seconds:avg5m |
| BlackboxThresholdNotConfigured | info | 30m | muted | {{ $labels.key }}: no threshold, so its alert never fires | Write a threshold for the key in the tenant config to arm it; the root need not declare it first (#4163). Write "disable" if the alert is not wanted, which also ends the notice | user_threshold_unset |

---

## Kubernetes Rule Pack

| Alert Name | Severity | `for` | In maintenance | Trigger Condition | Recommended Action | Related Metric |
|---|---|---|---|---|---|---|
| KubernetesTenantScopeMissing | warning | 10m | fires | Cluster {{ $labels.da_cluster }} sends no tenant set  | Check alert metrics and review related logs; contact platform team for assistance if needed | up |
| KubernetesTenantScopeStale | warning | 15m | fires | Cluster {{ $labels.da_cluster }} maps a namespace to another tenant than conf.d does  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:namespace_declared:info |
| NamespaceTenantConflict | warning | 15m | fires | Namespace {{ $labels.tenant_namespace }} is served as {{ $value }} tenants'  | Check alert metrics and review related logs; contact platform team for assistance if needed | da_tenant_namespace |
| NamespaceTenantScrapeMismatch | warning | 15m | fires | {{ $labels.namespace }} is scraped as {{ $labels.scraped_tenant }}, conf.d names another tenant  | Check alert metrics and review related logs; contact platform team for assistance if needed | up |
| PodContainerHighCPU | warning | 2m | muted | [tier] {{ $labels.tenant }}: container CPU pressure  | Check alert metrics and review related logs; contact platform team for assistance if needed | rule_pack_kubernetes:pod_container_high_cpu_warning:core |
| PodContainerHighCPUCritical | critical | 2m | muted | [tier] {{ $labels.tenant }}: container CPU CRITICAL  | Check alert metrics and review related logs; contact platform team for assistance if needed | rule_pack_kubernetes:pod_container_high_cpu_critical:core |
| PodContainerHighMemory | warning | 2m | muted | [tier] {{ $labels.tenant }}: container memory pressure  | Check resource consumption and optimize configuration; consider increasing memory or enabling compression | rule_pack_kubernetes:pod_container_high_memory_warning:core |
| PodContainerHighMemoryCritical | critical | 2m | muted | [tier] {{ $labels.tenant }}: container memory CRITICAL  | Check resource consumption and optimize configuration; consider increasing memory or enabling compression | rule_pack_kubernetes:pod_container_high_memory_critical:core |
| PodContainerCPUThrottled | warning | 15m | muted | [tier] {{ $labels.tenant }}: sustained CFS throttling  | Check alert metrics and review related logs; contact platform team for assistance if needed | rule_pack_kubernetes:pod_cpu_throttled_warning:core |
| PodContainerCPUThrottledCritical | critical | 15m | muted | [tier] {{ $labels.tenant }}: CFS throttling CRITICAL  | Check alert metrics and review related logs; contact platform team for assistance if needed | rule_pack_kubernetes:pod_cpu_throttled_critical:core |
| ContainerOOMKilled | warning | 30s | muted | [tier] {{ $labels.tenant }}: kernel OOM-killed a container in the last hour  | Check alert metrics and review related logs; contact platform team for assistance if needed | rule_pack_kubernetes:container_oom_killed_warning:core |
| ContainerOOMKilledCritical | critical | 30s | muted | [tier] {{ $labels.tenant }}: >=3 OOM kills on one container within 1h  | Check alert metrics and review related logs; contact platform team for assistance if needed | rule_pack_kubernetes:container_oom_killed_critical:core |
| ContainerCrashLoop | critical | 30s | muted | [tier] {{ $labels.tenant }}: crash loop detected  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:container_crashloop_waiting:by_container |
| ContainerImagePullFailure | warning | 30s | muted | [tier] {{ $labels.tenant }}: image pull failing  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:container_waiting_reason:count |
| VersionAwareThresholdInert | warning | 10m | fires | kube-state-metrics exposes no pod labels, so version-specific CPU thresholds never match  | Check alert metrics and review related logs; contact platform team for assistance if needed | user_threshold |
| ContainerMetricsMissing | warning | 1m | muted | [tier] {{ $labels.tenant }}: {{ $value }} running container(s) with no cAdvisor sample for 5m  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:containers_without_metrics:count |
| ContainerMemoryLimitMissing | info | 30m | muted | [tier] {{ $labels.tenant }}: {{ $value }} running container(s) without a memory limit  | Set resources.limits.memory on the listed containers and the memory alerts cover them; set _state_unset_thresholds to disable if the notice is not wanted, which also ends the ThresholdNotConfigured notices | tenant:containers_without_memory_limit:count |
| PodStateMetricsMissing | warning | 5m | muted | [tier] {{ $labels.tenant }}: kube-state-metrics shows no pod while {{ $value }} container(s) run  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:container_metrics:count |
| CustomRecipeDiskInert | warning | 15m | muted | [SRE] {{ $labels.tenant }} disk recipe inert  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:kube_pods_running:count |
| NodeNotReady | warning | 3m | muted | [tier] {{ $labels.tenant }}: node {{ $labels.node }} NotReady  | Check alert metrics and review related logs; contact platform team for assistance if needed | rule_pack_kubernetes:node_not_ready:core |
| NodeReadinessFlapping | warning | 15m | muted | [tier] {{ $labels.tenant }}: node {{ $labels.node }} readiness flapping, more than 2 changes in 15m  | Check alert metrics and review related logs; contact platform team for assistance if needed | rule_pack_kubernetes:node_readiness_flapping:core |
| TenantHAReplicasDegraded | warning | 15m | muted | [tier] {{ $labels.tenant }}: ready replicas < desired on an HA set (≥2)  | Check alert metrics and review related logs; contact platform team for assistance if needed | rule_pack_kubernetes:ha_replicas_degraded:by_kind |
| PodNotReady | warning | 1m | muted | [tier] {{ $labels.tenant }}: pods not ready for 15 minutes  | Check alert metrics and review related logs; contact platform team for assistance if needed | rule_pack_kubernetes:pod_not_ready:by_pod |
| ContainerStuckWaiting | warning | 1m | muted | [tier] {{ $labels.tenant }}: containers cannot start  | Check alert metrics and review related logs; contact platform team for assistance if needed | rule_pack_kubernetes:container_stuck_waiting:by_container |
| WorkloadRolloutStuck | warning | 15m | muted | [tier] {{ $labels.tenant }}: a rollout makes no progress  | Check alert metrics and review related logs; contact platform team for assistance if needed | rule_pack_kubernetes:rollout_stuck:by_workload |
| TenantJobFailed | warning | 5m | muted | [tier] {{ $labels.tenant }}: a Job failed, or a CronJob's last run did  | Check alert metrics and review related logs; contact platform team for assistance if needed | rule_pack_kubernetes:job_failed:by_job |
| HorizontalAutoscalerAtMax | warning | 15m | muted | [tier] {{ $labels.tenant }}: likely more load than maxReplicas can take  | Check alert metrics and review related logs; contact platform team for assistance if needed | rule_pack_kubernetes:hpa_at_max:by_hpa |
| PersistentVolumeClaimPending | warning | 15m | muted | [tier] {{ $labels.tenant }}: a claim in use has no volume  | Check alert metrics and review related logs; contact platform team for assistance if needed | rule_pack_kubernetes:pvc_pending:by_claim |
| ResourceQuotaNearLimit | warning | 15m | muted | [tier] {{ $labels.tenant }}: at the limit new pods are refused  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:quota_usage_percent:max |
| PersistentVolumeFilling | warning | 5m | muted | [tier] {{ $labels.tenant }}: a volume runs out of space or inodes  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:volume_usage_percent:max |
| PersistentVolumeFillingCritical | critical | 5m | muted | [tier] {{ $labels.tenant }}: a volume is almost out of space or inodes  | Check alert metrics and review related logs; contact platform team for assistance if needed | tenant:volume_usage_percent:max |

---

## Exporter Liveness Rule Pack

| Alert Name | Severity | `for` | In maintenance | Trigger Condition | Recommended Action | Related Metric |
|---|---|---|---|---|---|---|
| TenantExporterAbsent | critical | 3m | fires | [tier] {{ $labels.tenant }}: no {{ $labels.pack }} exporter has answered a scrape for 3m  | Verify component is running and configured correctly; check component logs | tenant_expected_exporter |
| TenantExporterReplicaDown | warning | 10m | muted | [tier] {{ $labels.tenant }}: target {{ $labels.instance }} down 10m while another is up  | Immediately check server status and network connectivity; review system logs | up |
| TenantExporterUndeclared | warning | 15m | muted | [tier] {{ $labels.tenant }}: a {{ $labels.pack }} exporter answers but _expected_exporters omits it  | Check alert metrics and review related logs; contact platform team for assistance if needed | pg_up |
| PartitionOwnerConflict | warning | 10m | muted | [tier] {{ $labels.tenant }}: one partition handed to more than one tenant in _partition_owners  | Check alert metrics and review related logs; contact platform team for assistance if needed | da_partition_owner |
| PartitionOwnerUnmatched | warning | 30m | muted | [tier] {{ $labels.tenant }}: a _partition_owners tablespace its database does not serve  | Check alert metrics and review related logs; contact platform team for assistance if needed | da_partition_owner |
| PartitionOwnerDatabaseUnseen | warning | 30m | muted | [tier] {{ $labels.tenant }}: a _partition_owners db_name no exporter series carries  | Check alert metrics and review related logs; contact platform team for assistance if needed | da_partition_owner |
| PartitionOwnerDatabaseAmbiguous | warning | 15m | muted | [tier] {{ $labels.tenant }}: a _partition_owners db_name shared by more than one database  | Check alert metrics and review related logs; contact platform team for assistance if needed | oracledb_tablespace_used_percent |

---

## Operational Rule Pack

| Alert Name | Severity | `for` | In maintenance | Trigger Condition | Recommended Action | Related Metric |
|---|---|---|---|---|---|---|
| TenantSilentWarning | none | 0s | fires | [tier] {{ $labels.tenant }}: silent mode on for warning  | Check alert metrics and review related logs; contact platform team for assistance if needed | user_silent_mode |
| TenantSilentCritical | none | 0s | fires | [tier] {{ $labels.tenant }}: silent mode on for critical  | Check alert metrics and review related logs; contact platform team for assistance if needed | user_silent_mode |
| TenantConfigEvent | warning | 0s | fires | [tier] {{ $labels.tenant }}: timed config expired and was deactivated ({{ $labels.event }})  | Check alert metrics and review related logs; contact platform team for assistance if needed | da_config_event |

---
