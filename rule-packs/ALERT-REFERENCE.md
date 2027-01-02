---
title: "Rule Pack 告警參考指南 (Alert Reference Guide)"
tags: [alerts, reference, rule-packs]
audience: [tenant, sre]
lang: zh
---
# Rule Pack 告警參考指南 (Alert Reference Guide)

> **Language / 語言：** **中文 (Current)** | [English](./ALERT-REFERENCE.en.md)

本文件為租戶提供各 Rule Pack 中所有告警的統一參考，包括告警含義、觸發條件和建議動作。

**注意**: 本指南僅涵蓋**使用者導向的閾值告警** (threshold alerts)。Operational Rule Pack 的 sentinel 告警為平台內部控制機制，不需要租戶操作。

「維護期間」一欄取自每條告警的 `maintenance` label：`靜音` 表示租戶開啟 `_state_maintenance`（含 `recurring:` 週期窗）時這條不觸發，`照常觸發` 表示維護期間仍會通知。`for` 欄是條件要持續多久才告警，取自規則檔；`0s` 表示立刻告警。

---

## MariaDB / MySQL Rule Pack

> 本 pack 的告警以 `prometheus/mysqld_exporter` v0.21.0 的實際輸出核對過（對象：mariadb 11.4.14、percona/percona-server 8.4.13-13）。

| 告警名稱 | 嚴重度 | `for` | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|---|
| MariaDBDown | warning | 1m | 靜音 | {{ $labels.instance }} 的 mysql_up=0  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | mysql_up |
| MariaDBClusterDown | critical | 1m | 照常觸發 | 租戶 {{ $labels.tenant }} 沒有任何 mysqld 回報 up=1  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | mysql_up |
| MariaDBNoPrimary | critical | 2m | 照常觸發 | 租戶 {{ $labels.tenant }} 的所有實例皆為 read_only  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | mysql_global_variables_read_only |
| MariaDBSemiSyncDegraded | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}：semi-sync 已退回 async  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | mysql_global_variables_rpl_semi_sync_master_enabled |
| MariaDBSemiSyncReplicasGone | critical | 1m | 照常觸發 | [tier] {{ $labels.tenant }}：沒有任何 semi-sync replica 連線  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | mysql_global_variables_rpl_semi_sync_master_enabled |
| MariaDBReplicaIOThreadDown | critical | 1m | 照常觸發 | 租戶 {{ $labels.tenant }} 的 replica IO 執行緒已停止（Slave_IO_Running=No） | 立即檢查伺服器狀態、網路連線；查看系統日誌 | mysql_slave_status_slave_io_running |
| MariaDBReplicaSQLThreadDown | critical | 1m | 照常觸發 | 租戶 {{ $labels.tenant }} 的 replica SQL 執行緒已停止（Slave_SQL_Running=No） | 立即檢查伺服器狀態、網路連線；查看系統日誌 | mysql_slave_status_slave_sql_running |
| MariaDBReplicationLag | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}：複寫延遲超出閾值  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mysql_replication_lag:max |
| MariaDBReplicationLagCritical | critical | 2m | 靜音 | [tier] {{ $labels.tenant }}：複寫延遲達臨界  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mysql_replication_lag:max |
| MariaDBHighConnections | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}：連線數閾值超出  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:mysql_connection_usage:percent |
| MariaDBHighConnectionsCritical | critical | 2m | 靜音 | [tier] {{ $labels.tenant }}：連線數飽和  | 立即介入，檢查活躍連線、殺掉閒置連線；考慮應用端限流 | tenant:mysql_connection_usage:percent |
| MariaDBHighThreadsRunning | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}：執行緒飽和（threads_running，非主機 CPU%）超出  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mysql_threads_running:avg1m |
| MariaDBHighThreadsRunningCritical | critical | 2m | 靜音 | [tier] {{ $labels.tenant }}：執行緒飽和達臨界（threads_running，非主機 CPU%） | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mysql_threads_running:avg1m |
| MariaDBSystemBottleneck | critical | 2m | 靜音 | [tier] {{ $labels.tenant }}：執行緒飽和與連線皆超出  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mysql_connection_usage:percent |
| MariaDBRecentRestart | info | 0s | 靜音 | 運行時間僅 {{ $value }}s（少於 5 分鐘） | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | mysql_global_status_uptime |
| MariaDBHighSlowQueries | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：慢查詢率升高  | 檢查慢查詢日誌，找出優化候選；考慮調整相關參數 | tenant:mysql_slow_queries:rate5m |
| MariaDBHighAbortedConnections | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：中止連線率升高  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mysql_aborted_connections:rate5m |
| MariaDBGaleraNodeNotReady | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}：Galera 節點拒絕查詢  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | mysql_global_status_wsrep_ready |
| MariaDBGaleraClusterNotReady | critical | 1m | 照常觸發 | [tier] {{ $labels.tenant }}：所有 Galera 節點都拒絕查詢  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | mysql_global_status_wsrep_ready |
| MariaDBOpenFilesNearLimit | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：開啟檔案數接近 open_files_limit  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mysql_open_files_usage:ratio |
| MariaDBPreparedStatementsNearLimit | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：prepared statement 數接近 max_prepared_stmt_count  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mysql_prepared_statement_usage:ratio |
| MariaDBHighInnoDBLogWaits | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：交易在等 InnoDB log buffer  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mysql_innodb_log_waits:rate5m |
| MariaDBHighHistoryListLength | warning | 15m | 靜音 | [tier] {{ $labels.tenant }}：InnoDB purge 跟不上  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mysql_innodb_history_list_length:max |
| MariaDBGaleraNodesNotMonitored | warning | 15m | 靜音 | [tier] {{ $labels.tenant }}：部分 Galera 節點沒有 exporter  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | mysql_galera_status_info |
| MariaDBThresholdNotConfigured | info | 30m | 靜音 | {{ $labels.key }}：沒有門檻值，讀它的告警不會響 | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## PostgreSQL Rule Pack

> 本 pack 的告警以 `prometheus-community/postgres_exporter` v0.21.1 的實際輸出核對過（對象：postgres 16.15）。exporter（沒有獨立 exporter 時是伺服器本身）要依序帶上這些啟動參數，否則有告警沒有資料：`--collector.postmaster --collector.database_wraparound`。

| 告警名稱 | 嚴重度 | `for` | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|---|
| PostgreSQLDown | warning | 1m | 靜音 | {{ $labels.instance }} 的 pg_up=0  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | pg_up |
| PostgreSQLClusterDown | critical | 1m | 照常觸發 | 租戶 {{ $labels.tenant }} 在這個叢集沒有任何 PostgreSQL 回報 pg_up=1  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | pg_up |
| PostgreSQLNoPrimary | critical | 2m | 照常觸發 | 租戶 {{ $labels.tenant }} 在這個叢集還有回應的 PostgreSQL 全是 standby  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | pg_replication_is_replica |
| PostgreSQLHighConnections | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}：連線使用率過高  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:pg_connection_usage:ratio |
| PostgreSQLHighConnectionsCritical | critical | 2m | 靜音 | [tier] {{ $labels.tenant }}：連線飽和  | 立即介入，檢查活躍連線、殺掉閒置連線；考慮應用端限流 | tenant:pg_connection_usage:ratio |
| PostgreSQLHighReplicationLag | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}：複寫延遲升高  | 檢查複寫狀態、網路連線；檢查複寫隊列堆積情況 | tenant:pg_replication_lag:max |
| PostgreSQLHighReplicationLagCritical | critical | 2m | 靜音 | [tier] {{ $labels.tenant }}：複寫延遲嚴重  | 立即檢查副本健康狀態；考慮手動追趕或重新同步 | tenant:pg_replication_lag:max |
| PostgreSQLHighDeadlocks | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}：偵測到死鎖  | 分析死鎖查詢日誌、調整應用邏輯減少衝突；考慮增加鎖定超時時間 | tenant:pg_deadlocks:increase5m |
| PostgreSQLHighRollbackRatio | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：回滾比率過高  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:pg_rollback_ratio:rate5m |
| PostgreSQLRecentRestart | info | 0s | 靜音 | PostgreSQL 運行時間僅 {{ $value \| printf "%.0f" }}s（少於 5 分鐘） | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | pg_postmaster_start_time_seconds |
| PostgreSQLRoleChanged | warning | 0s | 靜音 | [tier] {{ $labels.tenant }}：有 PostgreSQL 換了角色  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | pg_replication_is_replica |
| PostgreSQLStandbyDisconnected | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}：standby 與 primary 斷線  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:pg_connected_standbys:count |
| PostgreSQLUnusedReplicationSlot | warning | 1h | 靜音 | [tier] {{ $labels.tenant }}：沒人用的 replication slot 會讓 WAL 一直保留到磁碟滿  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | pg_replication_slots_active |
| PostgreSQLHighLockUsage | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：持有的鎖很多  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:pg_lock_usage:ratio |
| PostgreSQLLongRunningTransaction | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}：有交易一直開著  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:pg_long_transaction_seconds:max |
| PostgreSQLXIDWraparound | warning | 10m | 靜音 | [tier] {{ $labels.tenant }}：交易 ID 即將用完  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:pg_xid_age:ratio |
| PostgreSQLXIDWraparoundCritical | critical | 10m | 照常觸發 | [tier] {{ $labels.tenant }}：交易 ID 即將用完  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:pg_xid_age:ratio |
| PostgreSQLThresholdNotConfigured | info | 30m | 靜音 | {{ $labels.key }}：沒有門檻值，讀它的告警不會響 | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## Redis Rule Pack

> 本 pack 的告警以 `oliver006/redis_exporter` v1.97.0 的實際輸出核對過（對象：redis 7.4.11）。

| 告警名稱 | 嚴重度 | `for` | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|---|
| RedisDown | warning | 1m | 靜音 | [tier] {{ $labels.tenant }}：Redis {{ $labels.instance }} 沒有回應 exporter（redis_up=0） | 立即檢查伺服器狀態、網路連線；查看系統日誌 | redis_up |
| RedisClusterDown | critical | 1m | 照常觸發 | [tier] {{ $labels.tenant }}：沒有任何 Redis 回應（全部 redis_up=0） | 立即檢查伺服器狀態、網路連線；查看系統日誌 | redis_up |
| RedisHighMemory | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}: Redis 記憶體閾值超過  | 檢查資源消耗、優化配置；考慮增加記憶體或啟用壓縮 | tenant:redis_memory_used_bytes:max |
| RedisHighMemoryCritical | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}: Redis 記憶體達嚴重水位  | 檢查資源消耗、優化配置；考慮增加記憶體或啟用壓縮 | tenant:redis_memory_used_bytes:max |
| RedisHighConnections | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}: Redis 連線數過高  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:redis_connected_clients:max |
| RedisHighConnectionsCritical | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}: Redis 連線數達嚴重水位  | 立即介入，檢查活躍連線、殺掉閒置連線；考慮應用端限流 | tenant:redis_connected_clients:max |
| RedisHighKeyEvictions | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}: Key 驅逐率提升  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:redis_evicted_keys:rate5m |
| RedisReplicationLag | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}: Redis 複製延遲  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:redis_replication_lag:max |
| RedisReplicationLagCritical | critical | 2m | 靜音 | [tier] {{ $labels.tenant }}: Redis 副本嚴重落後  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:redis_replication_lag:max |
| RedisConnectionSaturation | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}: Redis 連線數接近 maxclients  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:redis_connection_usage:ratio |
| RedisMemoryNearMaxmemory | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}: Redis 記憶體接近 maxmemory（noeviction） | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:redis_memory_usage_noeviction:ratio |
| RedisRejectedConnections | critical | 0s | 靜音 | [tier] {{ $labels.tenant }}: Redis 在 maxclients 拒絕了連線  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:redis_rejected_connections:increase5m |
| RedisOOMRejectingWrites | critical | 0s | 靜音 | [tier] {{ $labels.tenant }}: Redis 對寫入回 OOM  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:redis_oom_errors:increase5m |
| RedisLowHitRatio | warning | 10m | 靜音 | [tier] {{ $labels.tenant }}: 快取命中率過低  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:redis_keyspace_hit_ratio:avg |
| RedisMasterLinkDown | critical | 2m | 照常觸發 | [tier] {{ $labels.tenant }}：Redis 複本連不到 master  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | redis_master_link_up |
| RedisClusterNotOk | critical | 2m | 照常觸發 | [tier] {{ $labels.tenant }}：有 hash slot 沒有節點服務  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | redis_cluster_state |
| RedisClusterNodeNotOk | warning | 15m | 靜音 | [tier] {{ $labels.tenant }}：有 Redis 節點看不到可用的叢集  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | redis_cluster_state |
| RedisPersistenceFailing | critical | 5m | 照常觸發 | [tier] {{ $labels.tenant }}：RDB 或 AOF 寫入失敗  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | redis_rdb_last_bgsave_status |
| RedisAOFRewriteFailing | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：AOF 重寫失敗  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | redis_aof_last_bgrewrite_status |
| RedisClusterNodesNotMonitored | warning | 15m | 靜音 | [tier] {{ $labels.tenant }}：部分 Redis Cluster 節點沒有 exporter  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | redis_cluster_known_nodes |
| RedisThresholdNotConfigured | info | 30m | 靜音 | {{ $labels.key }}：沒有門檻值，讀它的告警不會響 | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## MongoDB Rule Pack

> 本 pack 的告警以 `percona/mongodb_exporter` 0.54.0 的實際輸出核對過（對象：mongo 9.0.8）。exporter（沒有獨立 exporter 時是伺服器本身）要依序帶上這些啟動參數，否則有告警沒有資料：`--compatible-mode --collector.diagnosticdata --collector.replicasetstatus`。

| 告警名稱 | 嚴重度 | `for` | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|---|
| MongoDBDown | warning | 1m | 靜音 | {{ $labels.instance }} 的 mongodb_up=0  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | mongodb_up |
| MongoDBClusterDown | critical | 1m | 照常觸發 | 租戶 {{ $labels.tenant }} 沒有任何 mongod 回報 up=1  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | mongodb_up |
| MongoDBNoPrimary | critical | 2m | 照常觸發 | 租戶 {{ $labels.tenant }} 的 replica set 成員可連線但沒有 PRIMARY  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | mongodb_rs_members_state |
| MongoDBReplicaSetDown | critical | 1m | 照常觸發 | 有 {{ $value }} 個停機的成員不屬於任何還在運作的 replica set：整個 shard 或 config server 無法讀寫。是哪幾台見同時響的 MongoDBDown。同時停兩 | 立即檢查伺服器狀態、網路連線；查看系統日誌 | mongodb_up |
| MongoDBHighConnections | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}: MongoDB 連線閾值超過  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:mongodb_connections_current:max |
| MongoDBHighConnectionsCritical | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}: MongoDB 連線數達嚴重水位  | 立即介入，檢查活躍連線、殺掉閒置連線；考慮應用端限流 | tenant:mongodb_connections_current:max |
| MongoDBReplicationLag | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}: MongoDB 複製延遲  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mongodb_replication_lag:max |
| MongoDBReplicationLagCritical | critical | 2m | 靜音 | [tier] {{ $labels.tenant }}: MongoDB secondary 嚴重落後 primary  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mongodb_replication_lag:max |
| MongoDBHighOperations | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}: MongoDB 作業率提升  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mongodb_opcounters:rate5m |
| MongoDBConnectionSaturation | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}: MongoDB 連線池接近飽和  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mongodb_connection_usage:ratio |
| MongoDBMemberUnhealthy | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}：有 replica set 成員連不上  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | mongodb_rs_members_health |
| MongoDBElection | warning | 0s | 靜音 | [tier] {{ $labels.tenant }}：replica set 重新選出 primary  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | mongodb_rs_term |
| MongoDBOplogWindowShort | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}：有成員落後超過 oplog 保留時間的一半  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:mongodb_oplog_lag:by_replicaset |
| MongoDBNodesNotMonitored | warning | 15m | 靜音 | [tier] {{ $labels.tenant }}：部分 MongoDB replica set 成員沒有 exporter  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | mongodb_rs_members_state |
| MongoDBThresholdNotConfigured | info | 30m | 靜音 | {{ $labels.key }}：沒有門檻值，讀它的告警不會響 | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## Elasticsearch Rule Pack

> 本 pack 的告警以 `prometheus-community/elasticsearch_exporter` v1.11.0 的實際輸出核對過（對象：elasticsearch 8.19.23）。exporter（沒有獨立 exporter 時是伺服器本身）要依序帶上這些啟動參數，否則有告警沒有資料：`--es.all --es.uri=<伺服器位址>`。

| 告警名稱 | 嚴重度 | `for` | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|---|
| ElasticsearchClusterRed | critical | 1m | 照常觸發 | 叢集健康狀態為 RED  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_cluster_health:status |
| ElasticsearchClusterYellow | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}: Elasticsearch 叢集 YELLOW  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_cluster_health:status |
| ElasticsearchHighHeapUsage | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}: Elasticsearch heap 使用率過高  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_heap_usage_percent:max |
| ElasticsearchHighHeapUsageCritical | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}: Elasticsearch heap 達嚴重水位  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_heap_usage_percent:max |
| ElasticsearchHighDiskUsage | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}: Elasticsearch 磁碟使用率過高  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_disk_usage_percent:max |
| ElasticsearchHighDiskUsageCritical | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}: Elasticsearch 磁碟達嚴重水位  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_disk_usage_percent:max |
| ElasticsearchHighSearchLatency | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}: Elasticsearch 搜尋延遲提升  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_search_latency_ms:avg |
| ElasticsearchHighSearchLatencyCritical | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}: Elasticsearch 搜尋延遲達嚴重水位  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_search_latency_ms:avg |
| ElasticsearchUnassignedShards | warning | 10m | 靜音 | [tier] {{ $labels.tenant }}: Elasticsearch 未分配分片  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_unassigned_shards:count |
| ElasticsearchPendingTasks | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}: Elasticsearch 待處理叢集工作  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_pending_tasks:max |
| ElasticsearchPendingTasksCritical | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}: Elasticsearch master 工作嚴重堆積  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_pending_tasks:max |
| ElasticsearchDown | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}：exporter {{ $labels.instance }} 後面的 Elasticsearch 沒有回應，或有回應但沒有選出 master  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | elasticsearch_scrape_success |
| ElasticsearchAllDown | critical | 2m | 照常觸發 | [tier] {{ $labels.tenant }}：Elasticsearch 沒有回應，或有回應但沒有選出 master  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | elasticsearch_scrape_success |
| ElasticsearchDataNodeLost | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：Elasticsearch data node 少於宣告的數量  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_data_nodes:min |
| ElasticsearchThreadPoolRejections | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：Elasticsearch 拒絕搜尋或寫入  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_thread_pool_rejections:increase5m |
| ElasticsearchCircuitBreakerTripped | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：為了保護 heap 而拒絕請求  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:es_breakers_tripped:increase5m |
| ElasticsearchNodesNotMonitored | warning | 15m | 靜音 | [tier] {{ $labels.tenant }}：部分節點沒有磁碟、heap、thread pool 與 circuit breaker 的資料  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | elasticsearch_cluster_health_number_of_nodes |
| ElasticsearchThresholdNotConfigured | info | 30m | 靜音 | {{ $labels.key }}：沒有門檻值，讀它的告警不會響 | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## Oracle Database Rule Pack

| 告警名稱 | 嚴重度 | `for` | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|---|
| OracleDatabaseDown | critical | 15s | 照常觸發 | Oracle 存活查詢 90 秒內沒有成功，實例：{{ $labels.instance }} | 立即檢查伺服器狀態、網路連線；查看系統日誌 | query_timestamp |
| OracleQueryStalled | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：資料庫有回應，但查詢 {{ $labels.query }} 已停止  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | queries_total |
| OracleHighActiveSessions | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：Oracle 活動 session 數升高  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:oracle_sessions_active:max |
| OracleHighActiveSessionsCritical | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}：Oracle 活動 session 數達嚴重水位  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:oracle_sessions_active:max |
| OracleTablespaceAlmostFull | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：Oracle tablespace 即將滿容  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:oracle_tablespace_used_percent:max |
| OracleTablespaceAlmostFullCritical | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}：Oracle tablespace 空間即將用盡  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:oracle_tablespace_used_percent:max |
| OracleHighWaitTime | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：Oracle 等待時間升高  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:oracle_wait_time:rate5m |
| OracleHighProcessCount | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：Oracle process 數逼近 PROCESSES 上限  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:oracle_process_usage:percent |
| OracleHighPGAUsage | warning | 10m | 靜音 | [tier] {{ $labels.tenant }}：Oracle PGA 逼近 PGA_AGGREGATE_LIMIT  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:oracle_pga_usage:percent |
| OracleHighHardParseTime | warning | 10m | 靜音 | [tier] {{ $labels.tenant }}：Oracle hard parse 佔 DB time 比例過高  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:oracle_hard_parse_time:percent |
| OraclePGALimitNotSet | info | 30m | 靜音 | {{ $labels.tenant }}：PGA_AGGREGATE_LIMIT 為 0，OracleHighPGAUsage 不會響  | 替 instance 標籤指出的資料庫設定 PGA_AGGREGATE_LIMIT，PGA 比例就會開始計算；不需要 PGA 告警就把 oracle_pga_usage_percent 寫成 "disable"，提醒隨之結束 | oracledb_pga_aggregate_limit_bytes |
| OracleHighSessionUtilization | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：Oracle session 限制即將達到  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:oracle_session_utilization:ratio |
| OracleThresholdNotConfigured | info | 30m | 靜音 | {{ $labels.key }}：沒有門檻值，讀它的告警不會響 | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## IBM DB2 Rule Pack

| 告警名稱 | 嚴重度 | `for` | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|---|
| DB2DatabaseDown | critical | 15s | 照常觸發 | DB2 存活查詢 90 秒內沒有成功，實例：{{ $labels.instance }} | 立即檢查伺服器狀態、網路連線；查看系統日誌 | query_timestamp |
| DB2QueryStalled | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：資料庫有回應，但查詢 {{ $labels.query }} 已停止  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | queries_total |
| DB2HighConnections | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：DB2 連線使用率過高  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:db2_connections_active:max |
| DB2HighConnectionsCritical | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}：DB2 連線數達嚴重水位  | 立即介入，檢查活躍連線、殺掉閒置連線；考慮應用端限流 | tenant:db2_connections_active:max |
| DB2LowBufferpoolHitRatio | warning | 10m | 靜音 | [tier] {{ $labels.tenant }}：DB2 bufferpool 命中率偏低  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:db2_bufferpool_hit_ratio:min |
| DB2HighLogUsage | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：DB2 交易日誌使用率過高  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:db2_log_usage_percent:max |
| DB2HighDeadlockRate | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}：DB2 死鎖次數升高  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:db2_deadlocks:increase5m |
| DB2TablespaceAlmostFull | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：DB2 tablespace 即將滿容  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:db2_tablespace_used_percent:max |
| DB2StoragePathAlmostFull | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：DB2 storage path 的檔案系統即將滿容  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:db2_storage_path_used_percent:max |
| DB2HighLockWaitTime | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：DB2 鎖等待時間過高  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:db2_lock_wait_time:rate5m |
| DB2HighLockWaitTimeCritical | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}：DB2 鎖等待達嚴重水位  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:db2_lock_wait_time:rate5m |
| DB2HighSortOverflow | warning | 10m | 靜音 | [tier] {{ $labels.tenant }}：DB2 sort overflow 比率過高  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:db2_sort_overflow_ratio:avg |
| DB2ThresholdNotConfigured | info | 30m | 靜音 | {{ $labels.key }}：沒有門檻值，讀它的告警不會響 | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## ClickHouse Rule Pack

> 本 pack 的告警以 `clickhouse/clickhouse-server` 25.8.33.6 的實際輸出核對過。exporter（沒有獨立 exporter 時是伺服器本身）要依序帶上這些啟動參數，否則有告警沒有資料：`-- --prometheus.endpoint=/metrics --prometheus.port=9363`。

| 告警名稱 | 嚴重度 | `for` | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|---|
| ClickHouseHighQueryRate | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：ClickHouse 查詢率升高  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:clickhouse_queries:rate5m |
| ClickHouseHighConnections | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：ClickHouse 連線已超出  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:clickhouse_active_connections:max |
| ClickHouseHighConnectionsCritical | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}：ClickHouse 連線數達嚴重水位  | 立即介入，檢查活躍連線、殺掉閒置連線；考慮應用端限流 | tenant:clickhouse_active_connections:max |
| ClickHouseHighPartCount | warning | 10m | 靜音 | [tier] {{ $labels.tenant }}：ClickHouse partition merge 壓力  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:clickhouse_max_part_count:max |
| ClickHouseReplicationLag | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：ClickHouse 複寫隊列過高  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:clickhouse_replication_queue:max |
| ClickHouseHighFailedQueryRate | warning | 5m | 靜音 | 查詢失敗率：{{ $value \| printf "%.1f" }} 次查詢/秒 | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:clickhouse_failed_queries:rate5m |
| ClickHouseRejectedConnections | critical | 0s | 靜音 | [tier] {{ $labels.tenant }}：ClickHouse 拒絕了連線  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:clickhouse_rejected_connections:increase5m |
| ClickHouseRejectedInserts | critical | 0s | 靜音 | [tier] {{ $labels.tenant }}：ClickHouse 以 Too many parts 拒絕了 INSERT  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:clickhouse_rejected_inserts:increase5m |
| ClickHouseHighDiskUsage | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：ClickHouse 磁碟快滿  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:clickhouse_disk_usage_percent:max |
| ClickHouseHighDiskUsageCritical | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}：ClickHouse 磁碟即將用盡  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:clickhouse_disk_usage_percent:max |
| ClickHouseReadonlyReplica | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}：複寫資料表拒絕 INSERT  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:clickhouse_readonly_replica:max |
| ClickHouseKeeperErrors | warning | 10m | 靜音 | [tier] {{ $labels.tenant }}：ClickHouse 與 Keeper／ZooKeeper 的通訊持續失敗  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:clickhouse_keeper_errors:increase5m |
| ClickHouseDelayedInserts | warning | 10m | 靜音 | [tier] {{ $labels.tenant }}：part 過多，INSERT 被延遲  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:clickhouse_delayed_inserts:increase5m |
| ClickHouseReplicatedDataLoss | critical | 0s | 照常觸發 | [tier] {{ $labels.tenant }}：有 data part 已不在任何複本上  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:clickhouse_replicated_data_loss:increase5m |
| ClickHouseThresholdNotConfigured | info | 30m | 靜音 | {{ $labels.key }}：沒有門檻值，讀它的告警不會響 | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## Apache Kafka Rule Pack

> 本 pack 的告警以 `danielqsj/kafka-exporter` v1.11.0 的實際輸出核對過（對象：apache/kafka 4.4.0）。exporter（沒有獨立 exporter 時是伺服器本身）要依序帶上這些啟動參數，否則有告警沒有資料：`--kafka.server=<伺服器位址>`。

| 告警名稱 | 嚴重度 | `for` | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|---|
| KafkaHighConsumerLag | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}: 消費者延遲提升  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant_consumergroup:kafka_consumer_lag:max |
| KafkaHighConsumerLagCritical | critical | 2m | 靜音 | [tier] {{ $labels.tenant }}: 消費者延遲嚴重  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant_consumergroup:kafka_consumer_lag:max |
| KafkaUnderReplicatedPartitions | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}: 複製不足分割區  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:kafka_under_replicated_partitions:sum |
| KafkaUnderReplicatedPartitionsCritical | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}: 複製不足情況嚴重  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:kafka_under_replicated_partitions:sum |
| KafkaLowBrokerCount | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}: broker 數量低於最小值  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:kafka_broker_count:max |
| KafkaOfflinePartitions | critical | 3m | 靜音 | [tier] {{ $labels.tenant }}：沒有 leader 的 partition 無法讀寫  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:kafka_offline_partitions:sum |
| KafkaConsumerLagGrowing | warning | 15m | 靜音 | [tier] {{ $labels.tenant }}：consumer group {{ $labels.consumergroup }} 跟不上生產者  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant_consumergroup_topic:kafka_consumer_behind_seconds:max |
| KafkaThresholdNotConfigured | info | 30m | 靜音 | {{ $labels.key }}：沒有門檻值，讀它的告警不會響 | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## RabbitMQ Rule Pack

> 本 pack 的告警以 `rabbitmq` 4.4.1 的實際輸出核對過。伺服器設定檔要有這些行，否則有告警沒有資料：`prometheus.return_per_object_metrics = true`。

| 告警名稱 | 嚴重度 | `for` | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|---|
| RabbitMQHighQueueDepth | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}: 佇列深度超過閾值  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:rabbitmq_queue_messages:max |
| RabbitMQHighQueueDepthCritical | critical | 2m | 靜音 | [tier] {{ $labels.tenant }}: 佇列深度嚴重  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:rabbitmq_queue_messages:max |
| RabbitMQHighMemory | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}: RabbitMQ 記憶體使用率過高  | 檢查資源消耗、優化配置；考慮增加記憶體或啟用壓縮 | tenant:rabbitmq_node_mem_percent:ratio |
| RabbitMQHighMemoryCritical | critical | 2m | 靜音 | [tier] {{ $labels.tenant }}: RabbitMQ 記憶體嚴重  | 檢查資源消耗、優化配置；考慮增加記憶體或啟用壓縮 | tenant:rabbitmq_node_mem_percent:ratio |
| RabbitMQHighConnections | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}: RabbitMQ 連線數過高  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:rabbitmq_connections:max |
| RabbitMQHighConnectionsCritical | critical | 2m | 靜音 | [tier] {{ $labels.tenant }}: 連線數嚴重  | 立即介入，檢查活躍連線、殺掉閒置連線；考慮應用端限流 | tenant:rabbitmq_connections:max |
| RabbitMQHighUnackedMessages | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}: 未確認訊息堆積  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:rabbitmq_unacked_messages:max |
| RabbitMQHighUnackedMessagesCritical | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}: 未確認訊息嚴重堆積  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:rabbitmq_unacked_messages:max |
| RabbitMQMemoryAlarm | critical | 1m | 靜音 | [tier] {{ $labels.tenant }}: RabbitMQ 記憶體告警  | 釋放記憶體（消化佇列、增加 consumer）或調高 vm_memory_high_watermark；watermark 為 0 時本來就會擋住所有 publisher | tenant:rabbitmq_memory_alarm:max |
| RabbitMQDiskAlarm | critical | 1m | 靜音 | [tier] {{ $labels.tenant }}: RabbitMQ 磁碟告警  | 釋放該節點的磁碟空間（清除或搬移資料、擴充磁碟）；調低 disk_free_limit 只會縮小磁碟寫滿前的安全邊際 | tenant:rabbitmq_disk_alarm:max |
| RabbitMQPeerUnreachable | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}：有 RabbitMQ 叢集成員停止，或被網路分裂隔開  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:rabbitmq_unreachable_peers:max |
| RabbitMQFileDescriptorsNearLimit | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：到上限後 RabbitMQ 不再接受新連線  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:rabbitmq_fd_usage:ratio |
| RabbitMQNodesNotMonitored | warning | 15m | 靜音 | [tier] {{ $labels.tenant }}：部分 RabbitMQ 節點沒有被抓取  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | erlang_vm_dist_node_state |
| RabbitMQThresholdNotConfigured | info | 30m | 靜音 | {{ $labels.key }}：沒有門檻值，讀它的告警不會響 | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## JVM Rule Pack

> 本 pack 的告警以 `prometheus/client_java`（跑在 eclipse-temurin 25.0.5.1_2-jdk 上） 的實際輸出核對過。指標由應用程式內的函式庫輸出，核對時 classpath 上是：`io.prometheus:prometheus-metrics-instrumentation-jvm:1.10.0` `io.prometheus:prometheus-metrics-core:1.10.0` `io.prometheus:prometheus-metrics-model:1.10.0` `io.prometheus:prometheus-metrics-config:1.10.0` `io.prometheus:prometheus-metrics-exposition-textformats:1.10.0`。

> 本 pack 的告警以 `Micrometer`（跑在 eclipse-temurin 25.0.5.1_2-jdk 上） 的實際輸出核對過。指標由應用程式內的函式庫輸出，核對時 classpath 上是：`io.micrometer:micrometer-registry-prometheus:1.17.2` `io.micrometer:micrometer-core:1.17.2` `io.micrometer:micrometer-commons:1.17.2` `io.micrometer:micrometer-observation:1.17.2` `io.prometheus:prometheus-metrics-core:1.7.0` `io.prometheus:prometheus-metrics-model:1.7.0` `io.prometheus:prometheus-metrics-config:1.7.0` `io.prometheus:prometheus-metrics-exposition-textformats:1.7.0`。

| 告警名稱 | 嚴重度 | `for` | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|---|
| JVMHighGCPause | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：最忙的 JVM GC 時間佔比升高  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:jvm_gc_time:percent |
| JVMHighGCPauseCritical | critical | 3m | 靜音 | [tier] {{ $labels.tenant }}：最忙的 JVM GC 時間佔比嚴重  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:jvm_gc_time:percent |
| JVMMemoryPressure | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：heap 記憶體壓力  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:jvm_memory_used:percent |
| JVMMemoryPressureCritical | critical | 3m | 靜音 | [tier] {{ $labels.tenant }}：嚴重 heap 記憶體壓力  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:jvm_memory_used:percent |
| JVMThreadPoolExhaustion | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：thread pool 飽和  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:jvm_threads:current |
| JVMThreadPoolExhaustionCritical | critical | 3m | 靜音 | [tier] {{ $labels.tenant }}：嚴重 thread 耗盡  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:jvm_threads:current |
| JVMThreadsDeadlocked | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：死結的執行緒不會自己恢復  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:jvm_threads_deadlocked:max |
| JVMNonHeapNearLimit | warning | 10m | 靜音 | [tier] {{ $labels.tenant }}：metaspace、class space 或 code cache 快滿  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:jvm_nonheap_used:percent |
| JVMFileDescriptorsNearLimit | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：到上限後應用程式開不了檔案或連線  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:jvm_fd_usage:ratio |
| JVMThresholdNotConfigured | info | 30m | 靜音 | {{ $labels.key }}：沒有門檻值，讀它的告警不會響 | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## Nginx Rule Pack

> 本 pack 的告警以 `nginx/nginx-prometheus-exporter` 1.5.3 的實際輸出核對過（對象：nginx 1.30.6）。

| 告警名稱 | 嚴重度 | `for` | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|---|
| NginxHighConnections | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：Nginx 連線閾值已超出  | 檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數 | tenant:nginx_connections_active:max |
| NginxHighConnectionsCritical | critical | 3m | 靜音 | [tier] {{ $labels.tenant }}：嚴重 Nginx 連線飽和  | 立即介入，檢查活躍連線、殺掉閒置連線；考慮應用端限流 | tenant:nginx_connections_active:max |
| NginxRequestRateSpike | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：request 速率尖峰  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:nginx_requests:rate5m |
| NginxRequestRateSpikeCritical | critical | 3m | 靜音 | [tier] {{ $labels.tenant }}：嚴重 request 速率  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:nginx_requests:rate5m |
| NginxConnectionBacklog | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：連線積壓正在累積  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:nginx_connections_waiting:max |
| NginxConnectionBacklogCritical | critical | 3m | 靜音 | [tier] {{ $labels.tenant }}：嚴重連線積壓  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:nginx_connections_waiting:max |
| NginxDown | warning | 1m | 靜音 | [tier] {{ $labels.tenant }}：有 Nginx 實例的狀態頁沒有回應  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | nginx_up |
| NginxAllDown | critical | 1m | 照常觸發 | [tier] {{ $labels.tenant }}：所有 Nginx 實例都停了  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | nginx_up |
| NginxThresholdNotConfigured | info | 30m | 靜音 | {{ $labels.key }}：沒有門檻值，讀它的告警不會響 | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## Blackbox Rule Pack

> 本 pack 的告警以 `prometheus/blackbox_exporter` v0.30.0 的實際輸出核對過（對象：nginx 1.30.6）。

| 告警名稱 | 嚴重度 | `for` | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|---|
| BlackboxProbeFailed | critical | 2m | 照常觸發 | [tier] {{ $labels.tenant }}：端點 {{ $labels.instance }} 探測失敗  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant_instance:probe_success:avg5m |
| BlackboxCertExpirySoon | warning | 15m | 靜音 | [tier] {{ $labels.tenant }}：{{ $labels.instance }} 的憑證即將到期  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant_instance:probe_cert_remaining_days:min |
| BlackboxCertExpiryCritical | critical | 15m | 照常觸發 | [tier] {{ $labels.tenant }}：{{ $labels.instance }} 的憑證 3 天內到期  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant_instance:probe_cert_remaining_days:min |
| BlackboxSlowProbe | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：端點 {{ $labels.instance }} 回應慢  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant_instance:probe_duration_seconds:avg5m |
| BlackboxSlowProbeCritical | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}：端點 {{ $labels.instance }} 回應慢  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant_instance:probe_duration_seconds:avg5m |
| BlackboxThresholdNotConfigured | info | 30m | 靜音 | {{ $labels.key }}：沒有門檻值，讀它的告警不會響 | 在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 "disable"，提醒隨之結束 | user_threshold_unset |

---

## Kubernetes Rule Pack

| 告警名稱 | 嚴重度 | `for` | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|---|
| KubernetesTenantScopeMissing | warning | 10m | 照常觸發 | 叢集 {{ $labels.da_cluster }} 沒有租戶集合  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | up |
| KubernetesTenantScopeStale | warning | 15m | 照常觸發 | 叢集 {{ $labels.da_cluster }} 的 namespace 對照與 conf.d 不同  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:namespace_declared:info |
| NamespaceTenantConflict | warning | 15m | 照常觸發 | Namespace {{ $labels.tenant_namespace }} 同時屬於 {{ $value }} 個租戶  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | da_tenant_namespace |
| NamespaceTenantScrapeMismatch | warning | 15m | 照常觸發 | {{ $labels.namespace }} 被抓成租戶 {{ $labels.scraped_tenant }}，conf.d 寫的是別的租戶  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | up |
| PodContainerHighCPU | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}: 容器 CPU 壓力過高  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:pod_container_high_cpu_warning:core |
| PodContainerHighCPUCritical | critical | 2m | 靜音 | [tier] {{ $labels.tenant }}: 容器 CPU 達臨界  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:pod_container_high_cpu_critical:core |
| PodContainerHighMemory | warning | 2m | 靜音 | [tier] {{ $labels.tenant }}: 容器記憶體壓力過高  | 檢查資源消耗、優化配置；考慮增加記憶體或啟用壓縮 | rule_pack_kubernetes:pod_container_high_memory_warning:core |
| PodContainerHighMemoryCritical | critical | 2m | 靜音 | [tier] {{ $labels.tenant }}: 容器記憶體達臨界  | 檢查資源消耗、優化配置；考慮增加記憶體或啟用壓縮 | rule_pack_kubernetes:pod_container_high_memory_critical:core |
| PodContainerCPUThrottled | warning | 15m | 靜音 | [tier] {{ $labels.tenant }}: CFS 持續掐頸  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:pod_cpu_throttled_warning:core |
| PodContainerCPUThrottledCritical | critical | 15m | 靜音 | [tier] {{ $labels.tenant }}: CFS 掐頸達臨界  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:pod_cpu_throttled_critical:core |
| ContainerOOMKilled | warning | 30s | 靜音 | [tier] {{ $labels.tenant }}: 過去一小時內有容器被核心 OOM 終止  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:container_oom_killed_warning:core |
| ContainerOOMKilledCritical | critical | 30s | 靜音 | [tier] {{ $labels.tenant }}: 單一容器 1 小時內遭 OOM 終止 >=3 次  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:container_oom_killed_critical:core |
| ContainerCrashLoop | critical | 30s | 靜音 | [tier] {{ $labels.tenant }}: 偵測到崩潰迴圈  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:container_crashloop_waiting:by_container |
| ContainerImagePullFailure | warning | 30s | 靜音 | [tier] {{ $labels.tenant }}: 映像檔案拉取失敗  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:container_waiting_reason:count |
| VersionAwareThresholdInert | warning | 10m | 照常觸發 | kube-state-metrics 沒有暴露 pod 標籤，版本專屬 CPU 閾值永遠對不上  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | user_threshold |
| ContainerMetricsMissing | warning | 1m | 靜音 | [tier] {{ $labels.tenant }}：{{ $value }} 個運行中的容器已 5 分鐘沒有 cAdvisor 樣本  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:containers_without_metrics:count |
| ContainerMemoryLimitMissing | info | 30m | 靜音 | [tier] {{ $labels.tenant }}：{{ $value }} 個運行中的容器沒設記憶體上限  | 替列出的容器設定 resources.limits.memory，記憶體告警就會涵蓋它們；不想收這則提醒就把 _state_unset_thresholds 設為 disable，ThresholdNotConfigured 的提醒會一併停掉 | tenant:containers_without_memory_limit:count |
| PodStateMetricsMissing | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：{{ $value }} 個容器在跑，但 kube-state-metrics 沒有這個租戶的任何 Pod  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:container_metrics:count |
| CustomRecipeDiskInert | warning | 15m | 靜音 | [SRE] 租戶 {{ $labels.tenant }} disk recipe inert  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:kube_pods_running:count |
| NodeNotReady | warning | 3m | 靜音 | [tier] {{ $labels.tenant }}: 節點 {{ $labels.node }} NotReady  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:node_not_ready:core |
| NodeReadinessFlapping | warning | 15m | 靜音 | [tier] {{ $labels.tenant }}: 節點 {{ $labels.node }} 就緒狀態反覆變動（15 分鐘內超過 2 次） | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:node_readiness_flapping:core |
| TenantHAReplicasDegraded | warning | 15m | 靜音 | [tier] {{ $labels.tenant }}: HA 工作負載（≥2）就緒副本數 < 期望數  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:ha_replicas_degraded:by_kind |
| PodNotReady | warning | 1m | 靜音 | [tier] {{ $labels.tenant }}：Pod 超過 15 分鐘沒有就緒  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:pod_not_ready:by_pod |
| ContainerStuckWaiting | warning | 1m | 靜音 | [tier] {{ $labels.tenant }}：容器無法啟動  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:container_stuck_waiting:by_container |
| WorkloadRolloutStuck | warning | 15m | 靜音 | [tier] {{ $labels.tenant }}：更新沒有進展  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:rollout_stuck:by_workload |
| TenantJobFailed | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：Job 失敗，或 CronJob 最近一次執行失敗  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:job_failed:by_job |
| HorizontalAutoscalerAtMax | warning | 15m | 靜音 | [tier] {{ $labels.tenant }}：負載可能超過 maxReplicas 的承受範圍  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:hpa_at_max:by_hpa |
| PersistentVolumeClaimPending | warning | 15m | 靜音 | [tier] {{ $labels.tenant }}：使用中的 PVC 沒有磁碟區  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | rule_pack_kubernetes:pvc_pending:by_claim |
| ResourceQuotaNearLimit | warning | 15m | 靜音 | [tier] {{ $labels.tenant }}：到上限後新的 Pod 會被拒絕  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:quota_usage_percent:max |
| PersistentVolumeFilling | warning | 5m | 靜音 | [tier] {{ $labels.tenant }}：磁碟區的空間或 inode 快用完  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:volume_usage_percent:max |
| PersistentVolumeFillingCritical | critical | 5m | 靜音 | [tier] {{ $labels.tenant }}：磁碟區的空間或 inode 即將用盡  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | tenant:volume_usage_percent:max |

---

## Exporter Liveness Rule Pack

| 告警名稱 | 嚴重度 | `for` | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|---|
| TenantExporterAbsent | critical | 3m | 照常觸發 | [tier] {{ $labels.tenant }}：沒有任何 {{ $labels.pack }} exporter 在 3 分鐘內回應抓取  | 確認相關元件已啟動、配置正確；檢查元件日誌 | tenant_expected_exporter |
| TenantExporterReplicaDown | warning | 10m | 靜音 | [tier] {{ $labels.tenant }}：target {{ $labels.instance }} 已 10 分鐘 up=0，同租戶仍有其他 target 正常  | 立即檢查伺服器狀態、網路連線；查看系統日誌 | up |
| TenantExporterUndeclared | warning | 15m | 靜音 | [tier] {{ $labels.tenant }}：{{ $labels.pack }} exporter 有回應，但 _expected_exporters 沒宣告它  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | pg_up |
| PartitionOwnerConflict | warning | 10m | 靜音 | [tier] {{ $labels.tenant }}：_partition_owners 把同一個分區同時交給多個租戶  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | da_partition_owner |
| PartitionOwnerUnmatched | warning | 30m | 靜音 | [tier] {{ $labels.tenant }}：_partition_owners 的條目寫的 tablespace 在該資料庫沒有序列  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | da_partition_owner |
| PartitionOwnerDatabaseUnseen | warning | 30m | 靜音 | [tier] {{ $labels.tenant }}：_partition_owners 寫的 db_name 不在任何 exporter 序列上  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | da_partition_owner |
| PartitionOwnerDatabaseAmbiguous | warning | 15m | 靜音 | [tier] {{ $labels.tenant }}：_partition_owners 寫的 db_name 有多個資料庫同名  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | oracledb_tablespace_used_percent |

---

## Operational Rule Pack

| 告警名稱 | 嚴重度 | `for` | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |
|---|---|---|---|---|---|---|
| TenantSilentWarning | none | 0s | 照常觸發 | [tier] {{ $labels.tenant }}：警告等級靜默中  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | user_silent_mode |
| TenantSilentCritical | none | 0s | 照常觸發 | [tier] {{ $labels.tenant }}：嚴重等級靜默中  | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | user_silent_mode |
| TenantConfigEvent | warning | 0s | 照常觸發 | [tier] {{ $labels.tenant }}：定時組態已過期並停用（{{ $labels.event }}） | 檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊 | da_config_event |

---
